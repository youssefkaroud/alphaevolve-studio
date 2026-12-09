package org.alphaevolve.studio.scores.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.FetchType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.Table;
import java.time.OffsetDateTime;
import org.alphaevolve.studio.scores.domain.MetricDirection;
import org.alphaevolve.studio.scores.domain.SubjectKind;
import org.alphaevolve.studio.scores.domain.TrustTier;

@Entity
@Table(name = "model_scores", indexes = {
    @Index(name = "idx_model_scores_ranking", columnList = "task_name, metric_name, trust_tier, direction"),
    @Index(name = "idx_model_scores_created", columnList = "created_at DESC"),
    @Index(name = "idx_model_scores_subject", columnList = "subject_id, created_at DESC")
})
public class ModelScoreEntity {
  @Id
  @Column(length = 36)
  private String id;

  @Column(name = "idempotency_key", nullable = false, unique = true, length = 128)
  private String idempotencyKey;

  @ManyToOne(fetch = FetchType.LAZY)
  @JoinColumn(name = "run_id")
  private ServiceRunEntity run;

  @Enumerated(EnumType.STRING)
  @Column(name = "subject_kind", nullable = false, length = 16)
  private SubjectKind subjectKind;

  @Column(name = "subject_id", nullable = false, length = 80)
  private String subjectId;

  @Column(name = "task_name", nullable = false, length = 64)
  private String taskName;

  @Column(name = "problem_id", length = 80)
  private String problemId;

  @Column(name = "metric_name", nullable = false, length = 64)
  private String metricName;

  @Column(name = "metric_value", nullable = false)
  private double metricValue;

  @Enumerated(EnumType.STRING)
  @Column(nullable = false, length = 16)
  private MetricDirection direction;

  @Enumerated(EnumType.STRING)
  @Column(name = "trust_tier", nullable = false, length = 32)
  private TrustTier trustTier;

  @Column(name = "exact_reference")
  private Double exactReference;

  @Column(name = "optimality_gap")
  private Double optimalityGap;

  private Long evaluations;

  @Column(name = "sample_count", nullable = false)
  private long sampleCount;

  private Double spread;

  @Column(length = 500)
  private String limiter;

  private Long seed;

  @Column(nullable = false, length = 80)
  private String backend;

  @Column(name = "candidate_sha256", length = 64)
  private String candidateSha256;

  @Column(name = "scorer_sha256", length = 64)
  private String scorerSha256;

  @Column(name = "config_sha256", nullable = false, length = 64)
  private String configSha256;

  @Column(name = "execution_allowed", nullable = false)
  private boolean executionAllowed;

  @Column(name = "candidate_code_executed", nullable = false)
  private boolean candidateCodeExecuted;

  @Column(name = "provider_calls_made", nullable = false)
  private boolean providerCallsMade;

  @Column(name = "quantum_hardware_used", nullable = false)
  private boolean quantumHardwareUsed;

  @Column(nullable = false, length = 1000)
  private String evidence;

  @Column(name = "record_digest", nullable = false, length = 64)
  private String recordDigest;

  @Column(name = "created_at", nullable = false)
  private OffsetDateTime createdAt;

  public String getId() { return id; }
  public void setId(String id) { this.id = id; }
  public String getIdempotencyKey() { return idempotencyKey; }
  public void setIdempotencyKey(String key) { this.idempotencyKey = key; }
  public ServiceRunEntity getRun() { return run; }
  public void setRun(ServiceRunEntity run) { this.run = run; }
  public SubjectKind getSubjectKind() { return subjectKind; }
  public void setSubjectKind(SubjectKind subjectKind) { this.subjectKind = subjectKind; }
  public String getSubjectId() { return subjectId; }
  public void setSubjectId(String subjectId) { this.subjectId = subjectId; }
  public String getTaskName() { return taskName; }
  public void setTaskName(String taskName) { this.taskName = taskName; }
  public String getProblemId() { return problemId; }
  public void setProblemId(String problemId) { this.problemId = problemId; }
  public String getMetricName() { return metricName; }
  public void setMetricName(String metricName) { this.metricName = metricName; }
  public double getMetricValue() { return metricValue; }
  public void setMetricValue(double metricValue) { this.metricValue = metricValue; }
  public MetricDirection getDirection() { return direction; }
  public void setDirection(MetricDirection direction) { this.direction = direction; }
  public TrustTier getTrustTier() { return trustTier; }
  public void setTrustTier(TrustTier trustTier) { this.trustTier = trustTier; }
  public Double getExactReference() { return exactReference; }
  public void setExactReference(Double exactReference) { this.exactReference = exactReference; }
  public Double getOptimalityGap() { return optimalityGap; }
  public void setOptimalityGap(Double optimalityGap) { this.optimalityGap = optimalityGap; }
  public Long getEvaluations() { return evaluations; }
  public void setEvaluations(Long evaluations) { this.evaluations = evaluations; }
  public long getSampleCount() { return sampleCount; }
  public void setSampleCount(long sampleCount) { this.sampleCount = sampleCount; }
  public Double getSpread() { return spread; }
  public void setSpread(Double spread) { this.spread = spread; }
  public String getLimiter() { return limiter; }
  public void setLimiter(String limiter) { this.limiter = limiter; }
  public Long getSeed() { return seed; }
  public void setSeed(Long seed) { this.seed = seed; }
  public String getBackend() { return backend; }
  public void setBackend(String backend) { this.backend = backend; }
  public String getCandidateSha256() { return candidateSha256; }
  public void setCandidateSha256(String hash) { this.candidateSha256 = hash; }
  public String getScorerSha256() { return scorerSha256; }
  public void setScorerSha256(String hash) { this.scorerSha256 = hash; }
  public String getConfigSha256() { return configSha256; }
  public void setConfigSha256(String hash) { this.configSha256 = hash; }
  public boolean isExecutionAllowed() { return executionAllowed; }
  public void setExecutionAllowed(boolean executionAllowed) { this.executionAllowed = executionAllowed; }
  public boolean isCandidateCodeExecuted() { return candidateCodeExecuted; }
  public void setCandidateCodeExecuted(boolean executed) { this.candidateCodeExecuted = executed; }
  public boolean isProviderCallsMade() { return providerCallsMade; }
  public void setProviderCallsMade(boolean made) { this.providerCallsMade = made; }
  public boolean isQuantumHardwareUsed() { return quantumHardwareUsed; }
  public void setQuantumHardwareUsed(boolean used) { this.quantumHardwareUsed = used; }
  public String getEvidence() { return evidence; }
  public void setEvidence(String evidence) { this.evidence = evidence; }
  public String getRecordDigest() { return recordDigest; }
  public void setRecordDigest(String recordDigest) { this.recordDigest = recordDigest; }
  public OffsetDateTime getCreatedAt() { return createdAt; }
  public void setCreatedAt(OffsetDateTime createdAt) { this.createdAt = createdAt; }
}
