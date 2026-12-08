package org.alphaevolve.studio.scores.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.OffsetDateTime;
import org.alphaevolve.studio.scores.domain.ServerKind;
import org.alphaevolve.studio.scores.domain.ServerStatus;

@Entity
@Table(name = "server_instances")
public class ServerInstanceEntity {
  @Id
  @Column(length = 36)
  private String id;

  @Column(name = "server_key", nullable = false, unique = true, length = 80)
  private String serverKey;

  @Enumerated(EnumType.STRING)
  @Column(nullable = false, length = 32)
  private ServerKind kind;

  @Column(name = "display_name", nullable = false, length = 120)
  private String displayName;

  @Column(name = "base_url", nullable = false, length = 300)
  private String baseUrl;

  @Column(length = 40)
  private String version;

  @Enumerated(EnumType.STRING)
  @Column(nullable = false, length = 16)
  private ServerStatus status;

  @Column(name = "execution_allowed", nullable = false)
  private boolean executionAllowed;

  @Column(name = "readiness_digest", length = 64)
  private String readinessDigest;

  @Column(length = 1000)
  private String notes;

  @Column(name = "created_at", nullable = false)
  private OffsetDateTime createdAt;

  @Column(name = "updated_at", nullable = false)
  private OffsetDateTime updatedAt;

  @Column(name = "last_seen_at", nullable = false)
  private OffsetDateTime lastSeenAt;

  public String getId() { return id; }
  public void setId(String id) { this.id = id; }
  public String getServerKey() { return serverKey; }
  public void setServerKey(String serverKey) { this.serverKey = serverKey; }
  public ServerKind getKind() { return kind; }
  public void setKind(ServerKind kind) { this.kind = kind; }
  public String getDisplayName() { return displayName; }
  public void setDisplayName(String displayName) { this.displayName = displayName; }
  public String getBaseUrl() { return baseUrl; }
  public void setBaseUrl(String baseUrl) { this.baseUrl = baseUrl; }
  public String getVersion() { return version; }
  public void setVersion(String version) { this.version = version; }
  public ServerStatus getStatus() { return status; }
  public void setStatus(ServerStatus status) { this.status = status; }
  public boolean isExecutionAllowed() { return executionAllowed; }
  public void setExecutionAllowed(boolean executionAllowed) { this.executionAllowed = executionAllowed; }
  public String getReadinessDigest() { return readinessDigest; }
  public void setReadinessDigest(String readinessDigest) { this.readinessDigest = readinessDigest; }
  public String getNotes() { return notes; }
  public void setNotes(String notes) { this.notes = notes; }
  public OffsetDateTime getCreatedAt() { return createdAt; }
  public void setCreatedAt(OffsetDateTime createdAt) { this.createdAt = createdAt; }
  public OffsetDateTime getUpdatedAt() { return updatedAt; }
  public void setUpdatedAt(OffsetDateTime updatedAt) { this.updatedAt = updatedAt; }
  public OffsetDateTime getLastSeenAt() { return lastSeenAt; }
  public void setLastSeenAt(OffsetDateTime lastSeenAt) { this.lastSeenAt = lastSeenAt; }
}
