package org.alphaevolve.studio.scores.config;

import io.swagger.v3.oas.models.Components;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.media.Content;
import io.swagger.v3.oas.models.media.MediaType;
import io.swagger.v3.oas.models.media.ObjectSchema;
import io.swagger.v3.oas.models.media.Schema;
import io.swagger.v3.oas.models.media.StringSchema;
import io.swagger.v3.oas.models.responses.ApiResponse;
import java.util.LinkedHashSet;
import java.util.List;
import org.springdoc.core.customizers.OpenApiCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class OpenApiConfig {
  @Bean
  OpenAPI studioScoreOpenApi() {
    return new OpenAPI()
        .info(new Info()
            .title("AlphaEvolve Studio Score Service")
            .version("1.0.0-dev")
            .description("""
                Spring Boot sidecar for provenance-bound Studio observations: server instances,
                service runs, trust-tiered model/solver scores, run-health rollups, and advisory
                council session archives.

                - **Not a benchmark runner:** this service never executes candidate code, calls model
                  providers, or touches a QPU. It stores observations with config/scorer/candidate hashes.
                - **Trust-tier isolation:** `exact_classical` and `trusted_rescore` are verified;
                  `local_simulator` and `classical_heuristic` are rankable diagnostics;
                  `advisory_council` and `untrusted_candidate_claim` are quarantined from rankings.
                - **Idempotency:** `POST /runs`, `POST /scores`, and `POST /council/sessions` accept
                  `idempotencyKey` in the body and/or the `Idempotency-Key` header (matching if both).
                  Identical replay returns `200` with `idempotentReplay: true`; changed content returns `409`.
                - **Fail-closed boundary:** default `local` mode refuses `executionAllowed`, executed
                  candidate code, provider calls, and `trusted_rescore`. Even `trusted` mode requires both
                  `trustedScorerReady` and `isolationIntegrationPassed`.
                - **No credentials over the API:** `Authorization`, `Proxy-Authorization`, `X-Api-Key`,
                  and `X-Goog-Api-Key` headers are refused; secrets belong only in server-side env config.
                """));
  }

  @Bean
  OpenApiCustomizer standardErrorResponses() {
    return openApi -> {
      // Register on springdoc's final OpenAPI instance after controller schema calculation.
      Components components = openApi.getComponents();
      if (components == null) {
        components = new Components();
        openApi.setComponents(components);
      }
      components.addSchemas("ApiError", new ObjectSchema()
          .addProperty("error", new StringSchema()
              .description("Safe human-readable explanation; never echoes secrets"))
          .addProperty("code", new StringSchema()
              .description("Stable machine code, e.g. invalid_request, credential_rejected, idempotency_conflict, "
                  + "domain_invariant_violation, unknown_reference, not_found, payload_too_large"))
          .addRequiredItem("error").addRequiredItem("code"));
      components.addResponses("BadRequest",
          errorResponse("Malformed input, unknown query parameter, or bad enum."));
      components.addResponses("CredentialRejected",
          errorResponse("Credential header, secret field, or token-like text rejected."));
      components.addResponses("NotFound",
          errorResponse("Requested resource was not found."));
      components.addResponses("IdempotencyConflict",
          errorResponse("idempotencyKey reused with different content."));
      components.addResponses("PayloadTooLarge",
          errorResponse("Body, JSON parser limit, or transcript size limit exceeded."));
      components.addResponses("DomainInvariant",
          errorResponse("Domain invariant, fail-closed boundary, or unknown FK reference."));
      components.addResponses("InternalError",
          errorResponse("Unexpected server or persistence failure (no stack trace returned)."));

      if (openApi.getPaths() == null) return;
      openApi.getPaths().values().forEach(pathItem -> pathItem.readOperations().forEach(operation -> {
        var responses = operation.getResponses();
        var codes = new LinkedHashSet<>(List.of("500"));
        if (operation.getParameters() != null && !operation.getParameters().isEmpty()) codes.add("400");
        if (operation.getRequestBody() != null) {
          codes.add("400");
          codes.add("413");
          codes.add("422");
        }
        if (operation.getOperationId() != null && operation.getOperationId().startsWith("record")) codes.add("409");
        if (operation.getParameters() != null && operation.getParameters().stream()
            .anyMatch(p -> "path".equals(p.getIn()))) {
          codes.add("404");
        }
        for (String code : codes) {
          responses.putIfAbsent(code, switch (code) {
            case "400" -> ref("BadRequest");
            case "409" -> ref("IdempotencyConflict");
            case "413" -> ref("PayloadTooLarge");
            case "422" -> ref("DomainInvariant");
            case "404" -> ref("NotFound");
            default -> ref("InternalError");
          });
        }
      }));
    };
  }

  private static ApiResponse errorResponse(String description) {
    return new ApiResponse().description(description).content(new Content().addMediaType(
        org.springframework.http.MediaType.APPLICATION_JSON_VALUE,
        new MediaType().schema(new Schema<>().$ref("#/components/schemas/ApiError"))));
  }

  private static ApiResponse ref(String name) {
    return new ApiResponse().$ref("#/components/responses/" + name);
  }
}
