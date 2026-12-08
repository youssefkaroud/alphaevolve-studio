package org.alphaevolve.studio.scores.dto;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import org.alphaevolve.studio.scores.domain.PayloadGuard;
import org.alphaevolve.studio.scores.domain.ServerKind;
import org.alphaevolve.studio.scores.domain.ServerStatus;

@Schema(name = "SidecarServerInstanceInput")
public record ServerUpsertRequest(
    @Pattern(regexp = PayloadGuard.SLUG_REGEX) String serverKey,
    @NotNull ServerKind kind,
    @NotBlank @Size(max = 120) String displayName,
    @NotBlank @Size(max = 300) String baseUrl,
    @Size(max = 40) String version,
    ServerStatus status,
    Boolean executionAllowed,
    @Pattern(regexp = PayloadGuard.SHA256_REGEX) String readinessDigest,
    @Size(max = 1000) String notes) {

  public ServerUpsertRequest withServerKey(String pathKey) {
    return new ServerUpsertRequest(pathKey, kind, displayName, baseUrl, version, status,
        executionAllowed, readinessDigest, notes);
  }
}
