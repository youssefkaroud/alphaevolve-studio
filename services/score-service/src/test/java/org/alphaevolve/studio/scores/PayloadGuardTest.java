package org.alphaevolve.studio.scores;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.LinkedHashMap;
import java.util.Map;
import org.alphaevolve.studio.scores.domain.LedgerException;
import org.alphaevolve.studio.scores.domain.PayloadGuard;
import org.junit.jupiter.api.Test;

class PayloadGuardTest {
  private final PayloadGuard guard = new PayloadGuard();
  private final ObjectMapper mapper = new ObjectMapper();

  @Test
  void serviceUrlsAllowLoopbackHttpIncludingIpv6AndHttpsElsewhere() {
    assertEquals("http://127.0.0.1:8765", PayloadGuard.serviceUrl("http://127.0.0.1:8765"));
    assertEquals("http://localhost:8081/api", PayloadGuard.serviceUrl("http://localhost:8081/api"));
    assertEquals("http://[::1]:8081", PayloadGuard.serviceUrl("http://[::1]:8081"));
    assertEquals("https://scores.example.org/v1", PayloadGuard.serviceUrl("https://scores.example.org/v1"));
  }

  @Test
  void serviceUrlsRejectNonLoopbackHttpCredentialsQueryAndFragments() {
    assertInvariant(() -> PayloadGuard.serviceUrl("http://example.org"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://user:pw@localhost:8081"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://@localhost:8081"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://localhost:8081?x=1"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://localhost:8081?"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://localhost:8081#frag"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://localhost:8081#"));
    assertInvalid(() -> PayloadGuard.serviceUrl("file:///tmp/x"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://localhost:0"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://localhost:99999"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://localhost:not-a-port"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://localhost:8080:"));
    assertInvalid(() -> PayloadGuard.serviceUrl("http://localhost:8080/a b"));
    assertEquals("HTTP://LOCALHOST:8081/api", PayloadGuard.serviceUrl("HTTP://LOCALHOST:8081/api"));
  }

  @Test
  void recursiveGuardRejectsSnakeAndCamelSecretKeysWithoutEchoingValues() {
    for (String key : new String[] {"apiKey", "api_key", "accessToken", "clientSecret", "command"}) {
      String json = "{\"nested\": [{\"" + key + "\": \"super-sensitive-value-123\"}]}";
      LedgerException error = assertThrows(LedgerException.class,
          () -> guard.guardTree(mapper.readTree(json), "$", 240_000));
      assertEquals(400, error.status());
      assertEquals("credential_rejected", error.code());
      org.junit.jupiter.api.Assertions.assertFalse(error.getMessage().contains("super-sensitive-value-123"));
    }
  }

  @Test
  void recursiveGuardRejectsTokenTextAndCredentialedDatabaseUrls() throws Exception {
    String[] samples = {
        "sk-abcdefghij0123456789klmnop",
        "AIzaSy0123456789012345678901234",
        "GEMINI_API_KEY=abcdefgh12345",
        "postgresql://studio:very-secret-password@db.example.org:5432/postgres",
        "-----BEGIN PRIVATE KEY-----"};
    for (String sample : samples) {
      String json = mapper.writeValueAsString(Map.of("evidence", sample));
      LedgerException error = assertThrows(LedgerException.class,
          () -> guard.guardTree(mapper.readTree(json), "$", 240_000));
      assertEquals("credential_rejected", error.code());
    }
  }

  @Test
  void canonicalDigestIsIndependentOfMapInsertionOrder() {
    Map<String, Object> first = new LinkedHashMap<>();
    first.put("b", 2);
    first.put("a", Map.of("z", 1, "y", 2.5));
    Map<String, Object> second = new LinkedHashMap<>();
    second.put("a", Map.of("y", 2.5, "z", 1));
    second.put("b", 2);
    assertEquals(guard.digest(first), guard.digest(second));
    assertEquals(64, guard.digest(first).length());
  }

  private static void assertInvalid(Runnable action) {
    LedgerException error = assertThrows(LedgerException.class, action::run);
    assertEquals(400, error.status());
  }

  private static void assertInvariant(Runnable action) {
    LedgerException error = assertThrows(LedgerException.class, action::run);
    assertEquals(422, error.status());
  }
}
