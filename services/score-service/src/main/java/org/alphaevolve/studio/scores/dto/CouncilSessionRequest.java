package org.alphaevolve.studio.scores.dto;

import com.fasterxml.jackson.annotation.JsonIgnore;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import org.alphaevolve.studio.scores.domain.CouncilMode;
import org.alphaevolve.studio.scores.domain.CouncilVerdict;
import org.alphaevolve.studio.scores.domain.PayloadGuard;
import org.alphaevolve.studio.scores.domain.SeatId;

/** Advisory session record. Storing one never changes score trust tiers or readiness gates. */
@Schema(name = "SidecarCouncilSessionInput")
public record CouncilSessionRequest(
    @Pattern(regexp = PayloadGuard.IDEMPOTENCY_REGEX) String idempotencyKey,
    @Pattern(regexp = PayloadGuard.UUID_REGEX) String runId,
    @Pattern(regexp = PayloadGuard.TASK_REGEX) String taskName,
    @NotNull CouncilMode mode,
    @NotNull CouncilVerdict verdict,
    @NotBlank @Pattern(regexp = PayloadGuard.SHA256_REGEX) String taskSha256,
    @NotNull Boolean readinessExecutionAllowed,
    @NotNull @DecimalMin("0.0") @DecimalMax("1.0") Double consensusScore,
    @NotNull @Size(max = 5) List<SeatId> vetoedBy,
    @NotBlank @Size(max = 2000) String summary,
    @NotEmpty Map<String, Object> transcript) {

  @JsonIgnore
  @AssertTrue(message = "vetoedBy must not contain null or duplicate seat ids")
  public boolean isVetoSetValid() {
    return vetoedBy == null
        || (!vetoedBy.contains(null) && new HashSet<>(vetoedBy).size() == vetoedBy.size());
  }

  @JsonIgnore
  @AssertTrue(message = "verdict approve_local is inconsistent with an active seat veto")
  public boolean isVetoConsistentWithVerdict() {
    return verdict != CouncilVerdict.approve_local || vetoedBy == null || vetoedBy.isEmpty();
  }

  public CouncilSessionRequest withIdempotencyKey(String key) {
    return new CouncilSessionRequest(key, runId, taskName, mode, verdict, taskSha256,
        readinessExecutionAllowed, consensusScore, vetoedBy, summary, transcript);
  }
}
