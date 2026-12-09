package org.alphaevolve.studio.scores.dto;

import com.fasterxml.jackson.annotation.JsonIgnore;
import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import org.alphaevolve.studio.scores.domain.MetricDirection;
import org.alphaevolve.studio.scores.domain.PayloadGuard;
import org.alphaevolve.studio.scores.domain.SubjectKind;
import org.alphaevolve.studio.scores.domain.TrustTier;

@Schema(name = "SidecarModelScoreInput")
public record ScoreRecordRequest(
    @Pattern(regexp = PayloadGuard.IDEMPOTENCY_REGEX) String idempotencyKey,
    @Pattern(regexp = PayloadGuard.UUID_REGEX) String runId,
    @NotNull SubjectKind subjectKind,
    @NotBlank @Pattern(regexp = PayloadGuard.SLUG_REGEX) String subjectId,
    @NotBlank @Pattern(regexp = PayloadGuard.TASK_REGEX) String taskName,
    @Pattern(regexp = PayloadGuard.SLUG_REGEX) String problemId,
    @NotBlank @Pattern(regexp = PayloadGuard.METRIC_REGEX) String metricName,
    @NotNull @DecimalMin("-1.0e+150") @DecimalMax("1.0e+150") Double metricValue,
    @NotNull MetricDirection direction,
    @NotNull TrustTier trustTier,
    @DecimalMin("-1.0e+150") @DecimalMax("1.0e+150") Double exactReference,
    @Min(0) @Max(1_000_000_000_000L) Long evaluations,
    @Min(1) @Max(1_000_000_000_000L) Long sampleCount,
    @DecimalMin("0.0") Double spread,
    @Size(max = 500) String limiter,
    Long seed,
    @NotBlank @Size(max = 80) String backend,
    @Pattern(regexp = PayloadGuard.SHA256_REGEX) String candidateSha256,
    @Pattern(regexp = PayloadGuard.SHA256_REGEX) String scorerSha256,
    @NotBlank @Pattern(regexp = PayloadGuard.SHA256_REGEX) String configSha256,
    Boolean executionAllowed,
    Boolean candidateCodeExecuted,
    Boolean providerCallsMade,
    Boolean quantumHardwareUsed,
    @NotBlank @Size(max = 1000) String evidence) {

  @JsonIgnore
  @AssertTrue(message = "candidateSha256 is required when subjectKind is candidate")
  public boolean isCandidateHashPresent() {
    return subjectKind != SubjectKind.candidate || candidateSha256 != null;
  }

  @JsonIgnore
  @AssertTrue(message = "scorerSha256 is required for trusted_rescore")
  public boolean isScorerHashPresent() {
    return trustTier == null || !trustTier.requiresScorerHash() || scorerSha256 != null;
  }

  @JsonIgnore
  @AssertTrue(message = "This trustTier cannot record executed candidate code")
  public boolean isCandidateExecutionAllowedByTier() {
    return !Boolean.TRUE.equals(candidateCodeExecuted)
        || (trustTier != null && trustTier.allowsCandidateExecution());
  }

  @JsonIgnore
  @AssertTrue(message = "candidateCodeExecuted=true requires executionAllowed=true")
  public boolean isExecutionGatePresentForCandidate() {
    return !Boolean.TRUE.equals(candidateCodeExecuted) || Boolean.TRUE.equals(executionAllowed);
  }

  @JsonIgnore
  @AssertTrue(message = "quantumHardwareUsed=true is unsupported: Studio has no QPU execution path")
  public boolean isNoQuantumHardware() {
    return !Boolean.TRUE.equals(quantumHardwareUsed);
  }

  public ScoreRecordRequest withIdempotencyKey(String key) {
    return new ScoreRecordRequest(key, runId, subjectKind, subjectId, taskName, problemId, metricName,
        metricValue, direction, trustTier, exactReference, evaluations, sampleCount, spread, limiter,
        seed, backend, candidateSha256, scorerSha256, configSha256, executionAllowed,
        candidateCodeExecuted, providerCallsMade, quantumHardwareUsed, evidence);
  }
}
