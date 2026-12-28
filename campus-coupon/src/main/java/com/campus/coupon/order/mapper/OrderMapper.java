package com.campus.coupon.order.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.campus.coupon.order.entity.Order;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

public interface OrderMapper extends BaseMapper<Order> {

    @Select("""
            SELECT COUNT(*)
            FROM orders o
            LEFT JOIN user_coupon uc ON o.coupon_no = uc.coupon_no
            WHERE o.template_id = #{templateId}
              AND o.status = 'CREATED'
              AND (uc.id IS NULL OR uc.status <> 1 OR uc.order_no IS NULL OR uc.order_no <> o.order_no)
            """)
    Long countUnlockedActiveOrderCoupons(@Param("templateId") Long templateId);

    @Select("""
            SELECT o.order_no AS orderNo,
                   o.coupon_no AS couponNo,
                   o.status AS orderStatus,
                   uc.status AS couponStatus,
                   uc.order_no AS couponOrderNo
            FROM orders o
            LEFT JOIN user_coupon uc ON o.coupon_no = uc.coupon_no
            WHERE o.template_id = #{templateId}
              AND o.status = 'CREATED'
              AND (uc.id IS NULL OR uc.status <> 1 OR uc.order_no IS NULL OR uc.order_no <> o.order_no)
            ORDER BY o.id ASC
            LIMIT #{limit}
            """)
    List<Map<String, Object>> listUnlockedActiveOrderCoupons(
            @Param("templateId") Long templateId,
            @Param("limit") int limit
    );

    @Select("""
            SELECT COUNT(*)
            FROM orders o
            LEFT JOIN user_coupon uc ON o.coupon_no = uc.coupon_no
            WHERE o.template_id = #{templateId}
              AND o.status = 'PAID'
              AND (uc.id IS NULL OR uc.status <> 2 OR uc.order_no IS NULL OR uc.order_no <> o.order_no)
            """)
    Long countPaidNotRedeemedCoupons(@Param("templateId") Long templateId);

    @Select("""
            SELECT o.order_no AS orderNo,
                   o.coupon_no AS couponNo,
                   uc.status AS couponStatus,
                   o.paid_at AS paidAt
            FROM orders o
            LEFT JOIN user_coupon uc ON o.coupon_no = uc.coupon_no
            WHERE o.template_id = #{templateId}
              AND o.status = 'PAID'
              AND (uc.id IS NULL OR uc.status <> 2 OR uc.order_no IS NULL OR uc.order_no <> o.order_no)
            ORDER BY o.id ASC
            LIMIT #{limit}
            """)
    List<Map<String, Object>> listPaidNotRedeemedCoupons(
            @Param("templateId") Long templateId,
            @Param("limit") int limit
    );

    @Select("""
            SELECT COUNT(*) FROM (
                SELECT o.coupon_no
                FROM orders o
                WHERE o.template_id = #{templateId}
                  AND o.status IN ('CREATED', 'PAID')
                GROUP BY o.coupon_no
                HAVING COUNT(*) > 1
            ) dup
            """)
    Long countDuplicateBoundCoupons(@Param("templateId") Long templateId);

    @Select("""
            SELECT o.coupon_no AS couponNo,
                   COUNT(*) AS orderCount,
                   SUBSTRING_INDEX(GROUP_CONCAT(o.order_no ORDER BY o.id ASC SEPARATOR ','), ',', 5) AS sampleOrderNos
            FROM orders o
            WHERE o.template_id = #{templateId}
              AND o.status IN ('CREATED', 'PAID')
            GROUP BY o.coupon_no
            HAVING COUNT(*) > 1
            ORDER BY o.coupon_no ASC
            LIMIT #{limit}
            """)
    List<Map<String, Object>> listDuplicateBoundCoupons(
            @Param("templateId") Long templateId,
            @Param("limit") int limit
    );

    @Select("""
            SELECT COUNT(*)
            FROM orders o
            INNER JOIN user_coupon uc ON o.coupon_no = uc.coupon_no
            WHERE o.template_id = #{templateId}
              AND o.user_id <> uc.user_id
            """)
    Long countUserMismatchItems(@Param("templateId") Long templateId);

    @Select("""
            SELECT o.order_no AS orderNo,
                   o.coupon_no AS couponNo,
                   o.user_id AS orderUserId,
                   uc.user_id AS couponUserId
            FROM orders o
            INNER JOIN user_coupon uc ON o.coupon_no = uc.coupon_no
            WHERE o.template_id = #{templateId}
              AND o.user_id <> uc.user_id
            ORDER BY o.id ASC
            LIMIT #{limit}
            """)
    List<Map<String, Object>> listUserMismatchItems(
            @Param("templateId") Long templateId,
            @Param("limit") int limit
    );

    @Select("""
            SELECT COUNT(*)
            FROM orders o
            WHERE o.template_id = #{templateId}
              AND o.status = 'CREATED'
              AND o.expire_time < #{nowUtc}
            """)
    Long countExpiredCreatedOrders(
            @Param("templateId") Long templateId,
            @Param("nowUtc") LocalDateTime nowUtc
    );

    @Select("""
            SELECT o.order_no AS orderNo,
                   o.coupon_no AS couponNo,
                   o.expire_time AS expireTime
            FROM orders o
            WHERE o.template_id = #{templateId}
              AND o.status = 'CREATED'
              AND o.expire_time < #{nowUtc}
            ORDER BY o.id ASC
            LIMIT #{limit}
            """)
    List<Map<String, Object>> listExpiredCreatedOrders(
            @Param("templateId") Long templateId,
            @Param("nowUtc") LocalDateTime nowUtc,
            @Param("limit") int limit
    );
}

