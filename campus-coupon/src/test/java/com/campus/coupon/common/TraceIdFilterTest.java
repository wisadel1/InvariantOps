package com.campus.coupon.common;

import jakarta.servlet.FilterChain;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class TraceIdFilterTest {

    private final TraceIdFilter filter = new TraceIdFilter();

    @Test
    void doFilter_preservesValidIncomingTraceIdAndCleansMdc() throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest("GET", "/health/check");
        req.addHeader(TraceIdFilter.TRACE_ID_HEADER, "trace_abc-123");
        MockHttpServletResponse resp = new MockHttpServletResponse();

        AtomicReference<String> insideMdc = new AtomicReference<>();
        FilterChain chain = (request, response) -> insideMdc.set(MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY));

        filter.doFilter(req, resp, chain);

        assertEquals("trace_abc-123", insideMdc.get());
        assertEquals("trace_abc-123", resp.getHeader(TraceIdFilter.TRACE_ID_HEADER));
        assertNull(MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY));
    }

    @Test
    void doFilter_generatesTraceIdWhenMissingOrUnsafe() throws Exception {
        MockHttpServletRequest req = new MockHttpServletRequest("GET", "/health/check");
        req.addHeader(TraceIdFilter.TRACE_ID_HEADER, "bad\nvalue");
        MockHttpServletResponse resp = new MockHttpServletResponse();

        AtomicReference<String> insideMdc = new AtomicReference<>();
        FilterChain chain = (request, response) -> insideMdc.set(MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY));

        filter.doFilter(req, resp, chain);

        assertNotNull(insideMdc.get());
        assertTrue(insideMdc.get().matches("^[a-f0-9]{16}$"));
        assertEquals(insideMdc.get(), resp.getHeader(TraceIdFilter.TRACE_ID_HEADER));
        assertNull(MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY));
    }
}
