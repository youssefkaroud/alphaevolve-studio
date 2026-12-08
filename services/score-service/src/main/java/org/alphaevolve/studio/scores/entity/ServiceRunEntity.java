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
import org.alphaevolve.studio.scores.domain.RunKind;
import org.alphaevolve.studio.scores.domain.RunStatus;

@Entity
@Table(name = "service_runs", indexes = {
    @Index(name = "idx_service_runs_server_created", columnList = "server_id, created_at DESC"),
    @Index(name = "idx_service_runs_kind_created", columnList = "run_kind, created_at DESC"),
    @Index(name = "idx_service_runs_task_created", columnList = "task_name, created_at DESC")
})
public class ServiceRunEntity {
  @Id
  @Column(length = 36)
  private String id;

  @Column(name = "idempotency_key", nullable = false, unique = true, length = 128)
  private String idempotencyKey;

  @ManyToOne(fetch = FetchType.LAZY)
  @JoinColumn(name = "server_id")
  private ServerInstanceEntity server;

  @Enumerated(EnumType.STRING)
  @Column(name = "run_kind", nullable = false, length = 32)
  private RunKind runKind;

  @Column(name = "task_name", length = 64)
  private String taskName;

  @Enumerated(EnumType.STRING)
  @Column(nullable = false, length = 16)
  private RunStatus status;

  @Column(name = "http_status")
  private Integer httpStatus;

  @Column(name = "duration_ms", nullable = false)
  private long durationMs;

  @Column(name = "latency_budget_ms")
  private Long latencyBudgetMs;

  @Column(name = "within_budget")
  private Boolean withinBudget;

  @Column(name = "run_count", nullable = false)
  private int runCount;

  @Column(name = "spread_ms")
  private Double spreadMs;

  @Column(length = 500)
  private String limiter;

  @Column(name = "work_verified", nullable = false)
  private boolean workVerified;

  @Column(name = "execution_allowed", nullable = false)
  private boolean executionAllowed;

  @Column(name = "candidate_code_executed", nullable = false)
  private boolean candidateCodeExecuted;

  @Column(name = "provider_calls_made", nullable = false)
  private int providerCallsMade;

  @Column(name = "quantum_hardware_used", nullable = false)
  private boolean quantumHardwareUsed;

  @Column(name = "error_count", nullable = false)
  private int errorCount;

  @Column(name = "error_code", length = 64)
  private String errorCode;

  @Column(length = 1000)
  private String detail;

  @Column(name = "record_digest", nullable = false, length = 64)
  private String recordDigest;

  @Column(name = "created_at", nullable = false)
  private OffsetDateTime createdAt;

  public String getId() { return id; }
  public void setId(String id) { this.id = id; }
  public String getIdempotencyKey() { return idempotencyKey; }
  public void setIdempotencyKey(String key) { this.idempotencyKey = key; }
  public ServerInstanceEntity getServer() { return server; }
  public void setServer(ServerInstanceEntity server) { this.server = server; }
  public RunKind getRunKind() { return runKind; }
  public void setRunKind(RunKind runKind) { this.runKind = runKind; }
  public String getTaskName() { return taskName; }
  public void setTaskName(String taskName) { this.taskName = taskName; }
  public RunStatus getStatus() { return status; }
  public void setStatus(RunStatus status) { this.status = status; }
  public Integer getHttpStatus() { return httpStatus; }
  public void setHttpStatus(Integer httpStatus) { this.httpStatus = httpStatus; }
  public long getDurationMs() { return durationMs; }
  public void setDurationMs(long durationMs) { this.durationMs = durationMs; }
  public Long getLatencyBudgetMs() { return latencyBudgetMs; }
  public void setLatencyBudgetMs(Long budget) { this.latencyBudgetMs = budget; }
  public Boolean getWithinBudget() { return withinBudget; }
  public void setWithinBudget(Boolean withinBudget) { this.withinBudget = withinBudget; }
  public int getRunCount() { return runCount; }
  public void setRunCount(int runCount) { this.runCount = runCount; }
  public Double getSpreadMs() { return spreadMs; }
  public void setSpreadMs(Double spreadMs) { this.spreadMs = spreadMs; }
  public String getLimiter() { return limiter; }
  public void setLimiter(String limiter) { this.limiter = limiter; }
  public boolean isWorkVerified() { return workVerified; }
  public void setWorkVerified(boolean workVerified) { this.workVerified = workVerified; }
  public boolean isExecutionAllowed() { return executionAllowed; }
  public void setExecutionAllowed(boolean executionAllowed) { this.executionAllowed = executionAllowed; }
  public boolean isCandidateCodeExecuted() { return candidateCodeExecuted; }
  public void setCandidateCodeExecuted(boolean executed) { this.candidateCodeExecuted = executed; }
  public int getProviderCallsMade() { return providerCallsMade; }
  public void setProviderCallsMade(int providerCallsMade) { this.providerCallsMade = providerCallsMade; }
  public boolean isQuantumHardwareUsed() { return quantumHardwareUsed; }
  public void setQuantumHardwareUsed(boolean used) { this.quantumHardwareUsed = used; }
  public int getErrorCount() { return errorCount; }
  public void setErrorCount(int errorCount) { this.errorCount = errorCount; }
  public String getErrorCode() { return errorCode; }
  public void setErrorCode(String errorCode) { this.errorCode = errorCode; }
  public String getDetail() { return detail; }
  public void setDetail(String detail) { this.detail = detail; }
  public String getRecordDigest() { return recordDigest; }
  public void setRecordDigest(String recordDigest) { this.recordDigest = recordDigest; }
  public OffsetDateTime getCreatedAt() { return createdAt; }
  public void setCreatedAt(OffsetDateTime createdAt) { this.createdAt = createdAt; }
}
