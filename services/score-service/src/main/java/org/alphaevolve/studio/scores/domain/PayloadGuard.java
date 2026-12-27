package org.alphaevolve.studio.scores.domain;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import java.net.URI;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.Iterator;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import org.springframework.stereotype.Component;

/** Recursive credential/size guard, identifier rules, and canonical record digests. */
@Component
public class PayloadGuard {
  public static final double MAX_ABS_SCORE = 1.0e150;
  public static final long MAX_DURATION_MS = 86_400_000L;
  public static final long MAX_COUNT = 1_000_000_000_000L;

  public static final String SLUG_REGEX = "^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$";
  public static final String TASK_REGEX = "^[A-Za-z0-9_-]{1,64}$";
  public static final String METRIC_REGEX = "^[a-z][a-z0-9_]{0,63}$";
  public static final String IDEMPOTENCY_REGEX = "^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$";
  public static final String SHA256_REGEX = "^[0-9a-f]{64}$";
  public static final String UUID_REGEX =
      "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$";
  public static final String ERROR_CODE_REGEX = "^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$";

  public static final Pattern SLUG = Pattern.compile(SLUG_REGEX);
  public static final Pattern TASK = Pattern.compile(TASK_REGEX);
  public static final Pattern METRIC = Pattern.compile(METRIC_REGEX);
  public static final Pattern IDEMPOTENCY = Pattern.compile(IDEMPOTENCY_REGEX);
  public static final Pattern SHA256 = Pattern.compile(SHA256_REGEX);
  public static final Pattern UUID_VALUE = Pattern.compile(UUID_REGEX);
  public static final Pattern ERROR_CODE = Pattern.compile(ERROR_CODE_REGEX);

  private static final Set<String> LOOPBACK_HOSTS = Set.of("127.0.0.1", "localhost", "::1");
  private static final Set<String> FORBIDDEN_KEYS = Set.of(
      "apikey", "api_key", "token", "accesstoken", "access_token", "secret",
      "clientsecret", "client_secret", "password", "authorization",
      "privatekey", "private_key", "servicekey", "service_key",
      "command", "shell", "cmd");

  private static final Pattern CAMEL_BOUNDARY = Pattern.compile("(?<=[a-z0-9])(?=[A-Z])");
  private static final Pattern CREDENTIAL_TEXT = Pattern.compile(
      String.join("|",
          "AIza[0-9A-Za-z_-]{20,}",
          "sk-[0-9A-Za-z_-]{20,}",
          "ghp_[0-9A-Za-z]{20,}",
          "github_pat_[0-9A-Za-z_]{20,}",
          "xox[baprs]-[0-9A-Za-z-]{10,}",
          "AKIA[0-9A-Z]{16}",
          "-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
          "(?:GEMINI|GOOGLE|OPENAI|ANTHROPIC|SUPABASE)_API_KEY[ ]*[:=][ ]*[^ ,;\\s]{8,}",
          "postgres(?:ql)?://[^\\s/:@]{1,128}:[^\\s/@]{1,256}@"),
      Pattern.CASE_INSENSITIVE);

  private final ObjectMapper canonicalMapper;

  public PayloadGuard() {
    this.canonicalMapper = new ObjectMapper()
        .enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS);
  }

  public void guardTree(JsonNode node, String path, int maxTextBytes) {
    if (node == null || node.isNull() || node.isMissingNode()) {
      return;
    }
    if (node.isObject()) {
      Iterator<Map.Entry<String, JsonNode>> fields = node.fields();
      while (fields.hasNext()) {
        Map.Entry<String, JsonNode> entry = fields.next();
        String key = entry.getKey();
        String snake = CAMEL_BOUNDARY.matcher(key).replaceAll("_").toLowerCase(Locale.ROOT);
        if (FORBIDDEN_KEYS.contains(key.toLowerCase(Locale.ROOT)) || FORBIDDEN_KEYS.contains(snake)) {
          throw LedgerException.credential(
              path + " contains a credential or command field (" + key + "); remove it before sending.");
        }
        guardTree(entry.getValue(), path + "." + key, maxTextBytes);
      }
    } else if (node.isArray()) {
      for (int index = 0; index < node.size(); index++) {
        guardTree(node.get(index), path + "[" + index + "]", maxTextBytes);
      }
    } else if (node.isTextual()) {
      String text = node.textValue();
      if (text.getBytes(StandardCharsets.UTF_8).length > maxTextBytes) {
        throw LedgerException.tooLarge(path + " exceeds the local text size limit.");
      }
      if (CREDENTIAL_TEXT.matcher(text).find()) {
        throw LedgerException.credential(path + " contains credential-like text; remove secrets before recording.");
      }
    }
  }

  public String canonicalJson(Object value) {
    try {
      return canonicalMapper.writeValueAsString(value);
    } catch (JsonProcessingException exception) {
      throw LedgerException.invalid("Payload could not be canonically serialized.");
    }
  }

  public String digest(Map<String, Object> normalized) {
    try {
      MessageDigest sha = MessageDigest.getInstance("SHA-256");
      byte[] hash = sha.digest(canonicalJson(normalized).getBytes(StandardCharsets.UTF_8));
      return HexFormat.of().formatHex(hash);
    } catch (NoSuchAlgorithmException exception) {
      throw new IllegalStateException("SHA-256 is unavailable", exception);
    }
  }

  public static String text(String value, String field, int maxChars, boolean required) {
    if (value == null) {
      if (required) throw LedgerException.invalid(field + " is required and must be a non-empty string.");
      return null;
    }
    if (required && value.isBlank()) throw LedgerException.invalid(field + " must not be empty.");
    if (value.length() > maxChars) throw LedgerException.tooLarge(field + " exceeds " + maxChars + " characters.");
    for (int index = 0; index < value.length(); index++) {
      char ch = value.charAt(index);
      if (ch < 32 && ch != '\n' && ch != '\t') {
        throw LedgerException.invalid(field + " contains unsupported control characters.");
      }
    }
    return value;
  }

  public static double finite(Double value, String field) {
    if (value == null || !Double.isFinite(value) || value < -MAX_ABS_SCORE || value > MAX_ABS_SCORE) {
      throw LedgerException.invariant(field + " must be finite and within +/-1e+150.");
    }
    return value;
  }

  public static Double optionalNonNegative(Double value, String field) {
    if (value == null) return null;
    finite(value, field);
    if (value < 0.0) throw LedgerException.invariant(field + " must be at least 0.");
    return value;
  }

  public static String serviceUrl(String value) {
    text(value, "baseUrl", 300, true);
    for (int index = 0; index < value.length(); index++) {
      char ch = value.charAt(index);
      if (Character.isWhitespace(ch) || Character.isSpaceChar(ch) || ch < 32
          || ch == '\\' || ch == '"' || ch == '\'' || ch == '<' || ch == '>') {
        throw LedgerException.invalid("baseUrl must not contain whitespace, control, or unsafe characters.");
      }
    }
    URI parsed;
    try {
      parsed = new URI(value);
    } catch (URISyntaxException exception) {
      throw LedgerException.invalid("baseUrl is not a valid URL.");
    }
    String scheme = parsed.getScheme() == null ? "" : parsed.getScheme().toLowerCase(Locale.ROOT);
    String rawHost = parsed.getHost() == null ? "" : parsed.getHost();
    if (rawHost.startsWith("[") && rawHost.endsWith("]")) {
      rawHost = rawHost.substring(1, rawHost.length() - 1);
    }
    String host = rawHost.toLowerCase(Locale.ROOT);
    String authority = parsed.getRawAuthority() == null ? "" : parsed.getRawAuthority();
    if (!(scheme.equals("http") || scheme.equals("https")) || host.isEmpty()
        || parsed.getUserInfo() != null || value.indexOf('?') >= 0 || value.indexOf('#') >= 0
        || parsed.getQuery() != null || parsed.getFragment() != null) {
      throw LedgerException.invalid(
          "baseUrl must be an http(s) origin/path without credentials, query, or fragment.");
    }
    int port = parsed.getPort();
    if (authority.endsWith(":") || (port != -1 && (port < 1 || port > 65535))) {
      throw LedgerException.invalid("baseUrl has an invalid port.");
    }
    if (scheme.equals("http") && !LOOPBACK_HOSTS.contains(host)) {
      throw LedgerException.invariant("baseUrl must use loopback for http or https for non-loopback hosts.");
    }
    return value;
  }
}
