package org.alphaevolve.studio.scores.web;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import java.util.List;
import java.util.Map;
import org.alphaevolve.studio.scores.dto.CouncilSessionRequest;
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
@RequestMapping("/api/v1/council/sessions")
@Tag(name = "council sessions", description = "Advisory council session archive; never promotes scores or opens execution gates")
public class CouncilSessionController {
  private final LedgerService ledger;

  public CouncilSessionController(LedgerService ledger) {
    this.ledger = ledger;
  }

  @GetMapping
  @Operation(summary = "List advisory council session metadata (transcript omitted; use GET by id)")
  public List<Map<String, Object>> list(
      @RequestParam(required = false) String taskName,
      @RequestParam(required = false) String limit) {
    return ledger.listCouncilSessions(taskName, QueryGuard.limit(limit));
  }

  @PostMapping
  @Operation(summary = "Archive an advisory session; identical idempotencyKey + content replays, mismatch returns 409")
  public ResponseEntity<Map<String, Object>> record(
      @Parameter(description = "Optional when idempotencyKey is in the body; must match if both are present")
      @RequestHeader(name = "Idempotency-Key", required = false) String headerKey,
      @Valid @RequestBody CouncilSessionRequest request) {
    Map<String, Object> body = ledger.recordCouncilSession(request, QueryGuard.idempotencyHeader(headerKey));
    return ResponseEntity.status(Boolean.TRUE.equals(body.get("idempotentReplay"))
        ? HttpStatus.OK : HttpStatus.CREATED).body(body);
  }

  @GetMapping("/{sessionId}")
  @Operation(summary = "Fetch one advisory council session including its transcript")
  public Map<String, Object> get(@PathVariable String sessionId) {
    return ledger.getCouncilSession(sessionId);
  }
}
