package org.alphaevolve.studio.scores.web;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import org.alphaevolve.studio.scores.config.ScoreBoundaryProperties;
import org.alphaevolve.studio.scores.service.LedgerService;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1")
@Tag(name = "health & ledger", description = "Live DB readiness, fail-closed boundary state, and observed run health")
public class HealthController {
  private final LedgerService ledger;
  private final ScoreBoundaryProperties boundary;
  private final JdbcTemplate jdbc;

  public HealthController(LedgerService ledger, ScoreBoundaryProperties boundary, JdbcTemplate jdbc) {
    this.ledger = ledger;
    this.boundary = boundary;
    this.jdbc = jdbc;
  }

  @GetMapping("/health")
  @Operation(summary = "Liveness/readiness: verifies a live SELECT 1 against the migrated database")
  public Map<String, Object> health() {
    jdbc.queryForObject("SELECT 1", Integer.class);
    Map<String, Object> body = new LinkedHashMap<>();
    body.put("status", "ok");
    body.put("database", "reachable");
    body.put("schemaManagedBy", "flyway + hibernate validate");
    body.put("checkedAt", OffsetDateTime.now(ZoneOffset.UTC).toString());
    body.put("boundary", Map.of(
        "mode", boundary.getBoundary().name().toLowerCase(Locale.ROOT),
        "localBoundary", boundary.isLocalBoundary(),
        "trustedScorerReady", boundary.isTrustedScorerReady(),
        "isolationIntegrationPassed", boundary.isIsolationIntegrationPassed(),
        "executionAllowed", boundary.effectiveExecutionAllowed()));
    body.put("counts", ledger.stats().get("counts"));
    return body;
  }

  @GetMapping("/health/summary")
  @Operation(summary = "Observed run-health rollup (counts, error rate, work verification, min/mean/max ms, budget)")
  public Map<String, Object> summary(@RequestParam(required = false) String serverKey) {
    return ledger.healthSummary(serverKey);
  }

  @GetMapping("/ledger")
  @Operation(summary = "Ledger counts, trust-tier policy, and fail-closed boundary metadata")
  public Map<String, Object> ledgerStats() {
    return ledger.stats();
  }
}
