package com.campus.coupon.coupon.mq;

import com.campus.coupon.common.BusinessException;
import com.campus.coupon.common.ErrorCode;
import com.campus.coupon.coupon.config.CouponRabbitConfig;
import com.campus.coupon.coupon.service.impl.CouponClaimStateHelper.Attempt;
import com.campus.coupon.coupon.service.impl.CouponClaimStateHelper;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.Resource;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.ReturnedMessage;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.stereotype.Component;

/**
 * 异步领券消息生产者，负责投递以及 Confirm / Return 失败时的异常登记。
 */
@Slf4j
@Component
public class CouponClaimProducer {
    @Resource
    private RabbitTemplate rabbitTemplate;

    @Resource
    private ObjectMapper objectMapper;

    @Resource
    private CouponClaimStateHelper claimStateHelper;

    @PostConstruct
    public void registerCallbacks() {
        rabbitTemplate.setConfirmCallback(this::handleConfirm);
        rabbitTemplate.setReturnsCallback(this::handleReturn);
    }

    public void sendClaimMessage(CouponClaimMessage message) {
        CouponClaimCorrelationData correlationData = new CouponClaimCorrelationData(
                message.getCouponNo(),
                message.getTemplateId(),
                message.getUserId()
        );
        try {
            rabbitTemplate.convertAndSend(
                    CouponRabbitConfig.CLAIM_EXCHANGE,
                    CouponRabbitConfig.CLAIM_ROUTING_KEY,
                    message,
                    correlationData
            );
        } catch (Exception e) {
            log.error("发送异步领券消息失败：couponNo={}, templateId={}, userId={}",
                    message.getCouponNo(), message.getTemplateId(), message.getUserId(), e);
            claimStateHelper.uncertain(new Attempt(message.getCouponNo(),
                    message.getTemplateId(), message.getUserId()), "SEND_EXCEPTION");
            throw new BusinessException(ErrorCode.MQ_SEND_FAILED);
        }
    }

    public void handleConfirm(CorrelationData correlationData, boolean ack, String cause) {
        if (ack) {
            return;
        }
        if (correlationData instanceof CouponClaimCorrelationData claimData) {
            log.error("MQ Broker Confirm 拒收领券消息：couponNo={}, templateId={}, userId={}, cause={}",
                    claimData.getCouponNo(), claimData.getTemplateId(), claimData.getUserId(), cause);
            claimStateHelper.uncertain(new Attempt(claimData.getCouponNo(),
                    claimData.getTemplateId(), claimData.getUserId()), "NACK");
        } else {
            log.error("MQ Broker Confirm 失败：correlationId={}, cause={}",
                    correlationData != null ? correlationData.getId() : null, cause);
        }
    }

    public void handleReturn(ReturnedMessage returned) {
        try {
            CouponClaimMessage message = objectMapper.readValue(
                    returned.getMessage().getBody(),
                    CouponClaimMessage.class
            );
            log.error("MQ 消息路由失败触发 Return 回调：replyCode={}, replyText={}, exchange={}, routingKey={}, couponNo={}",
                    returned.getReplyCode(), returned.getReplyText(),
                    returned.getExchange(), returned.getRoutingKey(), message.getCouponNo());
            claimStateHelper.uncertain(new Attempt(message.getCouponNo(),
                    message.getTemplateId(), message.getUserId()), "RETURN");
        } catch (Exception e) {
            log.error("解析被退回的 MQ 领券消息失败：exchange={}, routingKey={}, replyText={}",
                    returned.getExchange(), returned.getRoutingKey(), returned.getReplyText(), e);
        }
    }
}
