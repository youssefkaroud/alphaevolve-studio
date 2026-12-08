package org.alphaevolve.studio.scores.repo;

import java.util.Optional;
import org.alphaevolve.studio.scores.entity.CouncilSessionEntity;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.JpaSpecificationExecutor;

public interface CouncilSessionRepository
    extends JpaRepository<CouncilSessionEntity, String>, JpaSpecificationExecutor<CouncilSessionEntity> {
  Optional<CouncilSessionEntity> findByIdempotencyKey(String idempotencyKey);
}
