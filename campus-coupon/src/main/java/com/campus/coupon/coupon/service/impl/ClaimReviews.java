package com.campus.coupon.coupon.service.impl;

import com.campus.coupon.common.BusinessException;
import com.campus.coupon.common.ErrorCode;
import com.campus.coupon.common.TraceIdFilter;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.extern.slf4j.Slf4j;
import org.slf4j.MDC;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Instant;
import java.util.*;

@Component
@Slf4j
public class ClaimReviews {
    private final JdbcTemplate db;
    private final TransactionTemplate tx;
    private final ObjectMapper mapper;
    private static final Path PENDING = Path.of("logs", "claim-review-pending.jsonl");
    private volatile boolean paused = java.nio.file.Files.exists(PENDING);

    private final org.springframework.data.redis.core.StringRedisTemplate redis;
    private static final String PAUSE_KEY = "coupon:claim:paused";

    public void pause() {
        paused = true;
        try {
            redis.opsForValue().set(PAUSE_KEY, "1");
        } catch (RuntimeException failure) {
            log.error("Could not persist pause in Redis, block restart until reviewed", failure);
        }
    }

    public ClaimReviews(JdbcTemplate db, PlatformTransactionManager manager, ObjectMapper mapper,
                        org.springframework.data.redis.core.StringRedisTemplate redis) {
        this.redis = redis;
        this.db = db;
        this.mapper = mapper;
        tx = new TransactionTemplate(manager);
        tx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
    }

    public void checkIntake() {
        try {
            if (!paused && Boolean.TRUE.equals(redis.hasKey(PAUSE_KEY))) paused = true;
        } catch (org.springframework.dao.DataAccessException unavailable) {
            throw new BusinessException(ErrorCode.REDIS_UNAVAILABLE);
        }
        if (paused) throw new BusinessException(ErrorCode.REDIS_UNAVAILABLE);
    }

    public void record(String no, Long template, String reason) {
        String event = UUID.nameUUIDFromBytes((no + "|" + template + "|" + reason)
                .getBytes(java.nio.charset.StandardCharsets.UTF_8)).toString();
        String trace = Objects.toString(MDC.get(TraceIdFilter.MDC_TRACE_ID_KEY), "");
        Instant time = Instant.now();
        try {
            tx.executeWithoutResult(status -> {
                try {
                    db.update("INSERT INTO claim_review_event(event_id,coupon_no,reason,trace_id,occurred_at) VALUES(?,?,?,?,?)",
                            event, no, reason, trace, java.sql.Timestamp.from(time));
                } catch (org.springframework.dao.DuplicateKeyException replay) {
                    // Same committed incident, including a delivery after its manual resolution.
                    return;
                }
                db.update("""
                        INSERT INTO claim_review(coupon_no,template_id,reason,trace_id) VALUES(?,?,?,?)
                        ON DUPLICATE KEY UPDATE occurrences=occurrences+1, last_seen=UTC_TIMESTAMP(3),
                        state='OPEN',reason=?,trace_id=?
                        """, no, template, reason, trace, reason, trace);
            });
        } catch (RuntimeException e) {
            pause();
            log.error("Claim intake paused, cannot record review {}", event);
            append(Map.of("eventId",event,"couponNo",no,"templateId",template,
                    "reason",reason,"traceId",trace,"time",time.toString()));
            throw e;
        }
    }

    private synchronized void append(Map<String, Object> event) {
        Path path = PENDING;
        try {
            java.nio.file.Files.createDirectories(path.getParent());
            try (var channel = FileChannel.open(path, StandardOpenOption.CREATE,
                    StandardOpenOption.WRITE, StandardOpenOption.APPEND)) {
                var bytes = ByteBuffer.wrap((mapper.writeValueAsString(event) + "\n")
                        .getBytes(java.nio.charset.StandardCharsets.UTF_8));
                while (bytes.hasRemaining()) channel.write(bytes);
                channel.force(true);
            }
        } catch (Exception failure) {
            log.error("Pending review log unavailable, keep intake stopped", failure);
        }
    }
}
