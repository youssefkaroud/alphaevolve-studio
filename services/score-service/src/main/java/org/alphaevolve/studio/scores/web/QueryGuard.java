package org.alphaevolve.studio.scores.web;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.util.Map;
import java.util.Set;
import org.alphaevolve.studio.scores.domain.LedgerException;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;

/** Strict query allowlist per API route; unknown, repeated, or oversized parameters are refused. */
@Component
public class QueryGuard implements HandlerInterceptor {
  public static final int DEFAULT_LIMIT = 50;
  public static final int MAX_LIMIT = 200;
  private static final int MAX_VALUE_CHARS = 200;

  private static final Map<String, Set<String>> ALLOWED = Map.of(
      "/api/v1/runs", Set.of("limit", "serverKey", "runKind", "taskName", "status"),
      "/api/v1/scores", Set.of("limit", "taskName", "metricName", "trustTier", "subjectId"),
      "/api/v1/scores/rankings", Set.of("taskName", "metricName", "trustTier", "limit"),
      "/api/v1/scores/summary", Set.of("taskName"),
      "/api/v1/health/summary", Set.of("serverKey"),
      "/api/v1/council/sessions", Set.of("taskName", "limit"));

  @Override
  public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
    String path = request.getRequestURI();
    if (!path.startsWith("/api/v1/")) return true;
    Set<String> allowed = ALLOWED.getOrDefault(path, Set.of());
    for (Map.Entry<String, String[]> entry : request.getParameterMap().entrySet()) {
      String name = entry.getKey();
      if (!allowed.contains(name)) {
        throw LedgerException.invalid("Unsupported query parameter: " + name);
      }
      String[] values = entry.getValue();
      if (values == null || values.length != 1 || values[0] == null
          || values[0].isEmpty() || values[0].length() > MAX_VALUE_CHARS) {
        throw LedgerException.invalid("Query parameter " + name + " must appear once (1-200 characters).");
      }
    }
    return true;
  }

  public static int limit(String raw) {
    if (raw == null) return DEFAULT_LIMIT;
    if (!raw.matches("[0-9]{1,3}")) {
      throw LedgerException.invalid("limit must be an integer between 1 and " + MAX_LIMIT + ".");
    }
    int parsed = Integer.parseInt(raw);
    if (parsed < 1 || parsed > MAX_LIMIT) {
      throw LedgerException.invalid("limit must be an integer between 1 and " + MAX_LIMIT + ".");
    }
    return parsed;
  }

  public static String idempotencyHeader(String raw) {
    if (raw == null) return null;
    String trimmed = raw.trim();
    if (trimmed.isEmpty() || trimmed.length() > 128 || !raw.equals(trimmed)) {
      throw LedgerException.invalid("Idempotency-Key has an invalid length or surrounding whitespace.");
    }
    return trimmed;
  }
}
