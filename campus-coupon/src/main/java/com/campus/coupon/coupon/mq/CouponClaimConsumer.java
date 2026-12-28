package com.campus.coupon.coupon.mq;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.campus.coupon.agent.client.InvariantOpsAlertClient;
import com.campus.coupon.common.BusinessException;
import com.campus.coupon.common.ErrorCode;
import com.campus.coupon.common.TraceIdFilter;
import com.campus.coupon.coupon.config.CouponRabbitConfig;
import com.campus.coupon.coupon.service.impl.CouponClaimStateHelper.Attempt;
import com.campus.coupon.coupon.entity.UserCoupon;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
import com.campus.coupon.coupon.service.impl.CouponClaimStateHelper;
import com.campus.coupon.template.entity.CouponTemplate;
import com.campus.coupon.template.mapper.CouponTemplateMapper;
import jakarta.annotation.Resource;
import lombok.extern.slf4j.Slf4j;
import org.slf4j.MDC;
import org.springframework.amqp.AmqpRejectAndDontRequeueException;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.util.Map;

/**
 * 异步领券消息消费者与死信补偿消费者。
 */
@Slf4j
@Component
public class CouponClaimConsumer {
    @Resource
    private UserCouponMapper userCouponMapper;

    @Resource
    private CouponTemplateMapper couponTemplateMapper;

    @Resource
    private TransactionTemplate transactionTemplate;

    @Resource
    private CouponClaimStateHelper claimStateHelper;

    @Autowired(required = false)
    private InvariantOpsAlertClient alertClient;

    @RabbitListener(queues = CouponRabbitConfig.CLAIM_QUEUE)
    public void consumeClaim(CouponClaimMessage message) {
        if (message == null || message.getCouponNo() == null
                || message.getTemplateId() == null || message.getUserId() == null) {
            throw new AmqpRejectAndDontRequeueException("领券消息缺少必填字段，直接拒绝入死信");
        }

        String prevTrace = bindTraceId(message.getTraceId());
        Attempt attempt = new Attempt(message.getCouponNo(), message.getTemplateId(), message.getUserId());
        try {
            String state = claimStateHelper.begin(attempt);
            if ("COMPENSATED".equals(state)) return;
            if ("COMPENSATION_REQUIRED".equals(state)) {
                claimStateHelper.compensate(attempt);
                return;
            }
            if (!"ACQUIRED".equals(state)) {
                if (landed(attempt)) {
                    claimStateHelper.confirm(attempt);
                    return;
                }
                throw new AmqpRejectAndDontRequeueException("Unconfirmed reservation " + state);
            }
            UserCoupon userCoupon = buildUserCoupon(message);
            transactionTemplate.executeWithoutResult(status -> {
                userCouponMapper.insert(userCoupon);
                int updated = couponTemplateMapper.update(null, new LambdaUpdateWrapper<CouponTemplate>()
                        .eq(CouponTemplate::getId, message.getTemplateId())
                        .apply("issued_quantity < total_quantity")
                        .setIncrBy(CouponTemplate::getIssuedQuantity, 1));
                if (updated != 1) {
                    throw new BusinessException(ErrorCode.TEMPLATE_STOCK_INSUFFICIENT);
                }
            });
            claimStateHelper.confirm(attempt);
        } catch (DuplicateKeyException e) {
            claimStateHelper.duplicate(attempt);
        } catch (BusinessException e) {
            claimStateHelper.uncertain(attempt, "STOCK_EXHAUSTED");
        } catch (org.springframework.dao.DataAccessException e) {
            claimStateHelper.uncertain(attempt, "DB_UNCONFIRMED");
            throw e;
        } finally {
            restoreTraceId(prevTrace);
        }
    }

    @RabbitListener(queues = CouponRabbitConfig.CLAIM_DLQ, ackMode = "MANUAL", id = "claim-review")
    public void onDeadLetter(CouponClaimMessage message, com.rabbitmq.client.Channel channel,
            @org.springframework.messaging.handler.annotation.Header(
                    org.springframework.amqp.support.AmqpHeaders.DELIVERY_TAG) long tag) throws java.io.IOException {
        try {
            consumeDeadLetter(message);
        } catch (RuntimeException failure) {
            claimStateHelper.pause();
            log.error("Pause claim-review with unconfirmed delivery", failure);
            var listener = listeners.getListenerContainer("claim-review");
            listener.stop(() -> log.warn("claim-review stopped, recover before restarting"));
            return;
        }
        channel.basicAck(tag, false);
    }

    @Resource
    private org.springframework.amqp.rabbit.listener.RabbitListenerEndpointRegistry listeners;

    private boolean landed(Attempt a) {
        UserCoupon row = userCouponMapper.selectOne(new LambdaQueryWrapper<UserCoupon>()
                .eq(UserCoupon::getCouponNo, a.no()));
        return row != null && a.template().equals(row.getTemplateId()) && a.user().equals(row.getUserId());
    }

    public void consumeDeadLetter(CouponClaimMessage message) {
        if (message == null || message.getCouponNo() == null
                || message.getTemplateId() == null || message.getUserId() == null) {
            throw new IllegalArgumentException("Malformed claim dead letter");
        }

        String prevTrace = bindTraceId(message.getTraceId());
        try {
            Attempt a = new Attempt(message.getCouponNo(), message.getTemplateId(), message.getUserId());
            boolean committed;
            try {
                committed = landed(a);
            } catch (org.springframework.dao.DataAccessException unavailable) {
                claimStateHelper.review(a, "DLQ_LOOKUP_UNAVAILABLE");
                throw unavailable;
            }
            if (committed) {
                claimStateHelper.confirm(a);
                return;
            }
            claimStateHelper.uncertain(a, "CLAIM_DLQ");
            if (alertClient != null && message.getTemplateNo() != null) {
                alertClient.reportAnomalyAsync(
                        "CLAIM_DLQ",
                        "CLAIM_DLQ",
                        message.getTemplateNo(),
                        "HIGH",
                        "领券消息待核查，保留预扣: couponNo=" + message.getCouponNo(),
                        Map.of(
                                "couponNo", message.getCouponNo(),
                                "templateId", message.getTemplateId(),
                                "userId", message.getUserId()
                        )
                );
            }
        } finally {
            restoreTraceId(prevTrace);
        }
    }

    private String bindTraceId(String traceId) {
        String prev = MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY);
        if (traceId != null && !traceId.isBlank()) {
            MDC.put(TraceIdFilter.MDC_TRACE_ID_KEY, traceId);
        }
        return prev;
    }

    private void restoreTraceId(String prev) {
        if (prev != null) {
            MDC.put(TraceIdFilter.MDC_TRACE_ID_KEY, prev);
        } else {
            MDC.remove(TraceIdFilter.MDC_TRACE_ID_KEY);
        }
    }

    private UserCoupon buildUserCoupon(CouponClaimMessage message) {
        UserCoupon userCoupon = new UserCoupon();
        userCoupon.setCouponNo(message.getCouponNo());
        userCoupon.setTemplateId(message.getTemplateId());
        userCoupon.setUserId(message.getUserId());
        userCoupon.setStatus(0);
        userCoupon.setReceivedTime(message.getCreatedAt() != null ? message.getCreatedAt() : LocalDateTime.now());
        userCoupon.setExpireTime(message.getExpireTime());
        return userCoupon;
    }
}
