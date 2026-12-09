package org.alphaevolve.studio.scores.domain;

/** Wire/DDL values mirror studio_ledger.domain (parity-tested in tests/test_score_service_parity.py). */
public enum RunKind {
  solve, validate, request_preview, council, health_check, gated_evaluation, score_record
}
