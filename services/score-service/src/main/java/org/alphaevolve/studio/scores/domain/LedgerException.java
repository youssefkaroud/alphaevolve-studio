package org.alphaevolve.studio.scores.domain;

/** Safe boundary error; messages never contain rejected secret values. */
public class LedgerException extends RuntimeException {
  private final int status;
  private final String code;

  public LedgerException(int status, String code, String message) {
    super(message);
    this.status = status;
    this.code = code;
  }

  public int status() {
    return status;
  }

  public String code() {
    return code;
  }

  public static LedgerException invalid(String message) {
    return new LedgerException(400, "invalid_request", message);
  }

  public static LedgerException credential(String message) {
    return new LedgerException(400, "credential_rejected", message);
  }

  public static LedgerException tooLarge(String message) {
    return new LedgerException(413, "payload_too_large", message);
  }

  public static LedgerException invariant(String message) {
    return new LedgerException(422, "domain_invariant_violation", message);
  }

  public static LedgerException unknownReference(String message) {
    return new LedgerException(422, "unknown_reference", message);
  }

  public static LedgerException notFound(String message) {
    return new LedgerException(404, "not_found", message);
  }

  public static LedgerException idempotencyConflict() {
    return new LedgerException(409, "idempotency_conflict",
        "idempotencyKey was already used with different content; choose a new key.");
  }
}
