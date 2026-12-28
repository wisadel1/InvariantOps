package com.campus.coupon.agent.service;

import com.campus.coupon.agent.dto.response.AgentLogQueryResponse;
import com.campus.coupon.agent.dto.response.AgentLogQueryResponse.LogEntry;
import com.campus.coupon.agent.security.AgentApiException;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.io.BufferedReader;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.PriorityQueue;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;
import java.util.zip.GZIPInputStream;

/**
 * Controlled structured JSONL log query service (REQ-201 / api-spec.md §2.5).
 * Enforces directory whitelist, canonical path checks, streaming scan limits,
 * time span bounds, non-regex substring filtering, re-masking, and 256KB response cap.
 */
@Slf4j
@Service
public class AgentLogService {
    public static final int MAX_SCAN_LINES = 50_000;
    public static final long MAX_READ_BYTES = 32L * 1024 * 1024;
    public static final int MAX_RESPONSE_BYTES = 256 * 1024;
    public static final int MAX_LIMIT = 200;
    public static final int MAX_KEYWORD_LENGTH = 100;

    private static final Pattern SAFE_TRACE_ID = Pattern.compile("^[A-Za-z0-9_-]{1,64}$");
    private static final Pattern ARCHIVE_FILE_PATTERN =
            Pattern.compile("^campus-coupon\\.(\\d{4}-\\d{2}-\\d{2})\\.\\d+\\.jsonl\\.gz$");
    private static final Set<String> ALLOWED_LEVELS = Set.of("INFO", "WARN", "ERROR");
    private static final Duration MAX_SPAN_WITH_TRACE = Duration.ofHours(24);
    private static final Duration MAX_SPAN_WITHOUT_TRACE = Duration.ofHours(6);
    private static final Duration DEFAULT_SPAN_WITHOUT_TRACE = Duration.ofHours(1);

    private final ObjectMapper objectMapper;

    @Value("${app.agent.log-dir:logs}")
    private String logDir = "logs";

    public AgentLogService(ObjectMapper objectMapper) {
        this.objectMapper = objectMapper;
    }

    public AgentLogQueryResponse queryLogs(
            String traceId,
            String fromParam,
            String toParam,
            String levelParam,
            String keyword,
            int limit
    ) {
        String normalizedTraceId = normalizeTraceId(traceId);
        String normalizedLevel = normalizeLevel(levelParam);
        validateKeyword(keyword);
        if (limit < 1 || limit > MAX_LIMIT) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "limit 必须在 [1, 200] 范围内");
        }

        Instant now = Instant.now().truncatedTo(ChronoUnit.SECONDS);
        boolean hasTrace = normalizedTraceId != null;
        Instant to = parseOptionalInstant(toParam, "to", now);
        Instant defaultFrom = hasTrace ? to.minus(MAX_SPAN_WITH_TRACE) : to.minus(DEFAULT_SPAN_WITHOUT_TRACE);
        Instant from = parseOptionalInstant(fromParam, "from", defaultFrom);

        if (from.isAfter(to)) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "from 不能晚于 to");
        }
        Duration span = Duration.between(from, to);
        Duration maxSpan = hasTrace ? MAX_SPAN_WITH_TRACE : MAX_SPAN_WITHOUT_TRACE;
        if (span.compareTo(maxSpan) > 0) {
            throw new AgentApiException(
                    HttpStatus.BAD_REQUEST,
                    "INVALID_PARAMETER",
                    hasTrace ? "有 traceId 时查询跨度不得超过 24 小时" : "无 traceId 时查询跨度不得超过 6 小时"
            );
        }

        List<Path> candidateFiles = resolveCandidateFiles(from, to);
        ScanState scanState = new ScanState();
        // Min-heap by timestamp ascending: keep newest (limit + 1) matches without unbounded memory growth.
        PriorityQueue<TimestampedEntry> topMatches = new PriorityQueue<>(
                Comparator.comparing(TimestampedEntry::timestamp)
        );

        for (Path file : candidateFiles) {
            if (scanState.limitReached()) {
                scanState.truncated = true;
                break;
            }
            scanFile(file, from, to, normalizedTraceId, normalizedLevel, keyword, limit + 1, topMatches, scanState);
        }

        List<TimestampedEntry> sortedDesc = new ArrayList<>(topMatches);
        sortedDesc.sort(Comparator.comparing(TimestampedEntry::timestamp).reversed());

        boolean hasMore = sortedDesc.size() > limit;
        boolean truncated = scanState.truncated || hasMore;
        List<LogEntry> entries = new ArrayList<>(Math.min(limit, sortedDesc.size()));
        for (int i = 0; i < Math.min(limit, sortedDesc.size()); i++) {
            entries.add(sortedDesc.get(i).entry());
        }

        AgentLogQueryResponse response = new AgentLogQueryResponse(
                normalizedTraceId,
                from.truncatedTo(ChronoUnit.SECONDS).toString(),
                to.truncatedTo(ChronoUnit.SECONDS).toString(),
                entries.size(),
                hasMore,
                truncated,
                entries
        );

        enforceResponseSizeCap(response);
        return response;
    }

    private void scanFile(
            Path file,
            Instant from,
            Instant to,
            String traceId,
            String level,
            String keyword,
            int maxKept,
            PriorityQueue<TimestampedEntry> topMatches,
            ScanState scanState
    ) {
        boolean isGzip = file.getFileName().toString().endsWith(".gz");
        try (InputStream raw = Files.newInputStream(file);
             InputStream decoded = isGzip ? new GZIPInputStream(raw) : raw;
             CountingInputStream counting = new CountingInputStream(decoded, MAX_READ_BYTES, scanState);
             BufferedReader reader = new BufferedReader(new InputStreamReader(counting, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (scanState.limitReached()) {
                    scanState.truncated = true;
                    break;
                }
                scanState.linesScanned++;
                if (scanState.linesScanned > MAX_SCAN_LINES) {
                    scanState.truncated = true;
                    break;
                }
                if (line.isBlank()) {
                    continue;
                }
                TimestampedEntry matched = parseAndFilter(line, from, to, traceId, level, keyword);
                if (matched != null) {
                    topMatches.offer(matched);
                    if (topMatches.size() > maxKept) {
                        topMatches.poll();
                    }
                }
            }
        } catch (IOException e) {
            log.warn("读取日志归档文件失败（已跳过）: file={}, err={}", file.getFileName(), e.getMessage());
        }
    }

    private TimestampedEntry parseAndFilter(
            String line,
            Instant from,
            Instant to,
            String expectedTraceId,
            String expectedLevel,
            String keyword
    ) {
        JsonNode node;
        try {
            node = objectMapper.readTree(line);
        } catch (JsonProcessingException e) {
            return null;
        }
        if (node == null || !node.isObject()) {
            return null;
        }

        String tsRaw = node.path("timestamp").asText(null);
        Instant ts = tryParseInstant(tsRaw);
        if (ts == null || ts.isBefore(from) || ts.isAfter(to)) {
            return null;
        }

        String entryTraceId = node.path("traceId").asText("");
        if (expectedTraceId != null && !expectedTraceId.equals(entryTraceId)) {
            return null;
        }

        String entryLevel = node.path("level").asText("").toUpperCase(Locale.ROOT);
        if (expectedLevel != null && !expectedLevel.equals(entryLevel)) {
            return null;
        }

        String rawMessage = node.path("message").asText("");
        // M2-REV-002: mask before substring filtering to prevent blind probing of unmasked secrets in legacy logs.
        String maskedMessage = LogMaskingUtil.mask(rawMessage);
        if (keyword != null && !keyword.isEmpty() && !maskedMessage.contains(keyword)) {
            return null;
        }

        LogEntry entry = new LogEntry(
                ts.truncatedTo(ChronoUnit.SECONDS).toString(),
                entryLevel,
                node.path("logger").asText(""),
                entryTraceId,
                maskedMessage
        );
        return new TimestampedEntry(ts, entry);
    }

    private List<Path> resolveCandidateFiles(Instant from, Instant to) {
        Path baseDir = Path.of(logDir).toAbsolutePath().normalize();
        if (!Files.exists(baseDir) || !Files.isDirectory(baseDir)) {
            return List.of();
        }
        Path realBaseDir;
        try {
            realBaseDir = baseDir.toRealPath();
        } catch (IOException e) {
            return List.of();
        }

        LocalDate fromDate = from.atZone(ZoneOffset.UTC).toLocalDate();
        LocalDate toDate = to.atZone(ZoneOffset.UTC).toLocalDate();
        List<Path> files = new ArrayList<>();

        Path liveFile = baseDir.resolve("campus-coupon.jsonl").normalize();
        if (isSafeExistingFile(liveFile, baseDir, realBaseDir)) {
            files.add(liveFile);
        }

        try (Stream<Path> stream = Files.list(baseDir)) {
            List<Path> archives = stream
                    .filter(path -> {
                        String name = path.getFileName().toString();
                        Matcher matcher = ARCHIVE_FILE_PATTERN.matcher(name);
                        if (!matcher.matches()) {
                            return false;
                        }
                        try {
                            LocalDate archiveDate = LocalDate.parse(matcher.group(1));
                            return !archiveDate.isBefore(fromDate) && !archiveDate.isAfter(toDate);
                        } catch (DateTimeParseException e) {
                            return false;
                        }
                    })
                    .filter(path -> isSafeExistingFile(path, baseDir, realBaseDir))
                    .sorted(Comparator.comparing((Path p) -> p.getFileName().toString()).reversed())
                    .toList();
            files.addAll(archives);
        } catch (IOException e) {
            log.warn("列举日志目录失败: dir={}, err={}", baseDir, e.getMessage());
        }
        return files;
    }

    private boolean isSafeExistingFile(Path candidate, Path baseDir, Path realBaseDir) {
        Path normalized = candidate.toAbsolutePath().normalize();
        if (!normalized.startsWith(baseDir) || !Files.isRegularFile(normalized)) {
            return false;
        }
        try {
            return normalized.toRealPath().startsWith(realBaseDir);
        } catch (IOException e) {
            return false;
        }
    }

    private void enforceResponseSizeCap(AgentLogQueryResponse response) {
        List<LogEntry> logs = new ArrayList<>(response.getLogs());
        while (serializedBytes(response) > MAX_RESPONSE_BYTES && !logs.isEmpty()) {
            logs.remove(logs.size() - 1);
            response.setLogs(logs);
            response.setTotal(logs.size());
            response.setTruncated(true);
        }
    }

    private int serializedBytes(AgentLogQueryResponse response) {
        try {
            return objectMapper.writeValueAsBytes(response).length;
        } catch (JsonProcessingException e) {
            return Integer.MAX_VALUE;
        }
    }

    private String normalizeTraceId(String traceId) {
        if (traceId == null || traceId.isEmpty()) {
            return null;
        }
        if (!SAFE_TRACE_ID.matcher(traceId).matches()) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "traceId 格式非法");
        }
        return traceId;
    }

    private String normalizeLevel(String level) {
        if (level == null || level.isBlank()) {
            return null;
        }
        String upper = level.trim().toUpperCase(Locale.ROOT);
        if (!ALLOWED_LEVELS.contains(upper)) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "level 仅支持 INFO/WARN/ERROR");
        }
        return upper;
    }

    private void validateKeyword(String keyword) {
        if (keyword != null && keyword.length() > MAX_KEYWORD_LENGTH) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", "keyword 长度不得超过 100");
        }
    }

    private Instant parseOptionalInstant(String raw, String field, Instant defaultVal) {
        if (raw == null || raw.isBlank()) {
            return defaultVal;
        }
        Instant parsed = tryParseInstant(raw.trim());
        if (parsed == null) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", field + " 时间格式非法，需 ISO-8601 UTC");
        }
        return parsed;
    }

    private Instant tryParseInstant(String raw) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        try {
            return Instant.parse(raw);
        } catch (DateTimeParseException ignored) {
            try {
                return OffsetDateTime.parse(raw).toInstant();
            } catch (DateTimeParseException ignored2) {
                return null;
            }
        }
    }

    private record TimestampedEntry(Instant timestamp, LogEntry entry) {
    }

    private static final class ScanState {
        int linesScanned = 0;
        long bytesRead = 0L;
        boolean truncated = false;

        boolean limitReached() {
            return truncated || linesScanned >= MAX_SCAN_LINES || bytesRead >= MAX_READ_BYTES;
        }
    }

    private static final class CountingInputStream extends FilterInputStream {
        private final long maxBytes;
        private final ScanState state;

        CountingInputStream(InputStream in, long maxBytes, ScanState state) {
            super(in);
            this.maxBytes = maxBytes;
            this.state = state;
        }

        @Override
        public int read() throws IOException {
            if (state.bytesRead >= maxBytes) {
                state.truncated = true;
                return -1;
            }
            int b = super.read();
            if (b != -1) {
                state.bytesRead++;
            }
            return b;
        }

        @Override
        public int read(byte[] b, int off, int len) throws IOException {
            long remaining = maxBytes - state.bytesRead;
            if (remaining <= 0) {
                state.truncated = true;
                return -1;
            }
            int toRead = (int) Math.min(len, remaining);
            int n = super.read(b, off, toRead);
            if (n > 0) {
                state.bytesRead += n;
            }
            if (state.bytesRead >= maxBytes) {
                state.truncated = true;
            }
            return n;
        }
    }
}
