package com.campus.coupon.agent.service;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.LoggingEvent;
import com.campus.coupon.common.JsonLineLogLayout;
import com.campus.coupon.common.TraceIdFilter;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class LogMaskingUtilAndLayoutTest {

    private final ObjectMapper objectMapper = new ObjectMapper();

    @Test
    void mask_redactsAllSensitiveHeadersKeysAndUriCredentials() {
        String raw = "X-Agent-Api-Key: ag123 X-Admin-Api-Key=ad456 X-Api-Key: ui789 "
                + "api-key=k1 api_key=k2 Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc "
                + "password=p1 secret=s1 token=t1 redis://admin:uriPass@localhost:6379 "
                + "{\"api_key\":\"jsonKey\",\"password\":\"jsonPwd\"}";

        String masked = LogMaskingUtil.mask(raw);

        for (String leak : new String[]{
                "ag123", "ad456", "ui789", "k1", "k2",
                "eyJhbGciOiJIUzI1NiJ9.abc", "p1", "s1", "t1",
                "uriPass", "jsonKey", "jsonPwd"
        }) {
            assertFalse(masked.contains(leak), "Secret leaked: " + leak + " in " + masked);
        }
        assertTrue(masked.contains("redis://***@localhost:6379"));
        assertTrue(masked.contains("Bearer ***"));
    }

    @Test
    void jsonLineLogLayout_outputsSingleLineValidJsonWithTraceIdAndEscaping() throws Exception {
        JsonLineLogLayout layout = new JsonLineLogLayout();
        layout.start();
        Logger logger = (Logger) LoggerFactory.getLogger("com.campus.coupon.test.Logger");
        LoggingEvent event = new LoggingEvent(
                Logger.FQCN,
                logger,
                Level.ERROR,
                "line1 \"quoted\"\nline2 password=mySecretValue X-Api-Key: topSecret",
                null,
                null
        );
        event.setMDCPropertyMap(Map.of(TraceIdFilter.MDC_TRACE_ID_KEY, "diag-log-01"));

        String rendered = layout.doLayout(event);

        assertTrue(rendered.endsWith("\n"));
        String singleLine = rendered.substring(0, rendered.length() - 1);
        assertFalse(singleLine.contains("\n"), "JSONL record must be a single line");

        JsonNode node = objectMapper.readTree(singleLine);
        assertEquals("ERROR", node.get("level").asText());
        assertEquals("diag-log-01", node.get("traceId").asText());
        assertTrue(node.get("timestamp").asText().endsWith("Z"));
        String msg = node.get("message").asText();
        assertTrue(msg.contains("line1 \"quoted\"\nline2"));
        assertFalse(msg.contains("mySecretValue"));
        assertFalse(msg.contains("topSecret"));
    }
}
