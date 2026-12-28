package com.campus.coupon.agent.service;

import com.campus.coupon.agent.dto.response.AgentLogQueryResponse;
import com.campus.coupon.agent.security.AgentApiException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.http.HttpStatus;
import org.springframework.test.util.ReflectionTestUtils;

import java.io.BufferedWriter;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.Map;
import java.util.zip.GZIPOutputStream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class AgentLogServiceTest {

    @TempDir
    Path tempDir;

    private final ObjectMapper objectMapper = new ObjectMapper();
    private AgentLogService service;

    @BeforeEach
    void setUp() {
        service = new AgentLogService(objectMapper);
        ReflectionTestUtils.setField(service, "logDir", tempDir.toString());
    }

    @Test
    void queryLogs_exactTraceIdAndArchiveGzip_returnsDescendingAndMasked() throws Exception {
        Instant now = Instant.now().truncatedTo(ChronoUnit.SECONDS);
        Instant earlier = now.minus(10, ChronoUnit.MINUTES);
        String dateStr = now.atZone(ZoneOffset.UTC).toLocalDate().toString();

        Path live = tempDir.resolve("campus-coupon.jsonl");
        Files.writeString(live,
                jsonLine(now, "ERROR", "diag-1", "failed token=leak1") + "\n"
                        + jsonLine(now, "INFO", "diag-2", "other trace") + "\n",
                StandardCharsets.UTF_8);

        Path gz = tempDir.resolve("campus-coupon." + dateStr + ".0.jsonl.gz");
        try (BufferedWriter writer = new BufferedWriter(
                new OutputStreamWriter(new GZIPOutputStream(Files.newOutputStream(gz)), StandardCharsets.UTF_8))) {
            writer.write(jsonLine(earlier, "WARN", "diag-1", "archived clue password=leak2"));
            writer.newLine();
        }

        AgentLogQueryResponse resp = service.queryLogs(
                "diag-1",
                now.minus(1, ChronoUnit.HOURS).toString(),
                now.plus(1, ChronoUnit.MINUTES).toString(),
                null,
                null,
                50
        );

        assertEquals(2, resp.getTotal());
        assertFalse(resp.getHasMore());
        assertFalse(resp.getTruncated());
        assertEquals("ERROR", resp.getLogs().get(0).getLevel());
        assertEquals("WARN", resp.getLogs().get(1).getLevel());
        assertFalse(resp.getLogs().get(0).getMessage().contains("leak1"));
        assertFalse(resp.getLogs().get(1).getMessage().contains("leak2"));
    }

    @Test
    void queryLogs_scanLineLimit_setsTruncatedTrue() throws Exception {
        Instant now = Instant.now().truncatedTo(ChronoUnit.SECONDS);
        Path live = tempDir.resolve("campus-coupon.jsonl");
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < AgentLogService.MAX_SCAN_LINES + 10; i++) {
            sb.append(jsonLine(now, "INFO", "other", "noise")).append('\n');
        }
        Files.writeString(live, sb.toString(), StandardCharsets.UTF_8);

        AgentLogQueryResponse resp = service.queryLogs(
                "diag-missing",
                now.minus(1, ChronoUnit.HOURS).toString(),
                now.plus(1, ChronoUnit.MINUTES).toString(),
                null,
                null,
                10
        );

        assertEquals(0, resp.getTotal());
        assertTrue(resp.getTruncated());
    }

    @Test
    void queryLogs_keywordCannotProbeUnmaskedSecret() throws Exception {
        Instant now = Instant.now().truncatedTo(ChronoUnit.SECONDS);
        Path live = tempDir.resolve("campus-coupon.jsonl");
        Files.writeString(live,
                jsonLine(now, "ERROR", "diag-sec", "legacy log password=superSecretProbe leaked") + "\n",
                StandardCharsets.UTF_8);

        AgentLogQueryResponse probed = service.queryLogs(
                "diag-sec",
                now.minus(1, ChronoUnit.HOURS).toString(),
                now.plus(1, ChronoUnit.MINUTES).toString(),
                null,
                "superSecretProbe",
                50
        );
        assertEquals(0, probed.getTotal());

        AgentLogQueryResponse matchedMasked = service.queryLogs(
                "diag-sec",
                now.minus(1, ChronoUnit.HOURS).toString(),
                now.plus(1, ChronoUnit.MINUTES).toString(),
                null,
                "password=***",
                50
        );
        assertEquals(1, matchedMasked.getTotal());
        assertFalse(matchedMasked.getLogs().get(0).getMessage().contains("superSecretProbe"));
    }

    @Test
    void queryLogs_oversizedResponse_enforces256KbCapAndTruncates() throws Exception {
        Instant now = Instant.now().truncatedTo(ChronoUnit.SECONDS);
        String bigMessage = "A".repeat(40_000);
        Path live = tempDir.resolve("campus-coupon.jsonl");
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < 10; i++) {
            sb.append(jsonLine(now.minusSeconds(i), "INFO", "diag-big", bigMessage)).append('\n');
        }
        Files.writeString(live, sb.toString(), StandardCharsets.UTF_8);

        AgentLogQueryResponse resp = service.queryLogs(
                "diag-big",
                now.minus(1, ChronoUnit.HOURS).toString(),
                now.plus(1, ChronoUnit.MINUTES).toString(),
                null,
                null,
                20
        );

        byte[] serialized = objectMapper.writeValueAsBytes(resp);
        assertTrue(serialized.length <= AgentLogService.MAX_RESPONSE_BYTES);
        assertTrue(resp.getTruncated());
        assertTrue(resp.getTotal() < 10 && resp.getTotal() > 0);
    }

    @Test
    void queryLogs_invalidParams_rejectWith400() {
        Instant now = Instant.now().truncatedTo(ChronoUnit.SECONDS);

        // Path traversal / newline in traceId
        assertEquals(HttpStatus.BAD_REQUEST, assertThrows(AgentApiException.class,
                () -> service.queryLogs("../etc/passwd", null, null, null, null, 10)).getHttpStatus());
        assertEquals(HttpStatus.BAD_REQUEST, assertThrows(AgentApiException.class,
                () -> service.queryLogs("diag\n1", null, null, null, null, 10)).getHttpStatus());

        // limit > 200
        assertEquals(HttpStatus.BAD_REQUEST, assertThrows(AgentApiException.class,
                () -> service.queryLogs("diag-1", null, null, null, null, 201)).getHttpStatus());

        // span > 24h with traceId
        assertEquals(HttpStatus.BAD_REQUEST, assertThrows(AgentApiException.class,
                () -> service.queryLogs("diag-1",
                        now.minus(25, ChronoUnit.HOURS).toString(),
                        now.toString(), null, null, 10)).getHttpStatus());

        // span > 6h without traceId
        assertEquals(HttpStatus.BAD_REQUEST, assertThrows(AgentApiException.class,
                () -> service.queryLogs(null,
                        now.minus(7, ChronoUnit.HOURS).toString(),
                        now.toString(), null, null, 10)).getHttpStatus());

        // keyword > 100 chars
        assertEquals(HttpStatus.BAD_REQUEST, assertThrows(AgentApiException.class,
                () -> service.queryLogs("diag-1", null, null, null, "x".repeat(101), 10)).getHttpStatus());
    }

    private String jsonLine(Instant ts, String level, String traceId, String message) throws Exception {
        return objectMapper.writeValueAsString(Map.of(
                "timestamp", ts.toString(),
                "level", level,
                "logger", "TestLogger",
                "traceId", traceId,
                "message", message
        ));
    }
}
