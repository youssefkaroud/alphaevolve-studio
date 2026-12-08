package org.alphaevolve.studio.scores.web;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

/** Single JSON error envelope writer shared by servlet filters and @RestControllerAdvice. */
public final class ApiErrorWriter {
  private ApiErrorWriter() {}

  public static Map<String, Object> body(String code, String message) {
    Map<String, Object> map = new LinkedHashMap<>();
    map.put("error", message);
    map.put("code", code);
    return map;
  }

  public static void write(ObjectMapper mapper, HttpServletResponse response,
      int status, String code, String message) throws IOException {
    if (response.isCommitted()) return;
    response.resetBuffer();
    response.setStatus(status);
    response.setCharacterEncoding(StandardCharsets.UTF_8.name());
    response.setContentType("application/json");
    applyApiSecurityHeaders(response);
    mapper.writeValue(response.getOutputStream(), body(code, message));
  }

  public static void applyApiSecurityHeaders(HttpServletResponse response) {
    response.setHeader("X-Content-Type-Options", "nosniff");
    response.setHeader("Cache-Control", "no-store");
    response.setHeader("Referrer-Policy", "no-referrer");
    response.setHeader("X-Frame-Options", "DENY");
    response.setHeader("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'");
  }
}
