package org.alphaevolve.studio.scores.domain;

/** Wire/DDL values mirror studio_ledger.domain (parity-tested in tests/test_score_service_parity.py). */
public enum RunStatus {
  ok, blocked, error, partial
}
