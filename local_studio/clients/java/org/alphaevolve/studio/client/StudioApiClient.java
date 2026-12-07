package org.alphaevolve.studio.client;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.Objects;

/** JDK-only client for the local Studio REST API; it has no API-key parameter. */
public final class StudioApiClient {
  private final URI baseUri;
  private final HttpClient http;

  public StudioApiClient(URI baseUri) {
    this.baseUri = Objects.requireNonNull(baseUri, "baseUri");
    String scheme = baseUri.getScheme();
    if (!("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme))) {
      throw new IllegalArgumentException("The Studio API base URI must use HTTP or HTTPS.");
    }
    this.http = HttpClient.newBuilder()
        .connectTimeout(Duration.ofSeconds(5))
        .followRedirects(HttpClient.Redirect.NEVER)
        .build();
  }

  public ApiResponse status() throws IOException, InterruptedException {
    return get("/status");
  }

  public ApiResponse readiness() throws IOException, InterruptedException {
    return get("/readiness");
  }

  public ApiResponse catalog() throws IOException, InterruptedException {
    return get("/catalog");
  }

  public ApiResponse previewRequest(String jsonBody) throws IOException, InterruptedException {
    return post("/requests/preview", jsonBody);
  }

  public ApiResponse createTask(String jsonBody) throws IOException, InterruptedException {
    return post("/tasks", jsonBody);
  }

  public ApiResponse validateTask(String jsonBody) throws IOException, InterruptedException {
    return post("/tasks/validate", jsonBody);
  }

  /** Returns HTTP 423 while candidate execution readiness gates are closed. */
  public ApiResponse submitEvaluation(String jsonBody) throws IOException, InterruptedException {
    return post("/evaluations", jsonBody);
  }

  private ApiResponse get(String path) throws IOException, InterruptedException {
    HttpRequest request = HttpRequest.newBuilder(endpoint(path))
        .timeout(Duration.ofSeconds(25))
        .header("Accept", "application/json")
        .GET()
        .build();
    return send(request);
  }

  private ApiResponse post(String path, String jsonBody) throws IOException, InterruptedException {
    Objects.requireNonNull(jsonBody, "jsonBody");
    HttpRequest request = HttpRequest.newBuilder(endpoint(path))
        .timeout(Duration.ofSeconds(25))
        .header("Accept", "application/json")
        .header("Content-Type", "application/json; charset=utf-8")
        .POST(HttpRequest.BodyPublishers.ofString(jsonBody))
        .build();
    return send(request);
  }

  private URI endpoint(String path) {
    String base = baseUri.toString();
    while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
    return URI.create(base + "/api/v1" + path);
  }

  private ApiResponse send(HttpRequest request) throws IOException, InterruptedException {
    HttpResponse<String> response = http.send(request, HttpResponse.BodyHandlers.ofString());
    return new ApiResponse(response.statusCode(), response.body());
  }

  public static final class ApiResponse {
    private final int statusCode;
    private final String body;

    ApiResponse(int statusCode, String body) {
      this.statusCode = statusCode;
      this.body = body;
    }

    public int statusCode() {
      return statusCode;
    }

    public String body() {
      return body;
    }

    public boolean isSuccessful() {
      return statusCode >= 200 && statusCode < 300;
    }

    @Override
    public String toString() {
      return "HTTP " + statusCode + "\n" + body;
    }
  }
}
