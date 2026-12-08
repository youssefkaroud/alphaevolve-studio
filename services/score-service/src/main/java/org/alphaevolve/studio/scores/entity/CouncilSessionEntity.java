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
import org.alphaevolve.studio.scores.domain.CouncilMode;
import org.alphaevolve.studio.scores.domain.CouncilVerdict;

@Entity
@Table(name = "council_sessions", indexes = {
    @Index(name = "idx_council_sessions_task_created", columnList = "task_name, created_at DESC"),
    @Index(name = "idx_council_sessions_created", columnList = "created_at DESC")
})
public class CouncilSessionEntity {
  @Id
  @Column(length = 36)
  private String id;

  @Column(name = "idempotency_key", nullable = false, unique = true, length = 128)
  private String idempotencyKey;

  @ManyToOne(fetch = FetchType.LAZY)
  @JoinColumn(name = "run_id")
  private ServiceRunEntity run;

  @Column(name = "task_name", length = 64)
  private String taskName;

  @Enumerated(EnumType.STRING)
  @Column(nullable = false, length = 32)
  private CouncilMode mode;

  @Enumerated(EnumType.STRING)
  @Column(nullable = false, length = 16)
  private CouncilVerdict verdict;

  @Column(name = "task_sha256", nullable = false, length = 64)
  private String taskSha256;

  @Column(name = "readiness_execution_allowed", nullable = false)
  private boolean readinessExecutionAllowed;

  @Column(name = "consensus_score", nullable = false)
  private double consensusScore;

  @Column(name = "vetoed_by_json", nullable = false, length = 500)
  private String vetoedByJson;

  @Column(nullable = false, length = 2000)
  private String summary;

  @Column(name = "transcript_json", nullable = false, length = 240_000)
  private String transcriptJson;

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
  public String getTaskName() { return taskName; }
  public void setTaskName(String taskName) { this.taskName = taskName; }
  public CouncilMode getMode() { return mode; }
  public void setMode(CouncilMode mode) { this.mode = mode; }
  public CouncilVerdict getVerdict() { return verdict; }
  public void setVerdict(CouncilVerdict verdict) { this.verdict = verdict; }
  public String getTaskSha256() { return taskSha256; }
  public void setTaskSha256(String hash) { this.taskSha256 = hash; }
  public boolean isReadinessExecutionAllowed() { return readinessExecutionAllowed; }
  public void setReadinessExecutionAllowed(boolean allowed) { this.readinessExecutionAllowed = allowed; }
  public double getConsensusScore() { return consensusScore; }
  public void setConsensusScore(double consensusScore) { this.consensusScore = consensusScore; }
  public String getVetoedByJson() { return vetoedByJson; }
  public void setVetoedByJson(String json) { this.vetoedByJson = json; }
  public String getSummary() { return summary; }
  public void setSummary(String summary) { this.summary = summary; }
  public String getTranscriptJson() { return transcriptJson; }
  public void setTranscriptJson(String json) { this.transcriptJson = json; }
  public String getRecordDigest() { return recordDigest; }
  public void setRecordDigest(String recordDigest) { this.recordDigest = recordDigest; }
  public OffsetDateTime getCreatedAt() { return createdAt; }
  public void setCreatedAt(OffsetDateTime createdAt) { this.createdAt = createdAt; }
}
