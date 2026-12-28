package com.campus.coupon.coupon.compensation;

import org.junit.jupiter.api.*;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.core.io.ClassPathResource;

import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

class StockCompensationIT {
    private static final RedisScript<String> SCRIPT = RedisScript.of(
            new ClassPathResource("lua/compensate_stock_only.lua"), String.class);
    private static LettuceConnectionFactory connection;
    private static StringRedisTemplate redis;
    private final String template = Long.toString(ThreadLocalRandom.current().nextLong(1L << 50, 1L << 51));
    private final String user = "1001";
    private final String stock = "coupon:stock:" + template;
    private final String coupon = "C002" + UUID.randomUUID().toString().replace("-", "");
    private final String record = "coupon:compensation:" + coupon;

    @BeforeAll
    static void connect() {
        int port = Integer.parseInt(Objects.requireNonNull(System.getProperty("lab.redis.port"),
                "Specify -Dlab.redis.port for a disposable localhost Redis"));
        connection = new LettuceConnectionFactory("127.0.0.1", port);
        connection.afterPropertiesSet();
        redis = new StringRedisTemplate(connection);
    }

    @AfterAll
    static void close() {
        if (connection != null) connection.destroy();
    }

    @BeforeEach
    void prepare() {
        assertEquals(true, redis.opsForValue().setIfAbsent(stock, "98"));
        redis.opsForHash().putAll(record, Map.of("couponNo", coupon, "userId", user,
                "templateId", template, "state", "COMPENSATION_REQUIRED", "compensationType", "STOCK_ONLY"));
    }

    @AfterEach
    void cleanup() {
        redis.delete(record);
        redis.delete(stock);
    }

    private String apply() {
        return redis.execute(SCRIPT, List.of(stock, record), user, template);
    }

    private String check() {
        return redis.execute(SCRIPT, List.of(stock, record), user, template, "CHECK");
    }

    @Test
    void replayAfterSuccess() {
        assertEquals("COMPENSATION_REQUIRED", check());
        assertEquals("98", redis.opsForValue().get(stock));
        assertEquals("APPLIED", apply());
        assertEquals("COMPENSATED", apply());
        assertEquals("COMPENSATED", check());
        assertEquals("99", redis.opsForValue().get(stock));
    }

    @Test
    void zeroStockAndWrongStockKey() {
        redis.opsForValue().set(stock, "0");
        assertEquals("MISMATCH", redis.execute(SCRIPT, List.of(stock + "1", record), user, template));
        assertEquals("APPLIED", apply());
        assertEquals("1", redis.opsForValue().get(stock));
    }

    @Test
    void doNotTrustArbitraryStoredResult() {
        redis.opsForHash().put(record, "state", "APPLIED");
        assertEquals("UNKNOWN", apply());
        redis.opsForHash().delete(record, "state");
        assertEquals("UNKNOWN", apply());
        assertEquals("98", redis.opsForValue().get(stock));
    }

    @Test
    void oneOfOneHundredWins() throws Exception {
        var pool = Executors.newFixedThreadPool(100);
        var start = new CyclicBarrier(100);
        try {
            List<Future<String>> calls = new ArrayList<>();
            for (int i = 0; i < 100; i++) {
                calls.add(pool.submit(() -> {
                    start.await(15, TimeUnit.SECONDS);
                    return apply();
                }));
            }
            List<String> results = new ArrayList<>();
            for (var call : calls) results.add(call.get(20, TimeUnit.SECONDS));
            assertEquals(1, Collections.frequency(results, "APPLIED"));
            assertEquals(99, Collections.frequency(results, "COMPENSATED"));
            assertEquals("99", redis.opsForValue().get(stock));
        } finally {
            pool.shutdownNow();
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"RESERVED", "UNKNOWN", "COMPLETED", "COMPENSATED", "COMPENSATING"})
    void noPermissionToIncrement(String state) {
        redis.opsForHash().put(record, "state", state);
        assertEquals(state, apply());
        assertEquals("98", redis.opsForValue().get(stock));
    }

    @ParameterizedTest
    @ValueSource(strings = {"templateId", "userId", "couponNo", "compensationType"})
    void rejectWrongOperation(String field) {
        redis.opsForHash().put(record, field, "other");
        assertEquals("MISMATCH", apply());
        assertEquals("98", redis.opsForValue().get(stock));
    }

    @Test
    void missingKeysAreNotRecreated() {
        redis.delete(stock);
        assertEquals("INVALID_STOCK", apply());
        assertFalse(redis.hasKey(stock));
        redis.opsForValue().set(stock, "98");
        redis.delete(record);
        assertEquals("MISSING_RECORD", apply());
        assertFalse(redis.hasKey(record));
        assertEquals("98", redis.opsForValue().get(stock));
    }

    @ParameterizedTest
    @ValueSource(strings = {"-1", "1.5", "NaN", "01", "2147483647"})
    void rejectInvalidOrOverflowingStock(String value) {
        redis.opsForValue().set(stock, value);
        assertEquals("INVALID_STOCK", apply());
        assertEquals(value, redis.opsForValue().get(stock));
        assertEquals("COMPENSATION_REQUIRED", check());
    }

    @Test
    void responseLostAfterCommit() throws InterruptedException {
        AtomicInteger writes = new AtomicInteger();
        String outcome = CompensationRetry.run(() -> {
            writes.incrementAndGet();
            apply();
            throw new QueryTimeoutException("reply lost");
        }, this::check);
        assertEquals("COMPENSATED", outcome);
        assertEquals(1, writes.get());
        assertEquals("99", redis.opsForValue().get(stock));
    }

    @Test
    void timeoutBeforeExecution() throws InterruptedException {
        AtomicInteger writes = new AtomicInteger();
        assertEquals("APPLIED", CompensationRetry.run(() -> {
            if (writes.incrementAndGet() == 1) throw new QueryTimeoutException("not delivered");
            return apply();
        }, this::check));
        assertEquals(2, writes.get());
        assertEquals("99", redis.opsForValue().get(stock));
    }

    @Test
    void anotherWorkerCompensatesBetweenReadAndRetry() throws InterruptedException {
        AtomicInteger writes = new AtomicInteger();
        String outcome = CompensationRetry.run(() -> {
            if (writes.incrementAndGet() == 1) throw new QueryTimeoutException("timeout");
            return apply();
        }, () -> {
            String observed = check();
            assertEquals("APPLIED", apply());
            return observed;
        });
        assertEquals("COMPENSATED", outcome);
        assertEquals(2, writes.get());
        assertEquals("99", redis.opsForValue().get(stock));
    }

    @Test
    void stopAfterThreeAttempts() throws InterruptedException {
        AtomicInteger writes = new AtomicInteger();
        assertEquals("UNCONFIRMED", CompensationRetry.run(() -> {
            writes.incrementAndGet();
            throw new QueryTimeoutException("timeout");
        }, this::check));
        assertEquals(3, writes.get());
        assertEquals("98", redis.opsForValue().get(stock));
    }

    @Test
    void readTimeoutDoesNotAuthorizeAnotherWrite() throws InterruptedException {
        AtomicInteger writes = new AtomicInteger();
        assertEquals("UNCONFIRMED", CompensationRetry.run(() -> {
            writes.incrementAndGet();
            throw new QueryTimeoutException("write timeout");
        }, () -> { throw new QueryTimeoutException("read timeout"); }));
        assertEquals(1, writes.get());
    }

    private final String epoch = "coupon:stock:epoch:" + template;
    private final String status = "coupon:claim:status:" + coupon;
    private final String claimed = "coupon:claimed:users:" + template;
    private final RedisScript<String> transition = RedisScript.of(
            new ClassPathResource("lua/claim_transition.lua"), String.class);

    private String step(String op, String owner) {
        return redis.execute(transition, List.of(stock, epoch, record, status),
                op, coupon, template, user, owner);
    }

    private Long reserve() {
        return redis.execute(RedisScript.of(new ClassPathResource("lua/coupon_deduct.lua"), Long.class),
                List.of(stock, claimed, epoch, record, status), user, "3600");
    }

    private void newClaim() {
        redis.delete(record);
        redis.opsForValue().set(stock, "99");
        redis.opsForValue().set(epoch, "first");
        assertEquals(1L, reserve());
        assertEquals("PROCESSING", redis.opsForValue().get(status));
        assertTrue(redis.getExpire(record) > 0);
        assertEquals(-2L, reserve());
        assertEquals("98", redis.opsForValue().get(stock));
    }

    @Test
    void productionOwnerAndConcurrentReplay() throws Exception {
        newClaim();
        assertEquals("DENIED", step("AUTHORIZE","alice"));
        assertEquals("ACQUIRED", step("BEGIN","alice"));
        assertEquals("PROCESSING_DB", step("BEGIN","bob"));
        assertEquals("DENIED", step("AUTHORIZE","bob"));
        assertEquals("AUTHORIZED", step("AUTHORIZE","alice"));
        assertEquals("DENIED", step("AUTHORIZE","alice"));
        var pool = Executors.newFixedThreadPool(100);
        var start = new CyclicBarrier(100);
        try {
            List<Future<String>> calls = new ArrayList<>();
            for (int i = 0; i < 100; i++) calls.add(pool.submit(() -> {
                start.await(15, TimeUnit.SECONDS);
                return step("APPLY","alice");
            }));
            List<String> results = new ArrayList<>();
            for (var call : calls) results.add(call.get(20,TimeUnit.SECONDS));
            assertEquals(1, Collections.frequency(results,"APPLIED"));
            assertEquals(99, Collections.frequency(results,"COMPENSATED"));
        } finally {
            pool.shutdownNow();
        }
        assertEquals("99",redis.opsForValue().get(stock));
        assertEquals("FAILED",redis.opsForValue().get(status));
        assertTrue(redis.opsForSet().isMember(claimed,user));
    }

    @Test
    void productionStaleEpochAndExpiredTicketCannotIncrement() {
        newClaim();
        assertEquals("ACQUIRED", step("BEGIN","alice"));
        assertEquals("AUTHORIZED", step("AUTHORIZE","alice"));
        redis.opsForValue().set(epoch,"replacement");
        assertEquals("STALE",step("APPLY","alice"));
        redis.delete(record);
        assertEquals("MISSING",step("BEGIN","bob"));
        assertEquals("MISSING",step("APPLY","bob"));
        assertEquals("98",redis.opsForValue().get(stock));
    }

    @Test
    void productionLateFailureDoesNotOverwriteSuccess() {
        newClaim();
        assertEquals("ACQUIRED", step("BEGIN","alice"));
        assertEquals("PROCESSING_DB",step("FAIL","producer"));
        assertEquals("COMPLETED",step("CONFIRM","alice"));
        assertEquals("COMPLETED",step("FAIL","producer"));
        assertEquals("SUCCESS",redis.opsForValue().get(status));
    }

    @ParameterizedTest
    @ValueSource(strings = {"ACQUIRED", "AUTHORIZED", "APPLIED"})
    void corruptStateCannotImpersonateCommandResult(String state) {
        newClaim();
        redis.opsForHash().put(record, "state", state);
        assertEquals("INVALID_STATE", step("BEGIN", "alice"));
        assertEquals("INVALID_STATE", step("AUTHORIZE", "alice"));
        assertEquals("INVALID_STATE", step("APPLY", "alice"));
        assertEquals("98", redis.opsForValue().get(stock));
    }
}
