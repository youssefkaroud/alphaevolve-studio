package org.alphaevolve.studio.scores.web;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import java.util.List;
import java.util.Map;
import org.alphaevolve.studio.scores.domain.TrustTier;
import org.alphaevolve.studio.scores.dto.ScoreRecordRequest;
import org.alphaevolve.studio.scores.service.LedgerService;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/scores")
@Tag(name = "scores", description = "Provenance-bound model/solver scores isolated by trust tier")
public class ScoreController {
  private final LedgerService ledger;

  public ScoreController(LedgerService ledger) {
    this.ledger = ledger;
  }

  @GetMapping
  @Operation(summary = "List recent score observations (newest first)")
  public List<Map<String, Object>> list(
      @RequestParam(required = false) String limit,
      @RequestParam(required = false) String taskName,
      @RequestParam(required = false) String metricName,
      @RequestParam(required = false) TrustTier trustTier,
      @RequestParam(required = false) String subjectId) {
    return ledger.listScores(QueryGuard.limit(limit), taskName, metricName, trustTier, subjectId);
  }

  @PostMapping
  @Operation(summary = "Record a provenance-bound score; identical idempotencyKey + content replays, mismatch returns 409")
  public ResponseEntity<Map<String, Object>> record(
      @Parameter(description = "Optional when idempotencyKey is in the body; must match if both are present")
      @RequestHeader(name = "Idempotency-Key", required = false) String headerKey,
      @Valid @RequestBody ScoreRecordRequest request) {
    Map<String, Object> body = ledger.recordScore(request, QueryGuard.idempotencyHeader(headerKey));
    return ResponseEntity.status(Boolean.TRUE.equals(body.get("idempotentReplay"))
        ? HttpStatus.OK : HttpStatus.CREATED).body(body);
  }

  @GetMapping("/rankings")
  @Operation(summary = "Rank within (taskName, metricName, trustTier); advisory/untrusted tiers are listed as excluded")
  public Map<String, Object> rankings(
      @RequestParam String taskName,
      @RequestParam(defaultValue = "objective") String metricName,
      @RequestParam(required = false) TrustTier trustTier,
      @RequestParam(required = false) String limit) {
    return ledger.rankScores(taskName, metricName, trustTier, QueryGuard.limit(limit));
  }

  @GetMapping("/summary")
  @Operation(summary = "Count scores by trust tier and subject kind, optionally scoped to taskName")
  public Map<String, Object> summary(@RequestParam(required = false) String taskName) {
    return ledger.scoreSummary(taskName);
  }

  @GetMapping("/{scoreId}")
  @Operation(summary = "Fetch one score observation by UUID")
  public Map<String, Object> get(@PathVariable String scoreId) {
    return ledger.getScore(scoreId);
  }
}
