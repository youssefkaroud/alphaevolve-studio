package org.alphaevolve.studio.scores.dto;

import com.fasterxml.jackson.annotation.JsonIgnore;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import org.alphaevolve.studio.scores.domain.PayloadGuard;
import org.alphaevolve.studio.scores.domain.RunKind;
import org.alphaevolve.studio.scores.domain.RunStatus;

@Schema(name = "SidecarServiceRunInput")
public record RunRecordRequest(
    @Pattern(regexp = PayloadGuard.IDEMPOTENCY_REGEX) String idempotencyKey,
    @Pattern(regexp = PayloadGuard.SLUG_REGEX) String serverKey,
    @NotNull RunKind runKind,
    @Pattern(regexp = PayloadGuard.TASK_REGEX) String taskName,
    @NotNull RunStatus status,
    @Min(100) @Max(599) Integer httpStatus,
    @NotNull @Min(0) @Max(86_400_000L) Long durationMs,
    @Min(1) @Max(86_400_000L) Long latencyBudgetMs,
    @Min(1) @Max(100_000) Integer runCount,
    @DecimalMin("0.0") Double spreadMs,
    @Size(max = 500) String limiter,
    @NotNull Boolean workVerified,
    Boolean executionAllowed,
    Boolean candidateCodeExecuted,
    @Min(0) @Max(1_000_000) Integer providerCallsMade,
    Boolean quantumHardwareUsed,
    @Min(0) @Max(100_000) Integer errorCount,
    @Pattern(regexp = PayloadGuard.ERROR_CODE_REGEX) String errorCode,
    @Size(max = 1000) String detail) {

  @JsonIgnore
  @AssertTrue(message = "errorCount must be 0 when run status is ok; use partial or error otherwise")
  public boolean isErrorCountConsistent() {
    return status == null || status != RunStatus.ok || errorCount == null || errorCount == 0;
  }

  @JsonIgnore
  @AssertTrue(message = "errorCode is required when run status is error")
  public boolean isErrorCodePresentForError() {
    return status == null || status != RunStatus.error || (errorCode != null && !errorCode.isBlank());
  }

  @JsonIgnore
  @AssertTrue(message = "workVerified=true is required for an ok run; unverified work is not a pass")
  public boolean isWorkVerifiedForOk() {
    return status == null || status != RunStatus.ok || Boolean.TRUE.equals(workVerified);
  }

  @JsonIgnore
  @AssertTrue(message = "quantumHardwareUsed=true is unsupported: Studio has no QPU execution path")
  public boolean isNoQuantumHardware() {
    return !Boolean.TRUE.equals(quantumHardwareUsed);
  }

  @JsonIgnore
  @AssertTrue(message = "candidateCodeExecuted=true requires executionAllowed=true and workVerified=true")
  public boolean isCandidateExecutionCoherent() {
    return !Boolean.TRUE.equals(candidateCodeExecuted)
        || (Boolean.TRUE.equals(executionAllowed) && Boolean.TRUE.equals(workVerified));
  }

  public RunRecordRequest withIdempotencyKey(String key) {
    return new RunRecordRequest(key, serverKey, runKind, taskName, status, httpStatus, durationMs,
        latencyBudgetMs, runCount, spreadMs, limiter, workVerified, executionAllowed,
        candidateCodeExecuted, providerCallsMade, quantumHardwareUsed, errorCount, errorCode, detail);
  }
}
