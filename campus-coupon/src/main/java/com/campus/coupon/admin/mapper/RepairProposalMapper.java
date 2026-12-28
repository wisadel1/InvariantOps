package com.campus.coupon.admin.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.campus.coupon.admin.entity.RepairProposal;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.time.LocalDateTime;
import java.util.List;

/**
 * Control-plane proposal mapper.
 * COND-02 (REV-011): all time comparisons use explicit UTC parameter #{nowUtc}; NOW() is forbidden.
 */
@Mapper
public interface RepairProposalMapper extends BaseMapper<RepairProposal> {

    @Select("""
            <script>
            SELECT COUNT(*)
            FROM repair_proposal
            WHERE 1 = 1
            <if test="templateNo != null and templateNo != ''">
                AND template_no = #{templateNo}
            </if>
            <if test="status != null and status != ''">
                <choose>
                    <when test="status == 'EXPIRED'">
                        AND (status = 'EXPIRED' OR (status IN ('PENDING_REVIEW', 'APPROVED_AWAITING_EXECUTION') AND expires_at &lt;= #{nowUtc}))
                    </when>
                    <otherwise>
                        AND status = #{status}
                    </otherwise>
                </choose>
            </if>
            </script>
            """)
    Long countProposals(
            @Param("status") String status,
            @Param("templateNo") String templateNo,
            @Param("nowUtc") LocalDateTime nowUtc
    );

    @Select("""
            <script>
            SELECT *
            FROM repair_proposal
            WHERE 1 = 1
            <if test="templateNo != null and templateNo != ''">
                AND template_no = #{templateNo}
            </if>
            <if test="status != null and status != ''">
                <choose>
                    <when test="status == 'EXPIRED'">
                        AND (status = 'EXPIRED' OR (status IN ('PENDING_REVIEW', 'APPROVED_AWAITING_EXECUTION') AND expires_at &lt;= #{nowUtc}))
                    </when>
                    <otherwise>
                        AND status = #{status}
                    </otherwise>
                </choose>
            </if>
            ORDER BY created_at DESC, id DESC
            LIMIT #{limit} OFFSET #{offset}
            </script>
            """)
    List<RepairProposal> listProposals(
            @Param("status") String status,
            @Param("templateNo") String templateNo,
            @Param("nowUtc") LocalDateTime nowUtc,
            @Param("limit") int limit,
            @Param("offset") int offset
    );
}
