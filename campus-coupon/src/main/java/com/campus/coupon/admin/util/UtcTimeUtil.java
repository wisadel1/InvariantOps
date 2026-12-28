package com.campus.coupon.admin.util;

import com.campus.coupon.agent.security.AgentApiException;
import org.springframework.http.HttpStatus;

import java.time.Instant;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;

/**
 * UTC normalization helper (ADR-012 / COND-02).
 * Truncates timestamps to whole seconds so hash inputs and MySQL DATETIME stay consistent.
 */
public final class UtcTimeUtil {
    private UtcTimeUtil() {
    }

    public static LocalDateTime nowUtcSeconds() {
        return LocalDateTime.now(ZoneOffset.UTC).truncatedTo(ChronoUnit.SECONDS);
    }

    public static LocalDateTime normalizeToUtcSeconds(LocalDateTime value) {
        return value == null ? null : value.truncatedTo(ChronoUnit.SECONDS);
    }

    public static String formatUtcIso(LocalDateTime utcDateTime) {
        if (utcDateTime == null) {
            return null;
        }
        return utcDateTime.truncatedTo(ChronoUnit.SECONDS).toInstant(ZoneOffset.UTC).toString();
    }

    public static LocalDateTime parseUtcIsoToLocalDateTime(String raw, String fieldName) {
        if (raw == null || raw.isBlank()) {
            throw new AgentApiException(HttpStatus.BAD_REQUEST, "INVALID_PARAMETER", fieldName + " 不能为空");
        }
        Instant instant;
        try {
            instant = Instant.parse(raw.trim());
        } catch (DateTimeParseException e) {
            try {
                instant = OffsetDateTime.parse(raw.trim()).toInstant();
            } catch (DateTimeParseException e2) {
                throw new AgentApiException(
                        HttpStatus.BAD_REQUEST,
                        "INVALID_PARAMETER",
                        fieldName + " 必须是合法 ISO-8601 UTC 时间戳"
                );
            }
        }
        return LocalDateTime.ofInstant(instant.truncatedTo(ChronoUnit.SECONDS), ZoneOffset.UTC);
    }
}
