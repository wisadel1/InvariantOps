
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
