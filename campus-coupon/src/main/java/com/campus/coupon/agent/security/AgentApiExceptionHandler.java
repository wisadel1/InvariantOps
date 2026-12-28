package com.campus.coupon.agent.security;

import com.campus.coupon.agent.dto.response.AgentApiErrorResponse;
import com.campus.coupon.common.BusinessException;
import com.campus.coupon.common.ErrorCode;
import com.campus.coupon.common.TraceIdFilter;
import com.fasterxml.jackson.databind.exc.InvalidFormatException;
import lombok.extern.slf4j.Slf4j;
import org.slf4j.MDC;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingServletRequestParameterException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;

import java.util.Map;
import java.util.UUID;

/**
 * Scoped exception handler for Agent and Admin APIs only.
 * Leaves existing user-facing controllers on GlobalExceptionHandler (HTTP 200 Result<T>).
 */
@Slf4j
@Order(Ordered.HIGHEST_PRECEDENCE)
@RestControllerAdvice(basePackages = {
        "com.campus.coupon.agent.controller",
        "com.campus.coupon.admin.controller"
})
public class AgentApiExceptionHandler {

    @ExceptionHandler(AgentApiException.class)
    public ResponseEntity<AgentApiErrorResponse> handleAgentApiException(AgentApiException ex) {
        log.warn("Agent/Admin API error: status={}, code={}, message={}",
                ex.getHttpStatus().value(), ex.getCode(), ex.getMessage());
        return ResponseEntity.status(ex.getHttpStatus())
                .body(AgentApiErrorResponse.of(
                        ex.getCode(),
                        ex.getMessage(),
                        currentTraceId(),
                        ex.getDetails()
                ));
    }

    @ExceptionHandler(BusinessException.class)
    public ResponseEntity<AgentApiErrorResponse> handleBusinessException(BusinessException ex) {
        HttpStatus status = mapBusinessStatus(ex.getCode());
        String code = mapBusinessCode(ex.getCode());
        log.warn("Agent/Admin business error: httpStatus={}, bizCode={}, message={}",
                status.value(), ex.getCode(), ex.getMessage());
        return ResponseEntity.status(status)
                .body(AgentApiErrorResponse.of(
                        code,
                        ex.getMessage(),
                        currentTraceId(),
                        Map.of("businessCode", ex.getCode())
                ));
    }

    @ExceptionHandler(DuplicateKeyException.class)
    public ResponseEntity<AgentApiErrorResponse> handleDuplicateKeyException(DuplicateKeyException ex) {
        log.warn("Agent/Admin duplicate key conflict: {}", ex.getMessage());
        return ResponseEntity.status(HttpStatus.CONFLICT)
                .body(AgentApiErrorResponse.of(
                        "DUPLICATE_KEY_CONFLICT",
                        "唯一索引冲突（可能为并发重复提交），请重试或查询最新状态",
                        currentTraceId(),
                        Map.of()
                ));
    }

    @ExceptionHandler(DataAccessException.class)
    public ResponseEntity<AgentApiErrorResponse> handleDataAccessException(DataAccessException ex) {
        log.error("Agent/Admin database unavailable", ex);
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                .body(AgentApiErrorResponse.of(
                        "MYSQL_UNAVAILABLE",
                        "数据库服务暂时不可用",
                        currentTraceId(),
                        Map.of()
                ));
    }

    @ExceptionHandler(MethodArgumentNotValidException.class)
    public ResponseEntity<AgentApiErrorResponse> handleValidation(MethodArgumentNotValidException ex) {
        String message = ex.getBindingResult().getFieldErrors().stream().findFirst()
                .map(err -> err.getField() + ": " + err.getDefaultMessage())
                .orElse("请求参数校验失败");
        return ResponseEntity.status(HttpStatus.BAD_REQUEST)
                .body(AgentApiErrorResponse.of(
                        "INVALID_PARAMETER",
                        message,
                        currentTraceId(),
                        Map.of()
                ));
    }

    @ExceptionHandler({
            MethodArgumentTypeMismatchException.class,
            MissingServletRequestParameterException.class,
            IllegalArgumentException.class
    })
    public ResponseEntity<AgentApiErrorResponse> handleBadRequest(Exception ex) {
        return ResponseEntity.status(HttpStatus.BAD_REQUEST)
                .body(AgentApiErrorResponse.of(
                        "INVALID_PARAMETER",
                        ex.getMessage() != null ? ex.getMessage() : "请求参数错误",
                        currentTraceId(),
                        Map.of()
                ));
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    public ResponseEntity<AgentApiErrorResponse> handleUnreadableBody(HttpMessageNotReadableException ex) {
        Throwable mostSpecific = ex.getMostSpecificCause();
        if (mostSpecific instanceof AgentApiException agentEx) {
            return handleAgentApiException(agentEx);
        }
        Throwable cursor = ex.getCause();
        while (cursor != null) {
            if (cursor instanceof AgentApiException agentEx) {
                return handleAgentApiException(agentEx);
            }
            cursor = cursor.getCause();
        }
        if (mostSpecific instanceof InvalidFormatException ife
                && ife.getTargetType() != null
                && ife.getTargetType().isEnum()) {
            return ResponseEntity.status(HttpStatus.UNPROCESSABLE_ENTITY)
                    .body(AgentApiErrorResponse.of(
                            "INVALID_ENUM_VALUE",
                            "受控枚举值非法",
                            currentTraceId(),
                            Map.of()
                    ));
        }
        if (mostSpecific != null && mostSpecific.getClass().getSimpleName().equals("UnrecognizedPropertyException")) {
            return ResponseEntity.status(HttpStatus.UNPROCESSABLE_ENTITY)
                    .body(AgentApiErrorResponse.of(
                            "PROPOSAL_FORBIDDEN_FIELD",
                            "请求包含未知或禁止字段",
                            currentTraceId(),
                            Map.of()
                    ));
        }
        return ResponseEntity.status(HttpStatus.BAD_REQUEST)
                .body(AgentApiErrorResponse.of(
                        "INVALID_REQUEST_BODY",
                        "请求体格式无效",
                        currentTraceId(),
                        Map.of()
                ));
    }

    @ExceptionHandler(Exception.class)
    public ResponseEntity<AgentApiErrorResponse> handleUnexpected(Exception ex) {
        log.error("Agent/Admin unexpected error", ex);
        return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR)
                .body(AgentApiErrorResponse.of(
                        "INTERNAL_ERROR",
                        "服务内部错误",
                        currentTraceId(),
                        Map.of()
                ));
    }

    private HttpStatus mapBusinessStatus(Integer code) {
        if (ErrorCode.TEMPLATE_NOT_FOUND.getCode().equals(code)
                || ErrorCode.ORDER_NOT_FOUND.getCode().equals(code)) {
            return HttpStatus.NOT_FOUND;
        }
        if (ErrorCode.UNAUTHORIZED.getCode().equals(code)) {
            return HttpStatus.UNAUTHORIZED;
        }
        return HttpStatus.BAD_REQUEST;
    }

    private String mapBusinessCode(Integer code) {
        if (ErrorCode.TEMPLATE_NOT_FOUND.getCode().equals(code)) {
            return "TEMPLATE_NOT_FOUND";
        }
        if (ErrorCode.ORDER_NOT_FOUND.getCode().equals(code)) {
            return "ORDER_NOT_FOUND";
        }
        if (ErrorCode.UNAUTHORIZED.getCode().equals(code)) {
            return "UNAUTHORIZED";
        }
        if (ErrorCode.INVALID_PARAMETER.getCode().equals(code)) {
            return "INVALID_PARAMETER";
        }
        return "BUSINESS_ERROR";
    }

    static String currentTraceId() {
        String traceId = MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY);
        if (traceId == null || traceId.isBlank()) {
            return UUID.randomUUID().toString().replace("-", "").substring(0, 16);
        }
        return traceId;
    }
}
