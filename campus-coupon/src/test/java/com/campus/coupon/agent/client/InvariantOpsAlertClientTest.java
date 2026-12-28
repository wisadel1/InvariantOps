package com.campus.coupon.agent.client;

import com.campus.coupon.agent.dto.request.AlertWebhookPayload;
import com.campus.coupon.common.TraceIdFilter;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.slf4j.MDC;

import java.io.IOException;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.OffsetDateTime;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.RejectedExecutionException;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class InvariantOpsAlertClientTest {

    @Mock
    private HttpClient httpClient;

    @Mock
    private ExecutorService executorService;

    private final ObjectMapper objectMapper = new ObjectMapper().registerModule(new JavaTimeModule());

    @Test
    void reportAnomalyAsync_disabled_doesNotSubmitOrSend() {
        InvariantOpsAlertClient client = new InvariantOpsAlertClient(
                objectMapper, httpClient, executorService, false, "http://localhost:8000", "secret", 2000
        );

        client.reportAnomalyAsync("RECONCILE_TASK", "STOCK_DRIFT", "T1", "HIGH", "drift", Map.of("diff", -2));

        verify(executorService, never()).execute(any());
    }

    @Test
    void reportAnomalyAsync_enabled_postsSnakeCaseJsonWithApiKeyHeader() throws Exception {
        @SuppressWarnings("unchecked")
        HttpResponse<String> response = mock(HttpResponse.class);
        when(response.statusCode()).thenReturn(200);
        when(httpClient.send(any(HttpRequest.class), any(HttpResponse.BodyHandler.class))).thenReturn(response);

        doAnswer(inv -> {
            Runnable r = inv.getArgument(0);
            r.run();
            return null;
        }).when(executorService).execute(any());

        InvariantOpsAlertClient client = new InvariantOpsAlertClient(
                objectMapper, httpClient, executorService, true, "http://localhost:8000/", "shared-key", 2000
        );

        MDC.put(TraceIdFilter.MDC_TRACE_ID_KEY, "tr_java_001");
        try {
            client.reportAnomalyAsync("RECONCILE_TASK", "STOCK_DRIFT", "T202601", "HIGH", "库存差异", Map.of("diff", -5));
        } finally {
            MDC.remove(TraceIdFilter.MDC_TRACE_ID_KEY);
        }

        ArgumentCaptor<HttpRequest> reqCaptor = ArgumentCaptor.forClass(HttpRequest.class);
        verify(httpClient).send(reqCaptor.capture(), any());
        HttpRequest sent = reqCaptor.getValue();
        assertEquals("http://localhost:8000/alerts/webhook", sent.uri().toString());
        assertEquals("shared-key", sent.headers().firstValue("X-Agent-Api-Key").orElse(""));
        assertEquals("tr_java_001", sent.headers().firstValue(TraceIdFilter.TRACE_ID_HEADER).orElse(""));

        String json = objectMapper.writeValueAsString(AlertWebhookPayload.builder()
                .source("RECONCILE_TASK")
                .anomalyType("STOCK_DRIFT")
                .templateNo("T202601")
                .severity("HIGH")
                .message("库存差异")
                .metadata(Map.of("diff", -5))
                .occurredAt(OffsetDateTime.now())
                .build());
        assertTrue(json.contains("\"anomaly_type\""));
        assertTrue(json.contains("\"template_no\""));
        assertTrue(json.contains("\"occurred_at\""));
    }

    @Test
    void reportAnomalyAsync_httpFailureOrRejectedExecution_neverThrows() throws Exception {
        doThrow(new IOException("connection refused"))
                .when(httpClient).send(any(HttpRequest.class), any());
        InvariantOpsAlertClient client = new InvariantOpsAlertClient(
                objectMapper, httpClient, executorService, true, "http://localhost:8000", "shared-key", 2000
        );

        assertDoesNotThrow(() -> client.sendBlocking(AlertWebhookPayload.builder()
                .source("CLAIM_DLQ")
                .anomalyType("CLAIM_DLQ")
                .templateNo("T1")
                .severity("HIGH")
                .message("dlq")
                .build()));

        doThrow(new RejectedExecutionException("queue full")).when(executorService).execute(any());
        assertDoesNotThrow(() -> client.reportAnomalyAsync(
                "CLAIM_DLQ", "CLAIM_DLQ", "T1", "HIGH", "dlq", Map.of()
        ));
    }
}
