package org.alphaevolve.studio.scores.web;

import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import java.util.List;
import java.util.Map;
import org.alphaevolve.studio.scores.dto.ServerUpsertRequest;
import org.alphaevolve.studio.scores.service.LedgerService;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/servers")
@Tag(name = "servers", description = "Observed Studio servers/runners (loopback http or https; no credentials stored)")
public class ServerController {
  private final LedgerService ledger;

  public ServerController(LedgerService ledger) {
    this.ledger = ledger;
  }

  @GetMapping
  @Operation(summary = "List registered server instances")
  public List<Map<String, Object>> list() {
    return ledger.listServers();
  }

  @PostMapping
  @Operation(summary = "Register or update a server instance (keyed by serverKey)")
  public ResponseEntity<Map<String, Object>> upsert(@Valid @RequestBody ServerUpsertRequest request) {
    Map<String, Object> body = ledger.upsertServer(request, null);
    return ResponseEntity.status(Boolean.TRUE.equals(body.get("created"))
        ? HttpStatus.CREATED : HttpStatus.OK).body(body);
  }

  @PutMapping("/{serverKey}")
  @Operation(summary = "Idempotently upsert a server instance at its path key")
  public ResponseEntity<Map<String, Object>> upsertAt(
      @PathVariable String serverKey, @Valid @RequestBody ServerUpsertRequest request) {
    Map<String, Object> body = ledger.upsertServer(request, serverKey);
    return ResponseEntity.status(Boolean.TRUE.equals(body.get("created"))
        ? HttpStatus.CREATED : HttpStatus.OK).body(body);
  }

  @GetMapping("/{serverKey}")
  @Operation(summary = "Server instance with recent runs and observed health rollup")
  public Map<String, Object> get(@PathVariable String serverKey) {
    return ledger.getServer(serverKey);
  }
}
