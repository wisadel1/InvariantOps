package com.campus.coupon.common;

import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.classic.spi.IThrowableProxy;
import ch.qos.logback.classic.spi.ThrowableProxyUtil;
import ch.qos.logback.core.LayoutBase;
import com.campus.coupon.agent.service.LogMaskingUtil;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Lightweight Logback layout emitting one valid, masked JSON object per line (ADR-010 / REQ-201).
 */
public class JsonLineLogLayout extends LayoutBase<ILoggingEvent> {
    private static final ObjectMapper OBJECT_MAPPER = new ObjectMapper();

    @Override
    public String doLayout(ILoggingEvent event) {
        Map<String, Object> record = new LinkedHashMap<>();
        record.put("timestamp", Instant.ofEpochMilli(event.getTimeStamp())
                .truncatedTo(ChronoUnit.SECONDS)
                .toString());
        record.put("level", event.getLevel() != null ? event.getLevel().toString() : "INFO");
        record.put("logger", event.getLoggerName());
        String traceId = event.getMDCPropertyMap() != null
                ? event.getMDCPropertyMap().get(TraceIdFilter.MDC_TRACE_ID_KEY)
                : null;
        record.put("traceId", traceId == null ? "" : traceId);

        String message = event.getFormattedMessage();
        IThrowableProxy throwable = event.getThrowableProxy();
        if (throwable != null) {
            String stack = ThrowableProxyUtil.asString(throwable);
            message = (message == null ? "" : message) + "\n" + stack;
        }
        record.put("message", LogMaskingUtil.mask(message == null ? "" : message));

        try {
            return OBJECT_MAPPER.writeValueAsString(record) + "\n";
        } catch (JsonProcessingException e) {
            return "{\"timestamp\":\"" + Instant.now().truncatedTo(ChronoUnit.SECONDS)
                    + "\",\"level\":\"ERROR\",\"logger\":\"JsonLineLogLayout\",\"traceId\":\"\",\"message\":\"log serialization failed\"}\n";
        }
    }
}
