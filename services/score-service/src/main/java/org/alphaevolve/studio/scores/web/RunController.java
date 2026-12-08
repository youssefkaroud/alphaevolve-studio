package org.alphaevolve.studio.scores.web;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import java.util.List;
import java.util.Map;
import org.alphaevolve.studio.scores.domain.RunKind;
import org.alphaevolve.studio.scores.domain.RunStatus;
import org.alphaevolve.studio.scores.dto.RunRecordRequest;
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
@RequestMapping("/api/v1/runs")
@Tag(name = "runs", description = "Idempotent service run observations with latency budget, limiter, and work verification")
public class RunController {
  private final LedgerService ledger;

  public RunController(LedgerService ledger) {
    this.ledger = ledger;
  }

  @GetMapping
  @Operation(summary = "List recent runs (newest first)")
  public List<Map<String, Object>> list(
      @RequestParam(required = false) String limit,
      @RequestParam(required = false) String serverKey,
      @RequestParam(required = false) RunKind runKind,
      @RequestParam(required = false) String taskName,
      @RequestParam(required = false) RunStatus status) {
    return ledger.listRuns(QueryGuard.limit(limit), serverKey, runKind, taskName, status);
  }

  @PostMapping
  @Operation(summary = "Record a run observation; identical idempotencyKey + content replays, mismatch returns 409")
  public ResponseEntity<Map<String, Object>> record(
      @Parameter(description = "Optional when idempotencyKey is in the body; must match if both are present")
      @RequestHeader(name = "Idempotency-Key", required = false) String headerKey,
      @Valid @RequestBody RunRecordRequest request) {
    Map<String, Object> body = ledger.recordRun(request, QueryGuard.idempotencyHeader(headerKey));
    return ResponseEntity.status(Boolean.TRUE.equals(body.get("idempotentReplay"))
        ? HttpStatus.OK : HttpStatus.CREATED).body(body);
  }

  @GetMapping("/{runId}")
  @Operation(summary = "Fetch one run observation by UUID")
  public Map<String, Object> get(@PathVariable String runId) {
    return ledger.getRun(runId);
  }
}
