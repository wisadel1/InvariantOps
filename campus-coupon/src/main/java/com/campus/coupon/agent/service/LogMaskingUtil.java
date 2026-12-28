package com.campus.coupon.agent.service;

import java.util.regex.Pattern;

/**
 * Redacts credentials, API keys, tokens, and URI userinfo before writing or returning logs (REQ-201).
 */
public final class LogMaskingUtil {
    private static final Pattern URI_CREDENTIALS = Pattern.compile("://[^@/\\s]+@");
    private static final Pattern BEARER_TOKEN = Pattern.compile("(?i)(Bearer\\s+)[A-Za-z0-9._~+/=-]+");
    private static final Pattern JSON_SENSITIVE = Pattern.compile(
            "(?i)(\"(?:X-Agent-Api-Key|X-Admin-Api-Key|X-Api-Key|api[-_]?key|authorization|password|secret|token)\"\\s*:\\s*\")([^\"]*)(\")"
    );
    private static final Pattern KV_SENSITIVE = Pattern.compile(
            "(?i)((?:X-Agent-Api-Key|X-Admin-Api-Key|X-Api-Key|api[-_]?key|authorization|password|secret|token)\\s*[:=]\\s*)(?!Bearer\\s+\\*{3}(?:\\s|$))([^\\s,;\"'&\\]})]+)"
    );

    private LogMaskingUtil() {
    }

    public static String mask(String input) {
        if (input == null || input.isEmpty()) {
            return input;
        }
        String result = URI_CREDENTIALS.matcher(input).replaceAll("://***@");
        result = JSON_SENSITIVE.matcher(result).replaceAll("$1***$3");
        result = BEARER_TOKEN.matcher(result).replaceAll("$1***");
        result = KV_SENSITIVE.matcher(result).replaceAll("$1***");
        return result;
    }
}
