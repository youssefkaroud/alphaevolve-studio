package org.alphaevolve.studio.local;

import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.math.BigDecimal;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.URLDecoder;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.regex.Pattern;

/** Local-only REST facade for AlphaEvolve Studio. It never launches evaluation. */
public final class LocalStudioServer implements AutoCloseable {
  private static final int MAX_BODY_BYTES = 1_500_000;
  private static final int MAX_PROCESS_OUTPUT_BYTES = 2_500_000;
  private static final long PROCESS_TIMEOUT_SECONDS = 20;
  private static final Pattern SAFE_NAME = Pattern.compile("[A-Za-z0-9_-]{1,64}");
  private static final Pattern SAFE_TEMPLATE = Pattern.compile("[A-Za-z0-9_-]{1,64}");
  private static final Pattern SAFE_SERVER_KEY = Pattern.compile("[A-Za-z0-9][A-Za-z0-9._-]{0,79}");
  private static final Pattern SAFE_SESSION_ID = Pattern.compile(
      "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}");
  private static final Pattern SAFE_QUERY_KEY = Pattern.compile("[A-Za-z][A-Za-z0-9]{0,31}");
  private static final Set<String> CREDENTIAL_HEADERS = setOf(
      "authorization", "proxy-authorization", "x-api-key", "x-goog-api-key");
  private static final Pattern CREDENTIAL_LIKE_TEXT = Pattern.compile(
      "(?:AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z_-]{20,}|"
          + "(?:GEMINI|GOOGLE)_API_KEY[ ]*[:=][ ]*[^ ,;]{12,})",
      Pattern.CASE_INSENSITIVE);
  /** Credential variable names from studio_aspects/credentials.py; a parity test keeps the two equal. */
  private static final Set<String> CREDENTIAL_ENV_EXACT = setOf(
      "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "MISTRAL_API_KEY",
      "GROQ_API_KEY", "DEEPSEEK_API_KEY", "COHERE_API_KEY", "OPENROUTER_API_KEY", "TOGETHER_API_KEY",
      "FIREWORKS_API_KEY", "XAI_API_KEY", "PERPLEXITY_API_KEY", "CEREBRAS_API_KEY", "SAMBANOVA_API_KEY",
      "AZURE_OPENAI_API_KEY", "HUGGINGFACEHUB_API_TOKEN", "STUDIO_MODEL_API_KEY",
      "GOOGLE_APPLICATION_CREDENTIALS", "HF_TOKEN", "CO_API_KEY", "AWS_BEARER_TOKEN_BEDROCK",
      "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "SPRING_DATASOURCE_PASSWORD",
      "SCORE_DATASOURCE_PASSWORD");
  /** Credential variable suffixes from studio_aspects/credentials.py; a parity test keeps the two equal. */
  private static final List<String> CREDENTIAL_ENV_SUFFIXES = List.of(
      "_API_KEY", "_API_TOKEN", "_ACCESS_TOKEN", "_AUTH_TOKEN", "_CLIENT_SECRET", "_SECRET_KEY",
      "_PRIVATE_KEY", "_SERVICE_ROLE_KEY", "_DATASOURCE_PASSWORD");
  private static final Set<String> TASK_FIELDS = setOf("name", "template");
  private static final Set<String> EVALUATION_FIELDS = setOf(
      "taskName", "objective", "taskContract", "program", "evaluator", "context");
  private static final Set<String> PREVIEW_FIELDS = setOf(
      "objective", "taskContract", "protectedCode", "evaluator", "context");
  /** Release version from studio.py (studio.VERSION); a parity test keeps the two equal. */
  private static final String STUDIO_VERSION = "0.2.0";
  private static final String API_PREFIX = "/api/v1";

  private final Path root;
  private final Path webRoot;
  private final String python;
  private final HttpServer server;
  private final ExecutorService executor;
  private final Set<String> allowedHosts;
  private final String frameAncestors;

  private LocalStudioServer(Path root, Path webRoot, String python, String host, int port)
      throws IOException {
    this.root = root.toAbsolutePath().normalize().toRealPath();
    this.webRoot = webRoot.toAbsolutePath().normalize().toRealPath();
    this.python = python;
    if (!Files.isDirectory(this.root)) throw new IllegalArgumentException("Workspace root is not a directory.");
    if (!this.webRoot.startsWith(this.root) || !Files.isDirectory(this.webRoot)) {
      throw new IllegalArgumentException("Web root must be a directory inside the Studio workspace.");
    }
    this.server = HttpServer.create(new InetSocketAddress(host, port), 32);
    this.allowedHosts = configuredAllowedHosts(host);
    this.frameAncestors = configuredFrameAncestors();
    this.executor = Executors.newFixedThreadPool(4, runnable -> {
      Thread thread = new Thread(runnable, "studio-http");
      thread.setDaemon(false);
      return thread;
    });
    this.server.setExecutor(executor);
    this.server.createContext("/", this::handle);
  }

  public static void main(String[] args) throws Exception {
    Map<String, String> options = parseOptions(args);
    Path root = Paths.get(options.getOrDefault("--root", ".")).toAbsolutePath().normalize();
    Path webRoot = Paths.get(options.getOrDefault("--webroot", "local_studio/web"))
        .toAbsolutePath().normalize();
    String host = options.getOrDefault("--host", "127.0.0.1");
    int port = Integer.parseInt(options.getOrDefault("--port", "8765"));
    String python = options.getOrDefault("--python", "python3");
    if (port < 0 || port > 65535) throw new IllegalArgumentException("Port must be between 0 and 65535.");

    LocalStudioServer app = new LocalStudioServer(root, webRoot, python, host, port);
    CountDownLatch stopped = new CountDownLatch(1);
    Runtime.getRuntime().addShutdownHook(new Thread(() -> {
      app.close();
      stopped.countDown();
    }, "studio-shutdown"));
    app.server.start();
    System.out.println("LISTENING http://" + host + ":" + app.server.getAddress().getPort());
    System.out.println("Workspace: " + root);
    if (!isLoopbackHost(host)) {
      System.err.println("WARNING: unauthenticated local API is bound beyond loopback; use only in a trusted preview environment.");
    }
    try {
      stopped.await();
    } catch (InterruptedException interrupted) {
      Thread.currentThread().interrupt();
      app.close();
    }
  }

  private static Map<String, String> parseOptions(String[] args) {
    Map<String, String> options = new LinkedHashMap<>();
    Set<String> allowed = setOf("--root", "--webroot", "--host", "--port", "--python");
    for (int index = 0; index < args.length; index++) {
      String key = args[index];
      if (!allowed.contains(key)) throw new IllegalArgumentException("Unsupported option: " + key);
      if (index + 1 >= args.length) throw new IllegalArgumentException("Missing value for " + key);
      options.put(key, args[++index]);
    }
    return options;
  }

  private static boolean isLoopbackHost(String host) {
    return "127.0.0.1".equals(host) || "localhost".equalsIgnoreCase(host) || "::1".equals(host);
  }

  private static Set<String> configuredAllowedHosts(String bindHost) {
    Set<String> hosts = new LinkedHashSet<>(Arrays.asList("localhost", "127.0.0.1", "::1", "[::1]"));
    hosts.add(normalizeHost(bindHost));
    String configured = System.getenv("STUDIO_ALLOWED_HOSTS");
    if (configured != null) {
      for (String host : configured.split(",")) {
        String candidate = host.trim().toLowerCase(Locale.ROOT);
        if (!candidate.isEmpty()) hosts.add(candidate);
      }
    }
    return Collections.unmodifiableSet(hosts);
  }

  private static String normalizeHost(String hostOrAuthority) {
    String value = hostOrAuthority.trim().toLowerCase(Locale.ROOT);
    if (value.startsWith("[")) {
      int closing = value.indexOf(']');
      if (closing >= 0) return value.substring(1, closing);
    }
    int firstColon = value.indexOf(':');
    int lastColon = value.lastIndexOf(':');
    if (firstColon >= 0 && firstColon == lastColon) return value.substring(0, firstColon);
    return value;
  }

  private boolean isAllowedHost(String host) {
    String candidate = normalizeHost(host);
    for (String allowed : allowedHosts) {
      if (allowed.startsWith("*.") && candidate.endsWith(allowed.substring(1))) return true;
      if (allowed.startsWith(".") && candidate.endsWith(allowed) && candidate.length() > allowed.length()) return true;
      if (candidate.equals(allowed)) return true;
    }
    return false;
  }

  private void validateHostAndOrigin(HttpExchange exchange) {
    String hostHeader = exchange.getRequestHeaders().getFirst("Host");
    if (hostHeader == null || !isAllowedHost(hostHeader)) {
      throw new ApiFailure(403, "Request Host is not allowed by this local server.");
    }
    String originHeader = exchange.getRequestHeaders().getFirst("Origin");
    if (originHeader != null) {
      URI origin;
      try {
        origin = URI.create(originHeader);
      } catch (IllegalArgumentException invalid) {
        throw new ApiFailure(403, "Request Origin is invalid.");
      }
      String scheme = origin.getScheme();
      if (origin.getHost() == null || origin.getUserInfo() != null
          || !("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme))
          || !isAllowedHost(origin.getHost())) {
        throw new ApiFailure(403, "Request Origin is not allowed by this local server.");
      }
      if (!normalizeHost(hostHeader).equals(normalizeHost(origin.getHost()))
          && !(isAllowedHost(hostHeader) && isAllowedHost(origin.getHost()))) {
        throw new ApiFailure(403, "Request Origin does not match the local service Host.");
      }
    }
    String fetchSite = exchange.getRequestHeaders().getFirst("Sec-Fetch-Site");
    if (fetchSite != null && "cross-site".equalsIgnoreCase(fetchSite.trim())) {
      throw new ApiFailure(403, "Cross-site browser requests are not accepted.");
    }
  }

  private void handle(HttpExchange exchange) throws IOException {
    setSecurityHeaders(exchange.getResponseHeaders());
    String method = exchange.getRequestMethod().toUpperCase();
    try {
      validateHostAndOrigin(exchange);
    } catch (ApiFailure failure) {
      sendJson(exchange, failure.status, mapOf("error", failure.getMessage()));
      exchange.close();
      return;
    }
    String path = exchange.getRequestURI().getPath();
    try {
      if (path.startsWith(API_PREFIX)) {
        handleApi(exchange, method, path);
      } else {
        serveStatic(exchange, method, path);
      }
    } catch (ApiFailure failure) {
      sendJson(exchange, failure.status, mapOf("error", failure.getMessage()));
    } catch (IllegalArgumentException failure) {
      sendJson(exchange, 400, mapOf("error", safeMessage(failure.getMessage())));
    } catch (ProcessTimeout failure) {
      sendJson(exchange, 504, mapOf("error", "The local validation helper timed out."));
    } catch (Exception failure) {
      System.err.println("Local Studio request failed for " + method + " " + path + " ("
          + failure.getClass().getSimpleName() + ").");
      sendJson(exchange, 500, mapOf("error", "Local Studio could not complete the request."));
    } finally {
      exchange.close();
    }
  }

  private void handleApi(HttpExchange exchange, String method, String path) throws Exception {
    rejectCredentialHeaders(exchange);
    if (path.equals(API_PREFIX) || path.equals(API_PREFIX + "/")) {
      sendJson(exchange, 200, mapOf(
          "service", "AlphaEvolve Studio Local Workbench",
          "apiVersion", "v1",
          "status", "online",
          "offlinePreview", true,
          "browserModelCalls", false,
          "apiKeyAccepted", false,
          "candidateExecution", "gated"));
      return;
    }

    if ("GET".equals(method) && "/api/v1/status".equals(path)) {
      sendJson(exchange, 200, mapOf(
          "service", "AlphaEvolve Studio Local Workbench",
          "status", "online",
          "version", STUDIO_VERSION,
          "mode", "local-offline",
          "modelApiCallsFromBrowser", false,
          "apiKeyAcceptedByRestApi", false,
          "evaluationRequestsStored", false,
          "candidateExecution", "gated-on-readiness"));
      return;
    }
    if ("GET".equals(method) && "/api/v1/readiness".equals(path)) {
      sendPythonJson(exchange, 200, "evaluation_readiness.py", "--json");
      return;
    }
    if ("GET".equals(method) && "/api/v1/catalog".equals(path)) {
      sendPythonJson(exchange, 200, "studio.py", "catalog", "--json");
      return;
    }
    if ("POST".equals(method) && "/api/v1/requests/preview".equals(path)) {
      byte[] body = readBody(exchange, true);
      Map<String, Object> request = parseObject(body, wireFormat(exchange));
      requireOnlyFields(request, PREVIEW_FIELDS);
      rejectCredentialLikeText(request);
      // Forward canonical JSON so the preview helper sees exactly one format.
    byte[] canonicalBody = writeJsonBytes(request);
    ProcessResult result = runPython(Arrays.asList(
          root.resolve("request_optimizer.py").toString(), "--stdin-json"), canonicalBody);
      if (result.exitCode != 0) {
        sendJson(exchange, 400, safePythonError(result.output));
      } else {
        sendRawJson(exchange, 200, result.output);
      }
      return;
    }
    if ("POST".equals(method) && "/api/v1/tasks".equals(path)) {
      Map<String, Object> request = parseObject(readBody(exchange, true), wireFormat(exchange));
      requireOnlyFields(request, TASK_FIELDS);
      String name = requireString(request, "name", 64, true);
      String template = requireString(request, "template", 64, true);
      if (!SAFE_NAME.matcher(name).matches()) {
        throw new IllegalArgumentException("Task name may contain letters, numbers, underscores and hyphens only.");
      }
      if (!SAFE_TEMPLATE.matcher(template).matches()) {
        throw new IllegalArgumentException("Template name is invalid.");
      }
      Path tasksDirectory = checkedTasksDirectory();
      ProcessResult result = runPython(Arrays.asList(
          root.resolve("new_task.py").toString(), name, "--type", template,
          "--dir", tasksDirectory.toString()), null);
      if (result.exitCode != 0) {
        int status = result.output.contains("Destination already exists") ? 409 : 422;
        sendJson(exchange, status, mapOf("error", status == 409
            ? "A task with that name already exists." : "The task could not be scaffolded from that template."));
      } else {
        sendJson(exchange, 201, mapOf(
            "created", true,
            "path", "tasks/" + name,
            "template", template,
            "candidateExecution", "not-started"));
      }
      return;
    }
    if ("POST".equals(method) && "/api/v1/tasks/validate".equals(path)) {
      Map<String, Object> request = parseObject(readBody(exchange, true), wireFormat(exchange));
      requireOnlyFields(request, setOf("name"));
      String name = requireString(request, "name", 64, true);
      if (!SAFE_NAME.matcher(name).matches()) {
        throw new IllegalArgumentException("Task name may contain letters, numbers, underscores and hyphens only.");
      }
      Path tasksDirectory = checkedTasksDirectory();
      if (!Files.isDirectory(tasksDirectory)) {
        throw new ApiFailure(404, "Task was not found in the Studio tasks directory.");
      }
      Path realTasksDirectory = tasksDirectory.toRealPath();
      Path taskCandidate = realTasksDirectory.resolve(name).normalize();
      if (!taskCandidate.startsWith(realTasksDirectory) || !Files.isDirectory(taskCandidate)) {
        throw new ApiFailure(404, "Task was not found in the Studio tasks directory.");
      }
      Path taskPath = taskCandidate.toRealPath();
      if (!taskPath.startsWith(realTasksDirectory)) {
        throw new ApiFailure(404, "Task path is outside the Studio tasks directory.");
      }
      for (String protectedFile : Arrays.asList("program.py", "task.yaml", "requirements.txt", "README.md")) {
        Path candidateFile = taskPath.resolve(protectedFile);
        if (Files.exists(candidateFile) && !candidateFile.toRealPath().startsWith(taskPath)) {
          throw new ApiFailure(422, "Task contains a file link outside its task directory.");
        }
      }
      ProcessResult result = runPython(Arrays.asList(
          root.resolve("studio.py").toString(), "validate", "tasks/" + name, "--json"), null);
      if (result.exitCode != 0 && !looksLikeJson(result.output)) {
        sendJson(exchange, 422, mapOf("error", "Static task validation could not complete."));
      } else {
        sendRawJson(exchange, result.exitCode == 0 ? 200 : 422, result.output);
      }
      return;
    }
    if ("POST".equals(method) && "/api/v1/evaluations".equals(path)) {
      Map<String, Object> request = parseObject(readBody(exchange, true), wireFormat(exchange));
      requireOnlyFields(request, EVALUATION_FIELDS);
      rejectCredentialLikeText(request);
      requireString(request, "taskName", 64, true);
      requireString(request, "taskContract", 500_000, true);
      requireString(request, "program", 750_000, true);
      requireString(request, "evaluator", 500_000, true);
      optionalString(request, "objective", 250_000);
      optionalString(request, "context", 500_000);
      sendEvaluationGate(exchange);
      return;
    }

    if (handleLedgerAndCouncilApi(exchange, method, path)) {
      return;
    }

    if (path.startsWith(API_PREFIX)) {
      exchange.getResponseHeaders().set("Allow", "GET, POST");
      sendJson(exchange, 404, mapOf("error", "No local Studio API route matches this request."));
      return;
    }
    serveStatic(exchange, method, path);
  }

  private static void rejectCredentialHeaders(HttpExchange exchange) {
    for (Map.Entry<String, List<String>> header : exchange.getRequestHeaders().entrySet()) {
      if (CREDENTIAL_HEADERS.contains(header.getKey().toLowerCase(Locale.ROOT))) {
        throw new ApiFailure(400,
            "Credential headers are not accepted by this local API. Use the hidden terminal prompt instead.");
      }
    }
  }

  private static String singleHeader(HttpExchange exchange, String name, int maxLength) {
    List<String> values = exchange.getRequestHeaders().get(name);
    if (values == null || values.isEmpty()) return null;
    if (values.size() != 1) throw new ApiFailure(400, name + " must not be repeated.");
    String value = values.get(0).trim();
    if (value.isEmpty() || value.length() > maxLength) {
      throw new ApiFailure(400, name + " has an invalid length.");
    }
    return value;
  }

  private static Map<String, Object> parseQuery(String rawQuery) {
    Map<String, Object> query = new LinkedHashMap<>();
    if (rawQuery == null || rawQuery.isEmpty()) return query;
    if (rawQuery.length() > 2048) throw new ApiFailure(400, "Query string exceeds the local size limit.");
    String[] pairs = rawQuery.split("&");
    if (pairs.length > 8) throw new ApiFailure(400, "Too many query parameters.");
    for (String pair : pairs) {
      int equals = pair.indexOf('=');
      String rawKey = equals < 0 ? pair : pair.substring(0, equals);
      String rawValue = equals < 0 ? "" : pair.substring(equals + 1);
      String key = URLDecoder.decode(rawKey, StandardCharsets.UTF_8);
      String value = URLDecoder.decode(rawValue, StandardCharsets.UTF_8);
      if (!SAFE_QUERY_KEY.matcher(key).matches() || value.length() > 200) {
        throw new ApiFailure(400, "Query parameter name or value is invalid.");
      }
      if (query.put(key, value) != null) {
        throw new ApiFailure(400, "Query parameter " + key + " must not be repeated.");
      }
    }
    return query;
  }

  private boolean handleLedgerAndCouncilApi(HttpExchange exchange, String method, String path) throws Exception {
    String sub = path.substring(API_PREFIX.length());
    String op = null;
    Set<String> allowed = null;
    Map<String, Object> pathParams = new LinkedHashMap<>();
    String bodyServerKey = null;

    if (sub.equals("/ledger")) {
      op = "ledger.stats";
      allowed = setOf("GET");
    } else if (sub.equals("/servers")) {
      op = "GET".equals(method) ? "servers.list" : "servers.upsert";
      allowed = setOf("GET", "POST");
    } else if (sub.startsWith("/servers/") && sub.indexOf('/', "/servers/".length()) < 0) {
      String key = sub.substring("/servers/".length());
      if (!SAFE_SERVER_KEY.matcher(key).matches()) {
        throw new ApiFailure(404, "No local Studio API route matches this request.");
      }
      pathParams.put("serverKey", key);
      allowed = setOf("GET", "PUT");
      op = "GET".equals(method) ? "servers.get" : "servers.upsert";
      if ("PUT".equals(method)) bodyServerKey = key;
    } else if (sub.equals("/runs")) {
      op = "GET".equals(method) ? "runs.list" : "runs.create";
      allowed = setOf("GET", "POST");
    } else if (sub.equals("/scores/rankings")) {
      op = "scores.rankings";
      allowed = setOf("GET");
    } else if (sub.equals("/scores/summary")) {
      op = "scores.summary";
      allowed = setOf("GET");
    } else if (sub.equals("/scores")) {
      op = "GET".equals(method) ? "scores.list" : "scores.create";
      allowed = setOf("GET", "POST");
    } else if (sub.equals("/health")) {
      op = "health.summary";
      allowed = setOf("GET");
    } else if (sub.equals("/solves")) {
      op = "solves.create";
      allowed = setOf("POST");
    } else if (sub.equals("/council/deliberations")) {
      op = "council.deliberate";
      allowed = setOf("POST");
    } else if (sub.equals("/council/prompt-packs")) {
      op = "council.promptPack";
      allowed = setOf("POST");
    } else if (sub.equals("/council/transcripts")) {
      op = "council.ingest";
      allowed = setOf("POST");
    } else if (sub.equals("/council/sessions")) {
      op = "council.list";
      allowed = setOf("GET");
    } else if (sub.startsWith("/council/sessions/") && sub.indexOf('/', "/council/sessions/".length()) < 0) {
      String sessionId = sub.substring("/council/sessions/".length());
      if (!SAFE_SESSION_ID.matcher(sessionId).matches()) {
        throw new ApiFailure(404, "No local Studio API route matches this request.");
      }
      pathParams.put("sessionId", sessionId);
      op = "council.get";
      allowed = setOf("GET");
    }

    if (allowed == null) return false;
    if (!allowed.contains(method)) {
      exchange.getResponseHeaders().set("Allow", String.join(", ", allowed));
      sendJson(exchange, 405, mapOf("error", "Method is not allowed for this local Studio route.", "code", "method_not_allowed"));
      return true;
    }

    Map<String, Object> query = parseQuery(exchange.getRequestURI().getRawQuery());
    Object requestBody = null;
    if ("POST".equals(method) || "PUT".equals(method)) {
      requestBody = parseObject(readBody(exchange, true), wireFormat(exchange));
      if (bodyServerKey != null) {
        Map<String, Object> serverBody = new LinkedHashMap<>(asObject(requestBody));
        Object supplied = serverBody.get("serverKey");
        if (supplied != null && !bodyServerKey.equals(supplied)) {
          throw new ApiFailure(400, "Path serverKey must match body serverKey.");
        }
        serverBody.put("serverKey", bodyServerKey);
        requestBody = serverBody;
      }
    }

    Map<String, Object> envelope = mapOf(
        "op", op,
        "query", query,
        "path", pathParams,
        "body", requestBody,
        "idempotencyKey", singleHeader(exchange, "Idempotency-Key", 128));
    ProcessResult result = runPython(
        Arrays.asList(root.resolve("studio_api.py").toString()),
        JsonCodec.stringify(envelope).getBytes(StandardCharsets.UTF_8));
    if (result.exitCode != 0 || !looksLikeJson(result.output)) {
      sendJson(exchange, 503, mapOf("error", "The local Studio helper did not return a valid response.", "code", "helper_unavailable"));
      return true;
    }
    Map<String, Object> reply = asObject(JsonCodec.parse(result.output));
    Object rawStatus = reply.get("status");
    if (!(rawStatus instanceof BigDecimal) || !reply.containsKey("body")) {
      sendJson(exchange, 503, mapOf("error", "The local Studio helper returned an invalid envelope.", "code", "helper_unavailable"));
      return true;
    }
    int status;
    try {
      status = ((BigDecimal) rawStatus).intValueExact();
    } catch (ArithmeticException invalidStatus) {
      throw new ApiFailure(503, "The local Studio helper returned an invalid status.");
    }
    if (status < 200 || status > 599) throw new ApiFailure(503, "The local Studio helper returned an invalid status.");
    sendRawJson(exchange, status, JsonCodec.stringify(reply.get("body")));
    return true;
  }

  private void sendEvaluationGate(HttpExchange exchange) throws Exception {
    ProcessResult result = runPython(Arrays.asList(
        root.resolve("evaluation_readiness.py").toString(), "--json"), null);
    if (result.exitCode != 0 || !looksLikeJson(result.output)) {
      sendJson(exchange, 503, mapOf(
          "status", "blocked",
          "executionAllowed", false,
          "reason", "Readiness could not be verified; candidate execution fails closed.",
          "providerCallsMade", false));
      return;
    }
    Object parsed = JsonCodec.parse(result.output);
    Map<String, Object> readiness = asObject(parsed);
    boolean ready = Boolean.TRUE.equals(readiness.get("executionAllowed"));
    if (ready) {
      sendJson(exchange, 501, mapOf(
          "status", "terminal-only",
          "executionAllowed", false,
          "reason", "The REST endpoint does not launch evolution. Use the local terminal wrapper for hidden key entry and per-run consent.",
          "readiness", readiness,
          "providerCallsMade", false));
      return;
    }
    sendJson(exchange, 423, mapOf(
        "status", "blocked",
        "executionAllowed", false,
        "reason", "Candidate execution is gated until every readiness gate passes; see readiness.gates.",
        "readiness", readiness,
        "requestStored", false,
        "candidateCodeExecuted", false,
        "providerCallsMade", false,
        "apiKeyAccepted", false));
  }

  private void serveStatic(HttpExchange exchange, String method, String requestPath) throws IOException {
    if (!"GET".equals(method) && !"HEAD".equals(method)) {
      exchange.getResponseHeaders().set("Allow", "GET, HEAD");
      sendJson(exchange, 405, mapOf("error", "Only GET and HEAD are allowed for static files."));
      return;
    }
    String relative;
    if (requestPath.equals("/")) {
      relative = "index.html";
    } else if (requestPath.equals("/docs") || requestPath.equals("/docs/") || requestPath.equals("/swagger")) {
      relative = "swagger/index.html";
    } else {
      relative = requestPath.substring(1);
    }
    Path file = webRoot.resolve(relative).normalize();
    if (!file.startsWith(webRoot) || !Files.isRegularFile(file)) {
      sendJson(exchange, 404, mapOf("error", "Local Studio page was not found."));
      return;
    }
    file = file.toRealPath();
    if (!file.startsWith(webRoot)) {
      sendJson(exchange, 404, mapOf("error", "Local Studio page was not found."));
      return;
    }
    long size = Files.size(file);
    if (size > MAX_PROCESS_OUTPUT_BYTES) {
      sendJson(exchange, 413, mapOf("error", "Static asset exceeds the configured size limit."));
      return;
    }
    byte[] body = Files.readAllBytes(file);
    Headers headers = exchange.getResponseHeaders();
    headers.set("Content-Type", contentType(file));
    headers.set("Cache-Control", "no-store");
    if ("HEAD".equals(method)) {
      exchange.sendResponseHeaders(200, -1);
      return;
    }
    exchange.sendResponseHeaders(200, body.length);
    try (OutputStream output = exchange.getResponseBody()) {
      output.write(body);
    }
  }

  private Path checkedTasksDirectory() throws IOException {
    Path tasks = root.resolve("tasks").normalize();
    if (!tasks.startsWith(root)) throw new ApiFailure(403, "Task directory is outside the Studio workspace.");
    if (Files.isSymbolicLink(tasks)) {
      throw new ApiFailure(403, "The Studio tasks directory must not be a symbolic link.");
    }
    if (Files.exists(tasks)) {
      Path real = tasks.toRealPath();
      if (!real.startsWith(root)) throw new ApiFailure(403, "Task directory resolves outside the Studio workspace.");
      return real;
    }
    return tasks;
  }

  private static String contentType(Path file) {
    String name = file.getFileName().toString().toLowerCase();
    if (name.endsWith(".html")) return "text/html; charset=utf-8";
    if (name.endsWith(".css")) return "text/css; charset=utf-8";
    if (name.endsWith(".js")) return "text/javascript; charset=utf-8";
    if (name.endsWith(".svg")) return "image/svg+xml";
    if (name.endsWith(".json")) return "application/json; charset=utf-8";
    if (name.endsWith(".yaml") || name.endsWith(".yml")) return "text/yaml; charset=utf-8";
    return "application/octet-stream";
  }

  private void sendPythonJson(HttpExchange exchange, int status, String script, String... args)
      throws Exception {
    List<String> command = new ArrayList<>();
    command.add(root.resolve(script).toString());
    command.addAll(Arrays.asList(args));
    ProcessResult result = runPython(command, null);
    if (result.exitCode != 0 || !looksLikeJson(result.output)) {
      sendJson(exchange, 503, mapOf("error", "The local Python helper did not return valid JSON."));
      return;
    }
    sendRawJson(exchange, status, result.output);
  }

  /**
   * Remove every credential-looking variable from a helper's environment. The names and
   * suffixes are the ones studio_aspects/credentials.py scrubs; a parity test keeps them equal.
   */
  private static void scrubCredentialEnvironment(Map<String, String> environment) {
    environment.entrySet().removeIf(entry -> {
      String upper = entry.getKey().toUpperCase(Locale.ROOT);
      return CREDENTIAL_ENV_EXACT.contains(upper) || CREDENTIAL_ENV_SUFFIXES.stream().anyMatch(upper::endsWith);
    });
  }

  private ProcessResult runPython(List<String> scriptAndArgs, byte[] stdin) throws Exception {
    List<String> command = new ArrayList<>();
    command.add(python);
    command.addAll(scriptAndArgs);
    ProcessBuilder builder = new ProcessBuilder(command);
    builder.directory(root.toFile());
    builder.redirectErrorStream(true);
    Map<String, String> environment = builder.environment();
    scrubCredentialEnvironment(environment);
    environment.put("PYTHONDONTWRITEBYTECODE", "1");
    Process process = builder.start();

    ByteArrayOutputStream collected = new ByteArrayOutputStream();
    AtomicBoolean overflow = new AtomicBoolean(false);
    AtomicReference<IOException> readFailure = new AtomicReference<>();
    Thread reader = new Thread(() -> drainOutput(process.getInputStream(), collected, overflow, readFailure), "studio-python-output");
    reader.setDaemon(true);
    reader.start();

    try (OutputStream processInput = process.getOutputStream()) {
      if (stdin != null) processInput.write(stdin);
    } catch (IOException inputFailure) {
      process.destroyForcibly();
      throw inputFailure;
    }

    boolean exited = process.waitFor(PROCESS_TIMEOUT_SECONDS, TimeUnit.SECONDS);
    if (!exited) {
      process.destroyForcibly();
      reader.join(3000);
      throw new ProcessTimeout();
    }
    reader.join(5000);
    if (reader.isAlive()) {
      process.destroyForcibly();
      throw new IOException("Python helper output did not close.");
    }
    if (readFailure.get() != null) throw readFailure.get();
    if (overflow.get()) throw new ApiFailure(413, "Local helper output exceeded the size limit.");
    String output = decodeUtf8(collected.toByteArray()).trim();
    return new ProcessResult(process.exitValue(), output);
  }

  private static void drainOutput(InputStream input, ByteArrayOutputStream output,
      AtomicBoolean overflow, AtomicReference<IOException> failure) {
    byte[] buffer = new byte[8192];
    int total = 0;
    try (InputStream stream = input) {
      int count;
      while ((count = stream.read(buffer)) != -1) {
        int remaining = MAX_PROCESS_OUTPUT_BYTES - total;
        if (remaining > 0) {
          int writeCount = Math.min(remaining, count);
          output.write(buffer, 0, writeCount);
          total += writeCount;
        }
        if (count > remaining) overflow.set(true);
      }
    } catch (IOException exception) {
      failure.set(exception);
    }
  }

  private static byte[] readJsonBody(HttpExchange exchange) throws IOException {
    return readBody(exchange, true);
  }

  /**
   * Read one bounded request body. JSON stays the default; TOON (text/toon) and
   * XML (application/xml) are alternate wire views decoded by the single Python
   * codec into the same object model, so every downstream validation rule is
   * byte-for-byte the one used by the CLI. {@code allowAlternateWire=false}
   * keeps binary/passthrough endpoints JSON-only.
   */
  private static byte[] readBody(HttpExchange exchange, boolean allowAlternateWire) throws IOException {
    String contentType = exchange.getRequestHeaders().getFirst("Content-Type");
    String mediaType = contentType == null ? "" : contentType.toLowerCase().split(";", 2)[0].trim();
    if (!mediaType.equals("application/json")
        && !(allowAlternateWire && (mediaType.equals("text/toon") || mediaType.equals("application/xml")))) {
      throw new ApiFailure(415, "Content-Type must be application/json, text/toon, or application/xml.");
    }
    String lengthHeader = exchange.getRequestHeaders().getFirst("Content-Length");
    if (lengthHeader != null) {
      try {
        if (Long.parseLong(lengthHeader) > MAX_BODY_BYTES) {
          throw new ApiFailure(413, "Request body exceeds the local size limit.");
        }
      } catch (NumberFormatException invalidLength) {
        throw new ApiFailure(400, "Invalid Content-Length header.");
      }
    }
    try (InputStream input = exchange.getRequestBody(); ByteArrayOutputStream output = new ByteArrayOutputStream()) {
      byte[] buffer = new byte[8192];
      int total = 0;
      int count;
      while ((count = input.read(buffer)) != -1) {
        total += count;
        if (total > MAX_BODY_BYTES) throw new ApiFailure(413, "Request body exceeds the local size limit.");
        output.write(buffer, 0, count);
      }
      return output.toByteArray();
    }
  }

  private static String wireFormat(HttpExchange exchange) {
    String contentType = exchange.getRequestHeaders().getFirst("Content-Type");
    if (contentType == null) return "json";
    String mediaType = contentType.toLowerCase().split(";", 2)[0].trim();
    if (mediaType.equals("text/toon")) return "toon";
    if (mediaType.equals("application/xml")) return "xml";
    return "json";
  }

  /**
   * Parse a body in JSON, TOON, or XML through the Python codec bridge
   * ({@code studio_api.py decodePayload}). The codec enforces the documented
   * byte/depth/node limits; the resulting map is then validated by the same
   * Java handlers as a JSON body.
   */
  private Map<String, Object> parseObject(byte[] body, String format) {
    if (!"json".equals(format)) {
      return decodeAlternateWire(body, format);
    }
    Object parsed = JsonCodec.parse(decodeUtf8(body));
    if (!(parsed instanceof Map<?, ?>)) throw new IllegalArgumentException("JSON request must be an object.");
    return asObject(parsed);
  }

  private Map<String, Object> decodeAlternateWire(byte[] body, String format) {
    String python = System.getenv("PYTHON_BIN");
    if (python == null || python.isBlank()) python = "python3";
    ProcessBuilder builder = new ProcessBuilder(
        python, root.resolve("studio_api.py").toString(), "--decode-payload", format);
    builder.directory(root.toFile());
    builder.redirectErrorStream(false);
    String raw = decodeUtf8(body);
    Map<String, String> environment = builder.environment();
    scrubCredentialEnvironment(environment);
    try {
      Process process = builder.start();
      try (OutputStream stdin = process.getOutputStream()) {
        stdin.write(raw.getBytes(StandardCharsets.UTF_8));
      }
      byte[] output = readAllBounded(process.getInputStream(), MAX_PROCESS_OUTPUT_BYTES);
      byte[] error = readAllBounded(process.getErrorStream(), MAX_PROCESS_OUTPUT_BYTES);
      if (!process.waitFor(30, TimeUnit.SECONDS)) {
        process.destroyForcibly();
        throw new ApiFailure(503, "Wire-format decoder timed out.");
      }
      if (process.exitValue() != 0) {
        throw new ApiFailure(415, "Request body is not valid " + format.toUpperCase() + " for this endpoint.");
      }
      Object parsed = JsonCodec.parse(decodeUtf8(output));
      if (!(parsed instanceof Map<?, ?>)) {
        throw new ApiFailure(415, "Decoded " + format.toUpperCase() + " payload must be an object.");
      }
      if (error.length > 0) {
        // Decoder warnings are intentionally ignored; failures are handled by exit code.
      }
      return asObject(parsed);
    } catch (IOException exception) {
      throw new ApiFailure(503, "Wire-format decoder is unavailable.");
    } catch (InterruptedException interrupted) {
      Thread.currentThread().interrupt();
      throw new ApiFailure(503, "Wire-format decoder was interrupted.");
    }
  }

  private static byte[] readAllBounded(InputStream input, int limit) throws IOException {
    try (InputStream stream = input; ByteArrayOutputStream output = new ByteArrayOutputStream()) {
      byte[] buffer = new byte[8192];
      int total = 0;
      int count;
      while ((count = stream.read(buffer)) != -1) {
        if (total + count > limit) throw new ApiFailure(413, "Decoder output exceeded the local size limit.");
        output.write(buffer, 0, count);
        total += count;
      }
      return output.toByteArray();
    }
  }

  @SuppressWarnings("unchecked")
  private static Map<String, Object> asObject(Object value) {
    if (!(value instanceof Map<?, ?>)) throw new IllegalArgumentException("JSON response must be an object.");
    return (Map<String, Object>) value;
  }

  private static void requireOnlyFields(Map<String, Object> request, Set<String> allowed) {
    Set<String> unknown = new LinkedHashSet<>(request.keySet());
    unknown.removeAll(allowed);
    if (!unknown.isEmpty()) {
      throw new IllegalArgumentException("Unknown JSON field(s): " + String.join(", ", unknown));
    }
  }

  private static void rejectCredentialLikeText(Map<String, Object> request) {
    for (Object value : request.values()) {
      if (value instanceof String && CREDENTIAL_LIKE_TEXT.matcher((String) value).find()) {
        throw new ApiFailure(400,
            "Credential-like text is not accepted. Remove secrets and use the hidden terminal prompt.");
      }
    }
  }

  private static String requireString(Map<String, Object> request, String field, int maxBytes, boolean required) {
    Object value = request.get(field);
    if (value == null) {
      if (required) throw new IllegalArgumentException("Missing required field: " + field);
      return "";
    }
    if (!(value instanceof String)) throw new IllegalArgumentException(field + " must be a string.");
    String text = (String) value;
    if (required && text.trim().isEmpty()) throw new IllegalArgumentException(field + " must not be empty.");
    if (text.getBytes(StandardCharsets.UTF_8).length > maxBytes) {
      throw new IllegalArgumentException(field + " exceeds the configured size limit.");
    }
    return text;
  }

  private static void optionalString(Map<String, Object> request, String field, int maxBytes) {
    if (request.containsKey(field)) requireString(request, field, maxBytes, false);
  }

  private static byte[] writeJsonBytes(Map<String, Object> value) {
    return encodeJson(value).getBytes(StandardCharsets.UTF_8);
  }

  @SuppressWarnings("unchecked")
  private static String encodeJson(Object value) {
    if (value == null) return "null";
    if (value instanceof String) return quoteJson((String) value);
    if (value instanceof Boolean) return value.toString();
    if (value instanceof BigDecimal) return ((BigDecimal) value).toPlainString();
    if (value instanceof Number) return value.toString();
    if (value instanceof Map<?, ?>) {
      StringBuilder builder = new StringBuilder("{");
      boolean first = true;
      for (Map.Entry<?, ?> entry : ((Map<?, ?>) value).entrySet()) {
        if (!first) builder.append(',');
        first = false;
        builder.append(quoteJson(String.valueOf(entry.getKey()))).append(':');
        builder.append(encodeJson(entry.getValue()));
      }
      return builder.append('}').toString();
    }
    if (value instanceof List<?>) {
      StringBuilder builder = new StringBuilder("[");
      boolean first = true;
      for (Object item : (List<Object>) value) {
        if (!first) builder.append(',');
        first = false;
        builder.append(encodeJson(item));
      }
      return builder.append(']').toString();
    }
    return quoteJson(String.valueOf(value));
  }

  private static String quoteJson(String text) {
    StringBuilder builder = new StringBuilder("\"");
    for (int index = 0; index < text.length(); index++) {
      char character = text.charAt(index);
      switch (character) {
        case '"': builder.append("\\\""); break;
        case '\\': builder.append("\\\\"); break;
        case '\n': builder.append("\\n"); break;
        case '\r': builder.append("\\r"); break;
        case '\t': builder.append("\\t"); break;
        default:
          if (character < 0x20) {
            builder.append(String.format("\\u%04x", (int) character));
          } else {
            builder.append(character);
          }
      }
    }
    return builder.append('"').toString();
  }

  private static String decodeUtf8(byte[] bytes) {
    try {
      return StandardCharsets.UTF_8.newDecoder()
          .onMalformedInput(CodingErrorAction.REPORT)
          .onUnmappableCharacter(CodingErrorAction.REPORT)
          .decode(ByteBuffer.wrap(bytes)).toString();
    } catch (CharacterCodingException invalid) {
      throw new IllegalArgumentException("Request must be valid UTF-8.");
    }
  }

  private static boolean looksLikeJson(String value) {
    if (value == null || value.isEmpty()) return false;
    try {
      JsonCodec.parse(value);
      return true;
    } catch (IllegalArgumentException invalid) {
      return false;
    }
  }

  private static Map<String, Object> safePythonError(String value) {
    if (looksLikeJson(value)) {
      try {
        Object parsed = JsonCodec.parse(value);
        if (parsed instanceof Map<?, ?> && ((Map<?, ?>) parsed).get("error") instanceof String) {
          return mapOf("error", ((Map<?, ?>) parsed).get("error"));
        }
      } catch (IllegalArgumentException ignored) {
        // Fall through to a generic message; helper output is never echoed.
      }
    }
    return mapOf("error", "The local request preview rejected this payload.");
  }

  private static String safeMessage(String message) {
    if (message == null || message.trim().isEmpty()) return "Invalid request.";
    if (message.length() > 240) return "Invalid request.";
    return message;
  }

  private void setSecurityHeaders(Headers headers) {
    headers.set("X-Content-Type-Options", "nosniff");
    headers.set("Referrer-Policy", "no-referrer");
    headers.set("Cross-Origin-Resource-Policy", "same-origin");
    headers.set("Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            + "img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors "
            + frameAncestors);
    // X-Frame-Options cannot express an allowlist; only emit it when nothing may frame us.
    if ("'none'".equals(frameAncestors)) headers.set("X-Frame-Options", "DENY");
    headers.set("Cache-Control", "no-store");
  }

  /**
   * Frame policy for the same-origin UI. Defaults to {@code 'none'}, so nothing may embed this
   * unauthenticated local service. A trusted preview environment can opt in by naming the
   * origins that frame it: exact {@code http(s)} origins or {@code https://*.example.tld}
   * subdomain patterns (both are CSP source expressions). Bare wildcards, quotes, schemes,
   * and paths fail closed instead of silently widening the policy.
   */
  private static String configuredFrameAncestors() {
    String configured = System.getenv("STUDIO_FRAME_ANCESTORS");
    if (configured == null || configured.trim().isEmpty()) return "'none'";
    List<String> sources = new ArrayList<>();
    for (String raw : configured.split("[, ]+")) {
      String source = raw.trim();
      if (source.isEmpty()) continue;
      String lowered = source.toLowerCase(Locale.ROOT);
      if (source.length() > 200 || lowered.contains("'") || lowered.contains("*")
          && !lowered.contains("://*.") || lowered.contains(";") || lowered.contains(",")) {
        throw new IllegalArgumentException(
            "STUDIO_FRAME_ANCESTORS accepts exact http(s) origins or https://*.host patterns only.");
      }
      String hostPart;
      if (lowered.contains("://*.")) {
        if (!lowered.startsWith("https://*.") && !lowered.startsWith("http://*.")) {
          throw new IllegalArgumentException(
              "STUDIO_FRAME_ANCESTORS wildcard patterns must be http(s)://*.<host>.");
        }
        hostPart = lowered.substring(lowered.indexOf("*.") + 2);
        if (!hostPart.matches("[a-z0-9.-]+\\.[a-z]{2,}") || hostPart.startsWith(".")
            || hostPart.contains("..")) {
          throw new IllegalArgumentException(
              "STUDIO_FRAME_ANCESTORS wildcard patterns must name a registrable domain.");
        }
        sources.add(lowered.substring(0, lowered.indexOf("*.") + 2) + hostPart);
        continue;
      }
      URI origin;
      try {
        origin = URI.create(source);
      } catch (IllegalArgumentException invalid) {
        throw new IllegalArgumentException("STUDIO_FRAME_ANCESTORS contains an invalid origin.");
      }
      String originScheme = origin.getScheme();
      if (origin.getHost() == null || origin.getUserInfo() != null || origin.getQuery() != null
          || origin.getFragment() != null || (origin.getPath() != null && !origin.getPath().isEmpty())
          || origin.getPort() < -1 || origin.getPort() > 65535
          || !("http".equalsIgnoreCase(originScheme) || "https".equalsIgnoreCase(originScheme))) {
        throw new IllegalArgumentException(
            "STUDIO_FRAME_ANCESTORS accepts exact http(s) origins or https://*.host patterns only.");
      }
      sources.add(originScheme.toLowerCase(Locale.ROOT) + "://" + origin.getHost().toLowerCase(Locale.ROOT)
          + (origin.getPort() == -1 ? "" : ":" + origin.getPort()));
    }
    if (sources.isEmpty()) return "'none'";
    return "'self' " + String.join(" ", sources);
  }


  private static void sendJson(HttpExchange exchange, int status, Object value) throws IOException {
    sendRawJson(exchange, status, JsonCodec.stringify(value));
  }

  private static void sendRawJson(HttpExchange exchange, int status, String json) throws IOException {
    byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
    exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
    exchange.getResponseHeaders().set("Cache-Control", "no-store");
    exchange.sendResponseHeaders(status, bytes.length);
    try (OutputStream output = exchange.getResponseBody()) {
      output.write(bytes);
    }
  }

  private static Map<String, Object> mapOf(Object... entries) {
    Map<String, Object> result = new LinkedHashMap<>();
    for (int index = 0; index + 1 < entries.length; index += 2) {
      result.put((String) entries[index], entries[index + 1]);
    }
    return result;
  }

  private static Set<String> setOf(String... values) {
    return Collections.unmodifiableSet(new LinkedHashSet<>(Arrays.asList(values)));
  }

  @Override
  public void close() {
    try {
      server.stop(1);
    } catch (IllegalStateException ignored) {
      // Server may have stopped before the shutdown hook runs.
    }
    executor.shutdown();
    try {
      if (!executor.awaitTermination(2, TimeUnit.SECONDS)) executor.shutdownNow();
    } catch (InterruptedException interrupted) {
      executor.shutdownNow();
      Thread.currentThread().interrupt();
    }
  }

  private static final class ProcessResult {
    final int exitCode;
    final String output;
    ProcessResult(int exitCode, String output) {
      this.exitCode = exitCode;
      this.output = output;
    }
  }

  private static final class ApiFailure extends RuntimeException {
    final int status;
    ApiFailure(int status, String message) {
      super(message);
      this.status = status;
    }
  }

  private static final class ProcessTimeout extends RuntimeException {}
}
