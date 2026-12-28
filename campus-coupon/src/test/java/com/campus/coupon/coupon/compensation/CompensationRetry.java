package com.campus.coupon.coupon.compensation;

import org.springframework.dao.QueryTimeoutException;

import java.util.function.Supplier;

/** 演示同一券号超时后的有限重试。仅 APPLIED / COMPENSATED 表示已补偿。 */
final class CompensationRetry {
    private static final int MAX_ATTEMPTS = 3;

    private CompensationRetry() {}

    static String run(Supplier<String> apply, Supplier<String> check) throws InterruptedException {
        for (int attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
            try {
                return apply.get();
            } catch (QueryTimeoutException timeout) {
                Thread.sleep(50L << attempt);
                try {
                    String state = check.get();
                    if (!"COMPENSATION_REQUIRED".equals(state)) {
                        return state;
                    }
                } catch (QueryTimeoutException readTimeout) {
                    return "UNCONFIRMED";
                }
            }
        }
        return "UNCONFIRMED";
    }
}
