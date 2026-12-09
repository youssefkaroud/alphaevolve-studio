package org.alphaevolve.studio.scores.repo;

import java.util.List;
import java.util.Optional;
import org.alphaevolve.studio.scores.domain.SubjectKind;
import org.alphaevolve.studio.scores.domain.TrustTier;
import org.alphaevolve.studio.scores.entity.ModelScoreEntity;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.JpaSpecificationExecutor;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface ModelScoreRepository
    extends JpaRepository<ModelScoreEntity, String>, JpaSpecificationExecutor<ModelScoreEntity> {

  Optional<ModelScoreEntity> findByIdempotencyKey(String idempotencyKey);

  List<ModelScoreEntity> findAllByTaskNameAndMetricNameOrderByCreatedAtAscIdAsc(
      String taskName, String metricName);

  interface TierSubjectCount {
    TrustTier getTrustTier();
    SubjectKind getSubjectKind();
    long getCount();
  }

  @Query("SELECT m.trustTier AS trustTier, m.subjectKind AS subjectKind, COUNT(m) AS count "
      + "FROM ModelScoreEntity m WHERE (:taskName IS NULL OR m.taskName = :taskName) "
      + "GROUP BY m.trustTier, m.subjectKind")
  List<TierSubjectCount> countByTierAndSubject(@Param("taskName") String taskName);
}
