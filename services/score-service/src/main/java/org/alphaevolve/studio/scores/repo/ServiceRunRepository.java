package org.alphaevolve.studio.scores.repo;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;
import org.alphaevolve.studio.scores.entity.ServiceRunEntity;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.domain.Specification;
import org.springframework.data.jpa.repository.EntityGraph;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.JpaSpecificationExecutor;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface ServiceRunRepository
    extends JpaRepository<ServiceRunEntity, String>, JpaSpecificationExecutor<ServiceRunEntity> {

  Optional<ServiceRunEntity> findByIdempotencyKey(String idempotencyKey);

  @Override
  @EntityGraph(attributePaths = "server")
  Page<ServiceRunEntity> findAll(Specification<ServiceRunEntity> spec, Pageable pageable);

  @EntityGraph(attributePaths = "server")
  List<ServiceRunEntity> findTop50ByServerServerKeyOrderByCreatedAtDescIdDesc(String serverKey);

  interface RunAggregate {
    long getRuns();
    long getOk();
    long getBlocked();
    long getError();
    long getPartial();
    long getErrorEvents();
    long getVerifiedRuns();
    long getWithinBudget();
    long getOverBudget();
    Long getMinMs();
    Double getAvgMs();
    Long getMaxMs();
    OffsetDateTime getLastRunAt();
  }

  interface KindAggregate {
    org.alphaevolve.studio.scores.domain.RunKind getRunKind();
    org.alphaevolve.studio.scores.domain.RunStatus getStatus();
    long getCount();
    Double getMeanDurationMs();
  }

  @Query("SELECT COUNT(r) AS runs, "
      + "COALESCE(SUM(CASE WHEN r.status = org.alphaevolve.studio.scores.domain.RunStatus.ok THEN 1L ELSE 0L END), 0L) AS ok, "
      + "COALESCE(SUM(CASE WHEN r.status = org.alphaevolve.studio.scores.domain.RunStatus.blocked THEN 1L ELSE 0L END), 0L) AS blocked, "
      + "COALESCE(SUM(CASE WHEN r.status = org.alphaevolve.studio.scores.domain.RunStatus.error THEN 1L ELSE 0L END), 0L) AS error, "
      + "COALESCE(SUM(CASE WHEN r.status = org.alphaevolve.studio.scores.domain.RunStatus.partial THEN 1L ELSE 0L END), 0L) AS partial, "
      + "COALESCE(SUM(r.errorCount), 0L) AS errorEvents, "
      + "COALESCE(SUM(CASE WHEN r.workVerified = true THEN 1L ELSE 0L END), 0L) AS verifiedRuns, "
      + "COALESCE(SUM(CASE WHEN r.withinBudget = true THEN 1L ELSE 0L END), 0L) AS withinBudget, "
      + "COALESCE(SUM(CASE WHEN r.withinBudget = false THEN 1L ELSE 0L END), 0L) AS overBudget, "
      + "MIN(r.durationMs) AS minMs, AVG(r.durationMs) AS avgMs, MAX(r.durationMs) AS maxMs, "
      + "MAX(r.createdAt) AS lastRunAt "
      + "FROM ServiceRunEntity r LEFT JOIN r.server s "
      + "WHERE (:serverKey IS NULL OR s.serverKey = :serverKey)")
  RunAggregate aggregate(@Param("serverKey") String serverKey);

  @Query("SELECT r.runKind AS runKind, r.status AS status, COUNT(r) AS count, "
      + "AVG(r.durationMs) AS meanDurationMs "
      + "FROM ServiceRunEntity r LEFT JOIN r.server s "
      + "WHERE (:serverKey IS NULL OR s.serverKey = :serverKey) "
      + "GROUP BY r.runKind, r.status ORDER BY r.runKind, r.status")
  List<KindAggregate> aggregateByKind(@Param("serverKey") String serverKey);
}
