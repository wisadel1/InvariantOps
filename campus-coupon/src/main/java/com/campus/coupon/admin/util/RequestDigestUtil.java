package com.campus.coupon.admin.util;

import java.util.Map;
import java.util.TreeMap;

/**
 * Computes normalized request_digest (SHA-256, prefixed with "sha256:") excluding idempotencyKey.
 */
public final class RequestDigestUtil {
    private RequestDigestUtil() {
    }

    public static String computeDigest(Map<String, Object> payloadWithoutIdempotencyKey) {
        Map<String, Object> sorted = new TreeMap<>();
        if (payloadWithoutIdempotencyKey != null) {
            payloadWithoutIdempotencyKey.forEach((key, value) -> {
                if (!"idempotencyKey".equals(key)) {
                    sorted.put(key, value);
                }
            });
        }
        return CanonicalJsonUtil.sha256Prefixed(sorted);
    }
}
