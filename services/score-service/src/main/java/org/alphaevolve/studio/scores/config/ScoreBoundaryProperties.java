package org.alphaevolve.studio.scores.config;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

/** Fail-closed execution/trust policy for the score sidecar. */
@Validated
@ConfigurationProperties(prefix = "studio.scores")
public class ScoreBoundaryProperties {
  public enum Boundary {
    LOCAL,
    TRUSTED
  }

  private Boundary boundary = Boundary.LOCAL;
  private boolean trustedScorerReady = false;
  private boolean isolationIntegrationPassed = false;

  @Min(1024)
  @Max(10_000_000)
  private int maxBodyBytes = 1_500_000;

  @Min(1024)
  @Max(1_000_000)
  private int maxTranscriptBytes = 240_000;

  public Boundary getBoundary() {
    return boundary;
  }

  public void setBoundary(Boundary boundary) {
    this.boundary = boundary;
  }

  public boolean isTrustedScorerReady() {
    return trustedScorerReady;
  }

  public void setTrustedScorerReady(boolean trustedScorerReady) {
    this.trustedScorerReady = trustedScorerReady;
  }

  public boolean isIsolationIntegrationPassed() {
    return isolationIntegrationPassed;
  }

  public void setIsolationIntegrationPassed(boolean isolationIntegrationPassed) {
    this.isolationIntegrationPassed = isolationIntegrationPassed;
  }

  public int getMaxBodyBytes() {
    return maxBodyBytes;
  }

  public void setMaxBodyBytes(int maxBodyBytes) {
    this.maxBodyBytes = maxBodyBytes;
  }

  public int getMaxTranscriptBytes() {
    return maxTranscriptBytes;
  }

  public void setMaxTranscriptBytes(int maxTranscriptBytes) {
    this.maxTranscriptBytes = maxTranscriptBytes;
  }

  public boolean isLocalBoundary() {
    return boundary != Boundary.TRUSTED;
  }

  /** Missing readiness evidence is never treated as approval. */
  public boolean effectiveExecutionAllowed() {
    return boundary == Boundary.TRUSTED && trustedScorerReady && isolationIntegrationPassed;
  }
}
