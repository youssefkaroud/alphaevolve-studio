package org.alphaevolve.studio.scores.web;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ReadListener;
import jakarta.servlet.ServletException;
import jakarta.servlet.ServletInputStream;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import jakarta.servlet.http.HttpServletResponse;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.Enumeration;
import java.util.Locale;
import java.util.Set;
import org.alphaevolve.studio.scores.config.ScoreBoundaryProperties;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Mirrors the local workbench boundary: credential headers are rejected before
 * routing, request bytes are capped even when chunked, and API responses carry
 * nosniff/no-store/strict-CSP headers. Database credentials stay server-side only.
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
public class RequestBoundaryFilter extends OncePerRequestFilter {
  private static final Set<String> CREDENTIAL_HEADERS = Set.of(
      "authorization", "proxy-authorization", "x-api-key", "x-goog-api-key");
  private static final String UI_CSP =
      "default-src 'self'; img-src 'self' data:; font-src 'self' data:; style-src 'self' 'unsafe-inline'; "
          + "script-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'";

  private final ScoreBoundaryProperties properties;
  private final ObjectMapper mapper;

  public RequestBoundaryFilter(ScoreBoundaryProperties properties, ObjectMapper mapper) {
    this.properties = properties;
    this.mapper = mapper;
  }

  @Override
  protected void doFilterInternal(
      HttpServletRequest request, HttpServletResponse response, FilterChain chain)
      throws ServletException, IOException {
    String path = request.getRequestURI();
    boolean api = path.startsWith("/api/") || path.startsWith("/error");
    if (api) {
      ApiErrorWriter.applyApiSecurityHeaders(response);
      Enumeration<String> names = request.getHeaderNames();
      if (names != null) {
        for (String name : Collections.list(names)) {
          if (CREDENTIAL_HEADERS.contains(name.toLowerCase(Locale.ROOT))) {
            ApiErrorWriter.write(mapper, response, 400, "credential_rejected",
                "Credential headers are not accepted by this API; the sidecar holds its own database configuration.");
            return;
          }
        }
      }
    } else {
      response.setHeader("X-Content-Type-Options", "nosniff");
      response.setHeader("Referrer-Policy", "no-referrer");
      response.setHeader("X-Frame-Options", "DENY");
      if (path.startsWith("/swagger-ui") || path.equals("/swagger-ui.html") || path.startsWith("/v3/api-docs")) {
        response.setHeader("Content-Security-Policy", UI_CSP);
        if (path.startsWith("/v3/api-docs")) {
          response.setHeader("Cache-Control", "no-store");
        }
      }
    }

    long contentLength = request.getContentLengthLong();
    if (contentLength > properties.getMaxBodyBytes()) {
      ApiErrorWriter.write(mapper, response, 413, "payload_too_large",
          "Request body exceeds max-body-bytes (" + properties.getMaxBodyBytes() + ").");
      return;
    }
    try {
      chain.doFilter(new BoundedBodyRequest(request, properties.getMaxBodyBytes()), response);
    } catch (BodyLimitExceededException exceeded) {
      ApiErrorWriter.write(mapper, response, 413, "payload_too_large",
          "Request body exceeds max-body-bytes (" + properties.getMaxBodyBytes() + ").");
    } catch (ServletException | IOException exception) {
      if (hasBodyLimitCause(exception)) {
        ApiErrorWriter.write(mapper, response, 413, "payload_too_large",
            "Request body exceeds max-body-bytes (" + properties.getMaxBodyBytes() + ").");
        return;
      }
      throw exception;
    }
  }

  public static boolean hasBodyLimitCause(Throwable throwable) {
    Throwable current = throwable;
    while (current != null) {
      if (current instanceof BodyLimitExceededException) return true;
      current = current.getCause();
    }
    return false;
  }

  private static final class BoundedBodyRequest extends HttpServletRequestWrapper {
    private final int maxBytes;
    private ServletInputStream stream;
    private BufferedReader reader;

    private BoundedBodyRequest(HttpServletRequest request, int maxBytes) {
      super(request);
      this.maxBytes = maxBytes;
    }

    @Override
    public ServletInputStream getInputStream() throws IOException {
      if (stream == null) {
        ServletInputStream delegate = super.getInputStream();
        stream = new ServletInputStream() {
          private long seen;

          private int count(int read) throws IOException {
            if (read > 0) {
              seen += read;
              if (seen > maxBytes) throw new BodyLimitExceededException();
            }
            return read;
          }

          @Override public int read() throws IOException {
            int value = delegate.read();
            if (value < 0) return -1;
            count(1);
            return value;
          }

          @Override public int read(byte[] buffer, int offset, int length) throws IOException {
            int read = delegate.read(buffer, offset, length);
            if (read <= 0) return read;
            count(read);
            return read;
          }

          @Override public boolean isFinished() { return delegate.isFinished(); }
          @Override public boolean isReady() { return delegate.isReady(); }
          @Override public void setReadListener(ReadListener listener) { delegate.setReadListener(listener); }
        };
      }
      return stream;
    }

    @Override
    public BufferedReader getReader() throws IOException {
      if (reader == null) {
        reader = new BufferedReader(new InputStreamReader(getInputStream(), StandardCharsets.UTF_8));
      }
      return reader;
    }
  }
}
