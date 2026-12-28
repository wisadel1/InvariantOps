package com.campus.coupon.coupon.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.campus.coupon.coupon.entity.UserCoupon;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.util.List;
import java.util.Map;

@Mapper
public interface UserCouponMapper extends BaseMapper<UserCoupon> {

    @Select("""
            SELECT status AS status, COUNT(*) AS cnt
            FROM user_coupon
            WHERE template_id = #{templateId}
            GROUP BY status
            """)
    List<Map<String, Object>> countByStatus(@Param("templateId") Long templateId);

    @Select("""
            SELECT COUNT(*) FROM (
                SELECT user_id
                FROM user_coupon
                WHERE template_id = #{templateId}
                GROUP BY user_id, template_id
                HAVING COUNT(*) > 1
            ) dup
            """)
    Long countDuplicateUserTemplateGroups(@Param("templateId") Long templateId);

    @Select("""
            SELECT COUNT(*) FROM (
                SELECT uc.id
                FROM user_coupon uc
                WHERE uc.template_id = #{templateId}
                  AND (uc.status IS NULL OR uc.status NOT IN (0, 1, 2, 3))
                UNION ALL
                SELECT uc.id
                FROM user_coupon uc
                INNER JOIN (
                    SELECT user_id, template_id
                    FROM user_coupon
                    WHERE template_id = #{templateId}
                    GROUP BY user_id, template_id
                    HAVING COUNT(*) > 1
                ) dup ON uc.user_id = dup.user_id AND uc.template_id = dup.template_id
                WHERE uc.template_id = #{templateId}
            ) anomalies
            """)
    Long countIssuanceAnomalies(@Param("templateId") Long templateId);

    @Select("""
            SELECT coupon_no, user_id, status, order_no, received_time, anomaly_reason
            FROM (
                SELECT uc.id AS id,
                       uc.coupon_no AS coupon_no,
                       uc.user_id AS user_id,
                       uc.status AS status,
                       uc.order_no AS order_no,
                       uc.received_time AS received_time,
                       'UNEXPECTED_COUPON_STATUS' AS anomaly_reason
                FROM user_coupon uc
                WHERE uc.template_id = #{templateId}
                  AND (uc.status IS NULL OR uc.status NOT IN (0, 1, 2, 3))
                UNION ALL
                SELECT uc.id AS id,
                       uc.coupon_no AS coupon_no,
                       uc.user_id AS user_id,
                       uc.status AS status,
                       uc.order_no AS order_no,
                       uc.received_time AS received_time,
                       'DUPLICATE_USER_TEMPLATE' AS anomaly_reason
                FROM user_coupon uc
                INNER JOIN (
                    SELECT user_id, template_id
                    FROM user_coupon
                    WHERE template_id = #{templateId}
                    GROUP BY user_id, template_id
                    HAVING COUNT(*) > 1
                ) dup ON uc.user_id = dup.user_id AND uc.template_id = dup.template_id
                WHERE uc.template_id = #{templateId}
            ) anomalies
            ORDER BY id ASC
            LIMIT #{limit} OFFSET #{offset}
            """)
    List<Map<String, Object>> listIssuanceAnomalies(
            @Param("templateId") Long templateId,
            @Param("limit") int limit,
            @Param("offset") int offset
    );

    @Select("""
            SELECT COUNT(*)
            FROM user_coupon uc
            LEFT JOIN orders o ON uc.order_no = o.order_no
            WHERE uc.template_id = #{templateId}
              AND uc.status = 1
              AND (o.id IS NULL OR o.status = 'CANCELLED')
            """)
    Long countZombieLockedCoupons(@Param("templateId") Long templateId);

    @Select("""
            SELECT uc.coupon_no AS couponNo,
                   uc.order_no AS orderNo,
                   o.status AS orderStatus
            FROM user_coupon uc
            LEFT JOIN orders o ON uc.order_no = o.order_no
            WHERE uc.template_id = #{templateId}
              AND uc.status = 1
              AND (o.id IS NULL OR o.status = 'CANCELLED')
            ORDER BY uc.id ASC
            LIMIT #{limit}
            """)
    List<Map<String, Object>> listZombieLockedCoupons(
            @Param("templateId") Long templateId,
            @Param("limit") int limit
    );

    @Select("""
            SELECT COUNT(*)
            FROM user_coupon uc
            LEFT JOIN orders o ON uc.order_no = o.order_no
            WHERE uc.template_id = #{templateId}
              AND uc.status = 2
              AND (o.id IS NULL OR o.status <> 'PAID')
            """)
    Long countRedeemedWithoutPaidOrder(@Param("templateId") Long templateId);

    @Select("""
            SELECT uc.coupon_no AS couponNo,
                   uc.order_no AS orderNo,
                   o.status AS orderStatus
            FROM user_coupon uc
            LEFT JOIN orders o ON uc.order_no = o.order_no
            WHERE uc.template_id = #{templateId}
              AND uc.status = 2
              AND (o.id IS NULL OR o.status <> 'PAID')
            ORDER BY uc.id ASC
            LIMIT #{limit}
            """)
    List<Map<String, Object>> listRedeemedWithoutPaidOrder(
            @Param("templateId") Long templateId,
            @Param("limit") int limit
    );
}


