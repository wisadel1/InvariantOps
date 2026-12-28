package com.campus.coupon.coupon.task;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.campus.coupon.agent.client.InvariantOpsAlertClient;
import com.campus.coupon.common.TraceIdFilter;
import com.campus.coupon.coupon.constant.CouponRedisKeys;
import com.campus.coupon.template.entity.CouponTemplate;
import com.campus.coupon.template.mapper.CouponTemplateMapper;
import jakarta.annotation.Resource;
import lombok.extern.slf4j.Slf4j;
import org.slf4j.MDC;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Map;
import java.util.UUID;

@Slf4j
@Component
public class CouponReconcileTask {
    @Resource
    private CouponTemplateMapper couponTemplateMapper;

    @Resource
    private StringRedisTemplate stringRedisTemplate;

    @Autowired(required = false)
    private InvariantOpsAlertClient alertClient;

    @Scheduled(fixedDelay = 5 * 60 * 1000)
    public void reconcile() {
        String traceId = "rec-" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        String previousTraceId = MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY);
        MDC.put(TraceIdFilter.MDC_TRACE_ID_KEY, traceId);
        try {
            long lastId = 0L;
            while (true) {
                List<CouponTemplate> templates = couponTemplateMapper.selectList(
                        new LambdaQueryWrapper<CouponTemplate>()
                                .eq(CouponTemplate::getStatus, 1)
                                .gt(CouponTemplate::getId, lastId)
                                .orderByAsc(CouponTemplate::getId)
                                .last("LIMIT 100")
                );
                if (templates.isEmpty()) {
                    break;
                }

                for (CouponTemplate t : templates) {
                    lastId = t.getId();
                    reconcileSingleTemplate(t);
                }
            }
        } finally {
            if (previousTraceId == null) {
                MDC.remove(TraceIdFilter.MDC_TRACE_ID_KEY);
            } else {
                MDC.put(TraceIdFilter.MDC_TRACE_ID_KEY, previousTraceId);
            }
        }
    }

    private void reconcileSingleTemplate(CouponTemplate t) {
        String key = CouponRedisKeys.stockKey(t.getId());
        int dbRemaining = Math.max(0, t.getTotalQuantity() - t.getIssuedQuantity());

        String redisStock = stringRedisTemplate.opsForValue().get(key);
        if (redisStock == null) {
            notifyAlert("REDIS_STOCK_MISSING", t.getTemplateNo(), "Stock missing, stop and reconcile",
                    Map.of("templateId", t.getId(), "dbRemaining", dbRemaining));
            return;
        }

        long parsedRedisStock;
        try {
            parsedRedisStock = Long.parseLong(redisStock);
        } catch (NumberFormatException e) {
            log.error("模板[{}] Redis库存数据格式异常，跳过本条核对：raw={}",
                    t.getTemplateNo(), redisStock, e);
            notifyAlert(
                    "REDIS_STOCK_INVALID",
                    t.getTemplateNo(),
                    "Redis库存格式非数字: " + redisStock,
                    Map.of("rawRedisStock", redisStock, "dbRemaining", dbRemaining)
            );
            return;
        }

        long diff = parsedRedisStock - dbRemaining;
        if (diff != 0) {
            log.warn("模板[{}] Redis库存与DB差异：redis={}, dbRemaining={}, diff={}",
                    t.getTemplateNo(), parsedRedisStock, dbRemaining, diff);
            notifyAlert(
                    "STOCK_DRIFT",
                    t.getTemplateNo(),
                    String.format("模板[%s] Redis与DB库存差异: diff=%d", t.getTemplateNo(), diff),
                    Map.of("redisStock", parsedRedisStock, "dbRemaining", dbRemaining, "diff", diff)
            );
        }
    }

    private void notifyAlert(String anomalyType, String templateNo, String message, Map<String, Object> metadata) {
        if (alertClient != null) {
            alertClient.reportAnomalyAsync("RECONCILE_TASK", anomalyType, templateNo, "HIGH", message, metadata);
        }
    }
}
