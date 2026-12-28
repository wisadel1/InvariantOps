package com.campus.coupon.order.service.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.campus.coupon.agent.client.InvariantOpsAlertClient;
import com.campus.coupon.common.BusinessException;
import com.campus.coupon.common.ErrorCode;
import com.campus.coupon.coupon.entity.UserCoupon;
import com.campus.coupon.coupon.mapper.UserCouponMapper;
import com.campus.coupon.order.constant.OrderStatus;
import com.campus.coupon.order.dto.OrderCreateRequest;
import com.campus.coupon.order.dto.OrderResponse;
import com.campus.coupon.order.entity.Order;
import com.campus.coupon.order.mapper.OrderMapper;
import com.campus.coupon.order.service.OrderService;
import com.campus.coupon.template.entity.CouponTemplate;
import com.campus.coupon.template.mapper.CouponTemplateMapper;
import jakarta.annotation.Resource;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ThreadLocalRandom;

@Slf4j
@Service
public class OrderServiceImpl implements OrderService {
    @Resource
    private OrderMapper orderMapper;

    @Resource
    private UserCouponMapper userCouponMapper;

    @Resource
    private OrderTokenConsumer orderTokenConsumer;

    @Resource
    private TransactionTemplate transactionTemplate;

    @Autowired(required = false)
    private CouponTemplateMapper couponTemplateMapper;

    @Autowired(required = false)
    private InvariantOpsAlertClient alertClient;

    @Override
    public OrderResponse createOrder(OrderCreateRequest request){
        orderTokenConsumer.consumerOrThrow(request.getUserId(), request.getToken());

        UserCoupon coupon = userCouponMapper.selectOne(
                new LambdaQueryWrapper<UserCoupon>()
                        .eq(UserCoupon::getCouponNo, request.getCouponNo())
                        .eq(UserCoupon::getUserId, request.getUserId())
        );
        if(coupon == null){
            throw new BusinessException(ErrorCode.USER_COUPON_NOT_FOUND);
        }
        LocalDateTime now = LocalDateTime.now(ZoneOffset.UTC);
        if(coupon.getExpireTime() != null && coupon.getExpireTime().isBefore(now)){
            throw new BusinessException(ErrorCode.USER_COUPON_EXPIRED);
        }

        String orderNo = generateOrderNo();

        Order order = new Order();
        order.setOrderNo(orderNo);
        order.setUserId(request.getUserId());
        order.setTemplateId(coupon.getTemplateId());
        order.setCouponNo(request.getCouponNo());
        order.setAmount(BigDecimal.ZERO);
        order.setStatus(OrderStatus.CREATED);
        order.setCreatedAt(now);
        order.setCancelledAt(null);
        order.setExpireTime(now.plusMinutes(30));

        try{
            transactionTemplate.executeWithoutResult(status ->{
                int updated = userCouponMapper.update(null,
                        new LambdaUpdateWrapper<UserCoupon>()
                                .eq(UserCoupon::getCouponNo, request.getCouponNo())
                                .eq(UserCoupon::getUserId, request.getUserId())
                                .eq(UserCoupon::getStatus, 0)
                                .set(UserCoupon::getStatus, 1)
                                .set(UserCoupon::getOrderNo, orderNo));
                if(updated != 1){
                    throw new BusinessException(ErrorCode.USER_COUPON_UNAVAILABLE);
                }
                orderMapper.insert(order);
            });
        }catch (DuplicateKeyException e){
            log.warn("订单号重复：orderNo={}", orderNo);
            throw new BusinessException(ErrorCode.ORDER_DUPLICATE_SUBMIT);
        }

        return toResponse(order);
    }

    @Override
    public OrderResponse getByOrderNo(String OrderNo){
        Order order = orderMapper.selectOne(
                new LambdaQueryWrapper<Order>()
                        .eq(Order::getOrderNo, OrderNo)
        );
        if(order == null){
            throw new BusinessException(ErrorCode.ORDER_NOT_FOUND);
        }
        return toResponse(order);
    }

    @Override
    public boolean cancelOrder(String orderNo, String reason){
        Order order = orderMapper.selectOne(
                new LambdaQueryWrapper<Order>().eq(Order::getOrderNo, orderNo)
        );
        if(order == null){
            throw new BusinessException(ErrorCode.ORDER_NOT_FOUND);
        }

        Boolean cancelled = transactionTemplate.execute(status ->{
            int rows = orderMapper.update(null,
                    new LambdaUpdateWrapper<Order>()
                            .eq(Order::getOrderNo, orderNo)
                            .eq(Order::getStatus, OrderStatus.CREATED)
                            .set(Order::getStatus, OrderStatus.CANCELLED)
                            .set(Order::getCancelledAt, LocalDateTime.now(ZoneOffset.UTC)));
            if(rows != 1){
                log.info("订单[{}]状态不是CREATED，取消动作放弃", orderNo);
                return false;
            }

            int couponRows = userCouponMapper.update(null,
                    new LambdaUpdateWrapper<UserCoupon>()
                            .eq(UserCoupon::getOrderNo, orderNo)
                            .eq(UserCoupon::getStatus, 1)
                            .set(UserCoupon::getStatus, 0)
                            .set(UserCoupon::getOrderNo, null));

            if(couponRows != 1){
                log.error("订单[{}]取消回滚优惠券失败，触发事务回滚：reason={}", orderNo, reason);
                Map<String, Object> metadata = new HashMap<>();
                metadata.put("orderNo", orderNo);
                metadata.put("couponNo", order.getCouponNo());
                metadata.put("reason", reason);
                notifyOrderAlert(
                        "ORDER_ROLLBACK_FAILED",
                        order.getTemplateId(),
                        String.format("订单[%s]取消回滚优惠券失败: reason=%s", orderNo, reason),
                        metadata
                );
                throw new BusinessException(ErrorCode.ORDER_COUPON_ROLLBACK_FAILED);
            }

            return true;
        });

        return Boolean.TRUE.equals(cancelled);
    }

    @Override
    public String handlePayCallback(String orderNo){
        Boolean paid = transactionTemplate.execute(status -> {
            int rows = orderMapper.update(null,
                    new LambdaUpdateWrapper<Order>()
                            .eq(Order::getOrderNo, orderNo)
                            .eq(Order::getStatus, OrderStatus.CREATED)
                            .set(Order::getStatus, OrderStatus.PAID)
                            .set(Order::getPaidAt, LocalDateTime.now(ZoneOffset.UTC)));
            if(rows != 1){
                return false;
            }

            int couponRows = userCouponMapper.update(null,
                    new LambdaUpdateWrapper<UserCoupon>()
                            .eq(UserCoupon::getOrderNo, orderNo)
                            .eq(UserCoupon::getStatus, 1)
                            .set(UserCoupon::getStatus, 2));
            if(couponRows != 1){
                log.error("订单[{}]支付核销优惠券失败，触发事务回滚：couponRows={}", orderNo, couponRows);
                Order paidOrder = orderMapper.selectOne(
                        new LambdaQueryWrapper<Order>()
                                .eq(Order::getOrderNo, orderNo)
                );
                Map<String, Object> metadata = new HashMap<>();
                metadata.put("orderNo", orderNo);
                metadata.put("couponRows", couponRows);
                if(paidOrder != null){
                    metadata.put("couponNo", paidOrder.getCouponNo());
                    notifyOrderAlert(
                            "ORDER_REDEEM_FAILED",
                            paidOrder.getTemplateId(),
                            String.format("订单[%s]支付核销优惠券失败", orderNo),
                            metadata
                    );
                }
                throw new BusinessException(ErrorCode.ORDER_COUPON_REDEEM_FAILED);
            }
            return true;
        });
        if(Boolean.TRUE.equals(paid)){
            return "PAID";
        }
        Order current = orderMapper.selectOne(
                new LambdaQueryWrapper<Order>()
                        .eq(Order::getOrderNo, orderNo)
        );
        if(current == null){
            throw new BusinessException(ErrorCode.ORDER_NOT_FOUND);
        }
        if(OrderStatus.PAID.equals(current.getStatus())){
            log.info("重复支付回调，订单[{}]已支付", orderNo);
            return "PAID";
        }
        log.warn("订单[{}]当前状态为{}，无法流转为PAID，需触发退款", orderNo, current.getStatus());
        Map<String, Object> metadata = new HashMap<>();
        metadata.put("orderNo", orderNo);
        metadata.put("orderStatus", current.getStatus());
        metadata.put("couponNo", current.getCouponNo());
        notifyOrderAlert(
                "ORDER_REFUND_REQUIRED",
                current.getTemplateId(),
                String.format("订单[%s]当前状态为%s仍收到支付回调，需退款核查", orderNo, current.getStatus()),
                metadata
        );
        return "REFUND_REQUIRED";
    }

    private void notifyOrderAlert(
            String anomalyType,
            Long templateId,
            String message,
            Map<String, Object> metadata
    ) {
        if (alertClient == null || couponTemplateMapper == null || templateId == null) {
            return;
        }
        try {
            CouponTemplate template = couponTemplateMapper.selectById(templateId);
            if (template != null && template.getTemplateNo() != null) {
                alertClient.reportAnomalyAsync(
                        "ORDER_SERVICE",
                        anomalyType,
                        template.getTemplateNo(),
                        "CRITICAL",
                        message,
                        metadata
                );
            }
        } catch (Exception e) {
            log.warn("构造订单告警失败（已忽略）：anomalyType={}, templateId={}", anomalyType, templateId, e);
        }
    }

    private OrderResponse toResponse(Order order){
        OrderResponse resp = new OrderResponse();
        resp.setOrderNo(order.getOrderNo());
        resp.setCouponNo(order.getCouponNo());
        resp.setAmount(order.getAmount());
        resp.setStatus(order.getStatus());
        resp.setCreatedAt(order.getCreatedAt());
        return resp;
    }

    private String generateOrderNo(){
        return "0" + System.currentTimeMillis()
                + String.format("%06d", ThreadLocalRandom.current().nextInt(1_000_000));
    }
}
