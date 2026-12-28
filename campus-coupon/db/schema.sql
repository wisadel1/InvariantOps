CREATE DATABASE IF NOT EXISTS `campus_coupon`
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

USE `campus_coupon`;

CREATE TABLE IF NOT EXISTS `coupon_template` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `template_no` varchar(64) NOT NULL COMMENT '券模板唯一编号',
  `name` varchar(128) NOT NULL COMMENT '券模板名称',
  `total_quantity` int NOT NULL COMMENT '总发行量',
  `issued_quantity` int NOT NULL DEFAULT 0 COMMENT '已发放数量',
  `valid_start` datetime NOT NULL COMMENT '领取/使用开始时间',
  `valid_end` datetime NOT NULL COMMENT '领取/使用结束时间',
  `status` tinyint NOT NULL DEFAULT 1 COMMENT '1-启用 0-停用',
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_template_no` (`template_no`),
  KEY `idx_status_valid` (`status`, `valid_start`, `valid_end`),
  CONSTRAINT `chk_template_quantity`
    CHECK (`total_quantity` >= 0 AND `issued_quantity` >= 0 AND `issued_quantity` <= `total_quantity`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `user_coupon` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `coupon_no` varchar(64) NOT NULL COMMENT '券号（唯一标识）',
  `template_id` bigint NOT NULL COMMENT '所属券模板ID',
  `user_id` bigint NOT NULL COMMENT '领取用户ID',
  `status` tinyint NOT NULL DEFAULT 0 COMMENT '0-未使用 1-已下单锁定（仅对应orders.status=CREATED） 2-已核销（仅对应orders.status=PAID，支付事务内原子更新） 3-已过期（预留；过期校验以 expire_time 为准）',
  `order_no` varchar(64) DEFAULT NULL COMMENT '锁定/占用时关联的订单号',
  `received_time` datetime NOT NULL COMMENT '领取时间',
  `expire_time` datetime NOT NULL COMMENT '过期时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_coupon_no` (`coupon_no`),
  UNIQUE KEY `uk_user_template` (`user_id`, `template_id`),
  KEY `idx_user_status` (`user_id`, `status`),
  KEY `idx_template_status` (`template_id`, `status`),
  KEY `idx_order_no` (`order_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `orders` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `order_no` varchar(64) NOT NULL COMMENT '业务订单号',
  `user_id` bigint NOT NULL,
  `template_id` bigint NOT NULL,
  `coupon_no` varchar(64) NOT NULL COMMENT '使用的券号',
  `amount` decimal(10,2) NOT NULL DEFAULT 0.00 COMMENT '订单金额',
  `status` varchar(20) NOT NULL COMMENT 'CREATED / PAID / CANCELLED',
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `expire_time` datetime NOT NULL COMMENT '订单超时时间，下单时计算',
  `paid_at` datetime DEFAULT NULL,
  `cancelled_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_order_no` (`order_no`),
  KEY `idx_user_created` (`user_id`, `created_at`),
  KEY `idx_status_expire` (`status`, `expire_time`),
  KEY `idx_template_status_expire` (`template_id`, `status`, `expire_time`),
  KEY `idx_coupon_no` (`coupon_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

-- Control-plane tables (M2 / TASK-203, ADR-006, COND-02).
-- All timestamps use UTC (ADR-012: serverTimezone=UTC, MySQL --default-time-zone=+00:00).
-- Zero foreign keys to core transaction tables.

CREATE TABLE IF NOT EXISTS `repair_proposal` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `proposal_id` varchar(64) NOT NULL COMMENT '提案唯一编号',
  `idempotency_key` varchar(128) NOT NULL COMMENT '创建幂等键',
  `request_digest` varchar(128) NOT NULL COMMENT '规范化请求载荷SHA-256（同键异体返409）',
  `diagnosis_id` varchar(64) NOT NULL COMMENT '关联诊断任务ID',
  `trace_id` varchar(64) NOT NULL COMMENT '原始诊断TraceId',
  `template_no` varchar(64) NOT NULL COMMENT '目标模板编号',
  `invariant_id` varchar(64) NOT NULL COMMENT '关联不变量ID',
  `action_type` varchar(64) NOT NULL COMMENT '受控动作枚举',
  `status` varchar(40) NOT NULL COMMENT '当前生命周期状态',
  `proposal_version` int NOT NULL DEFAULT 1 COMMENT '版本号（CAS乐观锁）',
  `proposal_hash` varchar(128) NOT NULL COMMENT '不可变内容SHA-256',
  `observed_redis_remaining` int DEFAULT NULL,
  `observed_db_counter_remaining` int DEFAULT NULL,
  `observed_actual_remaining` int DEFAULT NULL COMMENT '权威值: total - COUNT(user_coupon)',
  `recommended_target_value` int DEFAULT NULL,
  `root_cause_codes_json` json NOT NULL,
  `evidence_ids_json` json NOT NULL,
  `risk_level` varchar(16) NOT NULL COMMENT 'LOW/MEDIUM/HIGH/CRITICAL',
  `risk_summary` varchar(512) NOT NULL,
  `prohibited_actions_json` json NOT NULL,
  `precheck_checklist_json` json NOT NULL,
  `expires_at` datetime NOT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_proposal_id` (`proposal_id`),
  UNIQUE KEY `uk_idempotency_key` (`idempotency_key`),
  KEY `idx_diagnosis_id` (`diagnosis_id`),
  KEY `idx_template_status` (`template_no`, `status`),
  KEY `idx_status_expires` (`status`, `expires_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `repair_approval_log` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `approval_id` varchar(64) NOT NULL,
  `proposal_id` varchar(64) NOT NULL,
  `idempotency_key` varchar(128) NOT NULL,
  `request_digest` varchar(128) NOT NULL COMMENT '规范化请求载荷SHA-256（同键异体返409）',
  `decision` varchar(16) NOT NULL COMMENT 'APPROVE / REJECT',
  `expected_proposal_hash` varchar(128) NOT NULL,
  `approver` varchar(64) NOT NULL,
  `comment` varchar(512) DEFAULT NULL,
  `decided_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_approval_id` (`approval_id`),
  UNIQUE KEY `uk_approval_idem` (`idempotency_key`),
  KEY `idx_proposal_id` (`proposal_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `repair_execution_record` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `execution_id` varchar(64) NOT NULL,
  `proposal_id` varchar(64) NOT NULL,
  `diagnosis_id` varchar(64) NOT NULL,
  `idempotency_key` varchar(128) NOT NULL,
  `request_digest` varchar(128) NOT NULL COMMENT '规范化请求载荷SHA-256（同键异体返409）',
  `expected_proposal_hash` varchar(128) NOT NULL,
  `executor` varchar(64) NOT NULL,
  `execution_channel` varchar(32) NOT NULL COMMENT 'OPS_RUNBOOK / ADMIN_CONSOLE / MANUAL_CLI',
  `external_ticket_id` varchar(64) DEFAULT NULL,
  `reported_status` varchar(16) NOT NULL COMMENT 'SUCCESS / FAILED / ABORTED',
  `executed_action_summary` varchar(512) NOT NULL,
  `before_snapshot_note` varchar(512) DEFAULT NULL,
  `after_snapshot_note` varchar(512) DEFAULT NULL,
  `note` varchar(512) DEFAULT NULL,
  `executed_at` datetime NOT NULL,
  `reported_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_execution_id` (`execution_id`),
  UNIQUE KEY `uk_exec_idem` (`idempotency_key`),
  KEY `idx_exec_proposal` (`proposal_id`),
  KEY `idx_exec_diagnosis` (`diagnosis_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS `reverification_record` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `reverification_id` varchar(64) NOT NULL,
  `proposal_id` varchar(64) NOT NULL,
  `idempotency_key` varchar(128) NOT NULL,
  `request_digest` varchar(128) NOT NULL COMMENT '规范化请求载荷SHA-256（同键异体返409）',
  `verification_id` varchar(64) NOT NULL COMMENT 'Java verify接口返回ID（V1作为可审计引用）',
  `original_diagnosis_id` varchar(64) NOT NULL,
  `original_trace_id` varchar(64) NOT NULL,
  `reverify_trace_id` varchar(64) NOT NULL,
  `verdict` varchar(32) NOT NULL COMMENT 'VERIFIED_RECOVERED / VERIFIED_STILL_FAILING / VERIFIED_INCONCLUSIVE',
  `before_snapshot_json` json NOT NULL,
  `after_snapshot_json` json NOT NULL,
  `evidence_ids_json` json NOT NULL,
  `summary` varchar(512) NOT NULL,
  `verified_at` datetime NOT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_reverif_id` (`reverification_id`),
  UNIQUE KEY `uk_reverif_idem` (`idempotency_key`),
  KEY `idx_reverif_proposal` (`proposal_id`),
  KEY `idx_reverif_reverify_trace` (`reverify_trace_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS claim_review (
  coupon_no VARCHAR(64) PRIMARY KEY, template_id BIGINT NOT NULL,
  reason VARCHAR(64) NOT NULL, trace_id VARCHAR(128),
  state VARCHAR(16) NOT NULL DEFAULT 'OPEN', occurrences BIGINT NOT NULL DEFAULT 1,
  first_seen DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  last_seen DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  operator_name VARCHAR(128), evidence TEXT
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS claim_review_event (
  event_id CHAR(36) PRIMARY KEY, coupon_no VARCHAR(64) NOT NULL,
  reason VARCHAR(64) NOT NULL, trace_id VARCHAR(128), occurred_at DATETIME(3) NOT NULL,
  KEY idx_review_coupon(coupon_no)
) ENGINE=InnoDB;
