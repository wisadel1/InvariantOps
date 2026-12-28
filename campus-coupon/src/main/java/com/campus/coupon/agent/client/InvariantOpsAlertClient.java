package com.campus.coupon.agent.client;

import com.campus.coupon.agent.dto.request.AlertWebhookPayload;
import com.campus.coupon.common.TraceIdFilter;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PreDestroy;
import lombok.extern.slf4j.Slf4j;
import org.slf4j.MDC;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.Map;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/**
 * InvariantOps 异常告警异步上报客户端。
 * 采用有界线程池 + 短超时 + DiscardPolicy 严格隔离，确保诊断服务不可用时绝不阻塞或影响主业务流程。
 */
@Slf4j
@Component
public class InvariantOpsAlertClient {
    private final ObjectMapper objectMapper;
    private final HttpClient httpClient;
    private final ExecutorService executor;
    private final boolean alertEnabled;
    private final String baseUrl;
    private final String apiKey;
    private final long timeoutMs;

    @Autowired
    public InvariantOpsAlertClient(
            ObjectMapper objectMapper,
            @Value("${app.invariantops.alert-enabled:false}") boolean alertEnabled,
            @Value("${app.invariantops.base-url:http://localhost:8000}") String baseUrl,
            @Value("${app.invariantops.api-key:${app.agent.api-key:}}") String apiKey,
            @Value("${app.invariantops.timeout-ms:2000}") long timeoutMs
    ) {
        this(
                objectMapper,
                HttpClient.newBuilder()
                        .connectTimeout(Duration.ofMillis(Math.max(500L, timeoutMs)))
                        .build(),
                new ThreadPoolExecutor(
                        1,
                        2,
                        60L,
                        TimeUnit.SECONDS,
                        new ArrayBlockingQueue<>(100),
                        runnable -> {
                            Thread t = new Thread(runnable, "invariantops-alert");
                            t.setDaemon(true);
                            return t;
                        },
                        new ThreadPoolExecutor.DiscardPolicy()
                ),
                alertEnabled,
                baseUrl,
                apiKey,
                timeoutMs
        );
    }

    InvariantOpsAlertClient(
            ObjectMapper objectMapper,
            HttpClient httpClient,
            ExecutorService executor,
            boolean alertEnabled,
            String baseUrl,
            String apiKey,
            long timeoutMs
    ) {
        this.objectMapper = objectMapper;
        this.httpClient = httpClient;
        this.executor = executor;
        this.alertEnabled = alertEnabled;
        this.baseUrl = baseUrl == null ? "" : baseUrl.replaceAll("/+$", "");
        this.apiKey = apiKey == null ? "" : apiKey;
        this.timeoutMs = Math.max(500L, timeoutMs);
    }

    public void reportAnomalyAsync(
            String source,
            String anomalyType,
            String templateNo,
            String severity,
            String message,
            Map<String, Object> metadata
    ) {
        reportAnomalyAsync(AlertWebhookPayload.builder()
                .source(source)
                .anomalyType(anomalyType)
                .templateNo(templateNo)
                .severity(severity)
                .message(message)
                .metadata(metadata)
                .occurredAt(OffsetDateTime.now())
                .build());
    }

    public void reportAnomalyAsync(AlertWebhookPayload payload) {
        if (!alertEnabled || payload == null || isBlank(payload.getTemplateNo())
                || isBlank(baseUrl) || isBlank(apiKey)) {
            return;
        }
        // 在提交线程捕获 MDC traceId，防止异步线程池丢失 ThreadLocal 上下文
        String traceId = MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY);
        try {
            executor.execute(() -> sendBlocking(payload, traceId));
        } catch (Exception e) {
            log.warn("提交InvariantOps告警任务失败（已忽略，不影响主流程）：templateNo={}, anomalyType={}",
                    payload.getTemplateNo(), payload.getAnomalyType(), e);
        }
    }

    void sendBlocking(AlertWebhookPayload payload) {
        sendBlocking(payload, MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY));
    }

    void sendBlocking(AlertWebhookPayload payload, String traceId) {
        String prevTrace = MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY);
        if (!isBlank(traceId)) {
            MDC.put(TraceIdFilter.MDC_TRACE_ID_KEY, traceId);
        }
        try {
            String body = objectMapper.writeValueAsString(payload);
            HttpRequest.Builder reqBuilder = HttpRequest.newBuilder()
                    .uri(URI.create(baseUrl + "/alerts/webhook"))
                    .timeout(Duration.ofMillis(timeoutMs))
                    .header("Content-Type", "application/json")
                    .header("X-Agent-Api-Key", apiKey);
            if (!isBlank(traceId)) {
                reqBuilder.header(TraceIdFilter.TRACE_ID_HEADER, traceId);
            }
            HttpRequest request = reqBuilder
                    .POST(HttpRequest.BodyPublishers.ofString(body))
                    .build();

            HttpResponse<String> response = httpClient.send(request, HttpResponse.BodyHandlers.ofString());
            if (response.statusCode() < 200 || response.statusCode() >= 300) {
                log.warn("InvariantOps告警上报返回非2xx状态：status={}, templateNo={}, anomalyType={}, body={}",
                        response.statusCode(), payload.getTemplateNo(), payload.getAnomalyType(), response.body());
            } else {
                log.info("InvariantOps告警上报成功：templateNo={}, anomalyType={}, source={}",
                        payload.getTemplateNo(), payload.getAnomalyType(), payload.getSource());
            }
        } catch (Exception e) {
            if (e instanceof InterruptedException) {
                Thread.currentThread().interrupt();
            }
            log.warn("InvariantOps告警上报失败（已隔离）：templateNo={}, anomalyType={}, err={}",
                    payload.getTemplateNo(), payload.getAnomalyType(), e.getMessage());
        } finally {
            if (prevTrace != null) {
                MDC.put(TraceIdFilter.MDC_TRACE_ID_KEY, prevTrace);
            } else {
                MDC.remove(TraceIdFilter.MDC_TRACE_ID_KEY);
            }
        }
    }

    @PreDestroy
    public void shutdown() {
        executor.shutdown();
    }

    private boolean isBlank(String value) {
        return value == null || value.isBlank();
    }
}
