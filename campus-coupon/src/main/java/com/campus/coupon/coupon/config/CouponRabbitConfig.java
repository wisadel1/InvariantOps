package com.campus.coupon.coupon.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.amqp.core.Binding;
import org.springframework.amqp.core.BindingBuilder;
import org.springframework.amqp.core.DirectExchange;
import org.springframework.amqp.core.Queue;
import org.springframework.amqp.core.QueueBuilder;
import org.springframework.amqp.support.converter.Jackson2JsonMessageConverter;
import org.springframework.amqp.support.converter.MessageConverter;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * 领券异步削峰 RabbitMQ 拓扑定义（业务交换机/队列 + 死信交换机/死信队列）。
 */
@Configuration
public class CouponRabbitConfig {
    public static final String CLAIM_EXCHANGE = "coupon.claim.exchange";
    public static final String CLAIM_QUEUE = "coupon.claim.queue";
    public static final String CLAIM_ROUTING_KEY = "coupon.claim";

    public static final String CLAIM_DLX_EXCHANGE = "coupon.claim.dlx";
    public static final String CLAIM_DLQ = "coupon.claim.dlq";
    public static final String CLAIM_DLQ_ROUTING_KEY = "coupon.claim.dead";

    @Bean
    public DirectExchange couponClaimExchange() {
        return new DirectExchange(CLAIM_EXCHANGE, true, false);
    }

    @Bean
    public Queue couponClaimQueue() {
        return QueueBuilder.durable(CLAIM_QUEUE)
                .withArgument("x-dead-letter-exchange", CLAIM_DLX_EXCHANGE)
                .withArgument("x-dead-letter-routing-key", CLAIM_DLQ_ROUTING_KEY)
                .build();
    }

    @Bean
    public Binding couponClaimBinding(Queue couponClaimQueue, DirectExchange couponClaimExchange) {
        return BindingBuilder.bind(couponClaimQueue)
                .to(couponClaimExchange)
                .with(CLAIM_ROUTING_KEY);
    }

    @Bean
    public DirectExchange couponClaimDlxExchange() {
        return new DirectExchange(CLAIM_DLX_EXCHANGE, true, false);
    }

    @Bean
    public Queue couponClaimDlq() {
        return QueueBuilder.durable(CLAIM_DLQ).build();
    }

    @Bean
    public Binding couponClaimDlqBinding(Queue couponClaimDlq, DirectExchange couponClaimDlxExchange) {
        return BindingBuilder.bind(couponClaimDlq)
                .to(couponClaimDlxExchange)
                .with(CLAIM_DLQ_ROUTING_KEY);
    }

    @Bean
    public MessageConverter jacksonMessageConverter(ObjectMapper objectMapper) {
        return new Jackson2JsonMessageConverter(objectMapper);
    }
}
