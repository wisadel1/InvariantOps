package com.campus.coupon.common;

import lombok.AllArgsConstructor;
import lombok.Getter;

@Getter
@AllArgsConstructor
public enum ErrorCode {
    //通用异常
    INVALID_PARAMETER(1001, "请求参数错误"),
    UNAUTHORIZED(1004, "未授权访问"),

    //券模板异常
    TEMPLATE_NOT_FOUND(2001, "优惠券模板不存在"),
    TEMPLATE_STOCK_INSUFFICIENT(2002, "优惠券库存不足"),
    TEMPLATE_REPEATED_CLAIM(2003, "优惠券已领取"),
    TEMPLATE_DISABLED(2004, "优惠券模板已停用"),
    TEMPLATE_NOT_ACTIVE(2005, "当前不在优惠券领取有效期内"),

    //用户券异常
    USER_COUPON_NOT_FOUND(3001, "用户未持有该券"),
    USER_COUPON_UNAVAILABLE(3002, "用户券不可用"),
    USER_COUPON_EXPIRED(3003, "优惠券已过期"),
    //订单异常
    ORDER_DUPLICATE_SUBMIT(4001, "请勿重复提交订单"),
    ORDER_NOT_FOUND(4002, "订单不存在"),
    ORDER_COUPON_ROLLBACK_FAILED(4003, "订单取消回滚优惠券失败"),
    ORDER_COUPON_REDEEM_FAILED(4004, "订单支付核销优惠券失败"),

    //系统及外部依赖异常
    REDIS_UNAVAILABLE(9001, "Redis服务暂时不可用"),
    STOCK_CACHE_MISSING(9002, "Redis库存不存在"),
    STOCK_CACHE_INVALID(9003, "Redis库存数据格式异常"),
    STOCK_DATA_INCONSISTENT(9004, "库存数据不一致"),
    MQ_SEND_FAILED(9005, "领券消息投递失败");

    private final Integer code;
    private final String message;
}
