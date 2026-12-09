package org.alphaevolve.studio.scores.repo;

import java.util.List;
import java.util.Optional;
import org.alphaevolve.studio.scores.entity.ServerInstanceEntity;
import org.springframework.data.jpa.repository.JpaRepository;

public interface ServerInstanceRepository extends JpaRepository<ServerInstanceEntity, String> {
  Optional<ServerInstanceEntity> findByServerKey(String serverKey);
  List<ServerInstanceEntity> findAllByOrderByCreatedAtAscServerKeyAsc();
}
