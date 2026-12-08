package org.alphaevolve.studio.scores;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import java.util.Arrays;
import org.alphaevolve.studio.scores.config.ScoreBoundaryProperties;
import org.alphaevolve.studio.scores.web.RequestBoundaryFilter;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

class RequestBoundaryFilterTest {
  @Test
  void chunkedUnknownLengthBodyIsStoppedWhileStreaming() throws Exception {
    ScoreBoundaryProperties properties = new ScoreBoundaryProperties();
    properties.setMaxBodyBytes(1024);
    RequestBoundaryFilter filter = new RequestBoundaryFilter(properties, new ObjectMapper());

    byte[] body = new byte[4096];
    Arrays.fill(body, (byte) 'x');
    MockHttpServletRequest backing = new MockHttpServletRequest("POST", "/api/v1/runs");
    backing.setContent(body);
    // Unknown Content-Length forces the counting ServletInputStream path rather than the precheck.
    HttpServletRequest request = new HttpServletRequestWrapper(backing) {
      @Override public int getContentLength() { return -1; }
      @Override public long getContentLengthLong() { return -1; }
    };
    MockHttpServletResponse response = new MockHttpServletResponse();
    boolean[] drained = {false};

    filter.doFilter(request, response, (req, res) -> {
      drained[0] = true;
      req.getInputStream().readAllBytes();
    });

    assertTrue(drained[0], "Downstream chain should have attempted to read the stream");
    assertEquals(413, response.getStatus());
    assertTrue(response.getContentAsString().contains("\"code\":\"payload_too_large\""));
    assertEquals("nosniff", response.getHeader("X-Content-Type-Options"));
  }

  @Test
  void knownOversizeContentLengthShortCircuitsBeforeController() throws Exception {
    ScoreBoundaryProperties properties = new ScoreBoundaryProperties();
    properties.setMaxBodyBytes(1024);
    RequestBoundaryFilter filter = new RequestBoundaryFilter(properties, new ObjectMapper());
    MockHttpServletRequest request = new MockHttpServletRequest("POST", "/api/v1/scores");
    request.setContent(new byte[4096]);
    MockHttpServletResponse response = new MockHttpServletResponse();
    MockFilterChain chain = new MockFilterChain();

    filter.doFilter(request, response, chain);

    assertNull(chain.getRequest(), "Controller/filter chain must not run for oversized bodies");
    assertEquals(413, response.getStatus());
  }

  @Test
  void credentialHeadersAreRejectedBeforeRoutingEvenOnUnknownApiPaths() throws Exception {
    RequestBoundaryFilter filter =
        new RequestBoundaryFilter(new ScoreBoundaryProperties(), new ObjectMapper());
    for (String header : new String[] {"Authorization", "X-Api-Key", "X-Goog-Api-Key", "Proxy-Authorization"}) {
      MockHttpServletRequest request = new MockHttpServletRequest("GET", "/api/v1/anything");
      request.addHeader(header, "should-never-be-echoed-secret");
      MockHttpServletResponse response = new MockHttpServletResponse();
      MockFilterChain chain = new MockFilterChain();
      filter.doFilter(request, response, chain);
      assertEquals(400, response.getStatus());
      assertNull(chain.getRequest());
      String body = response.getContentAsString();
      assertTrue(body.contains("\"code\":\"credential_rejected\""));
      assertFalse(body.contains("should-never-be-echoed-secret"));
    }
  }
}
