package com.campus.coupon.order.task;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.campus.coupon.common.TraceIdFilter;
import com.campus.coupon.order.constant.OrderStatus;
import com.campus.coupon.order.entity.Order;
import com.campus.coupon.order.mapper.OrderMapper;
import com.campus.coupon.order.service.OrderService;
import jakarta.annotation.Resource;
import lombok.extern.slf4j.Slf4j;
import org.slf4j.MDC;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;

@Slf4j
@Component
public class OrderTimeoutTask {
    @Resource
    private OrderMapper orderMapper;

    @Resource
    private OrderService orderService;

    @Scheduled(fixedDelay = 60_000)
    public void scanTimeoutOrders(){
        String traceId = "ot-" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        String previousTraceId = MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY);
        MDC.put(TraceIdFilter.MDC_TRACE_ID_KEY, traceId);
        try {
            LocalDateTime cutoff = LocalDateTime.now(ZoneOffset.UTC).minusSeconds(60);
            long lastId = 0L;
            while(true) {
                List<Order> timeoutOrders = orderMapper.selectList(
                        new LambdaQueryWrapper<Order>()
                                .eq(Order::getStatus, OrderStatus.CREATED)
                                .lt(Order::getExpireTime, cutoff)
                                .gt(Order::getId, lastId)
                                .orderByAsc(Order::getId)
                                .last("LIMIT 100")
                );

                if(timeoutOrders.isEmpty()){
                    break;
                }

                log.info("扫描到{}笔超时订单", timeoutOrders.size());
                for(Order order : timeoutOrders){
                    lastId = order.getId();
                    try{
                        boolean cancelled = orderService.cancelOrder(order.getOrderNo(), "TIMEOUT");
                        log.info("超时关单：orderNo={}, cancelled={}", order.getOrderNo(), cancelled);
                    }catch (Exception e){
                        log.error("超时关单失败：orderNo={}", order.getOrderNo(), e);
                    }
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
}
