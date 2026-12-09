package org.alphaevolve.studio.scores.domain;

/** Wire/DDL values mirror studio_ledger.domain (parity-tested in tests/test_score_service_parity.py). */
public enum ServerKind {
  local_workbench, spring_score_service, upstream_runner, external
}
