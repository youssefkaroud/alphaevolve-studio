package org.alphaevolve.studio.scores.domain;

/** Trust policy: verified/rankable flags mirror studio_ledger.domain.TRUST_TIER_RULES. */
public enum TrustTier {
  exact_classical(true, true, false, false,
      "Exhaustive or exact classical reference on the declared bounded instance."),
  trusted_rescore(true, true, true, true,
      "Independent controller-side rescore bound to a trusted scorer hash."),
  local_simulator(false, true, false, false,
      "Local classical CPU simulation (for example p=1 statevector QAOA); diagnostic only."),
  classical_heuristic(false, true, false, false,
      "Classical heuristic search result on a declared instance; diagnostic only."),
  advisory_council(false, false, false, false,
      "Advisory council assessment; never a model or solver benchmark."),
  untrusted_candidate_claim(false, false, true, false,
      "Score claimed by candidate-controlled output; retained for audit, never promoted.");

  private final boolean verified;
  private final boolean rankable;
  private final boolean allowsCandidateExecution;
  private final boolean requiresScorerHash;
  private final String description;

  TrustTier(boolean verified, boolean rankable, boolean allowsCandidateExecution,
      boolean requiresScorerHash, String description) {
    this.verified = verified;
    this.rankable = rankable;
    this.allowsCandidateExecution = allowsCandidateExecution;
    this.requiresScorerHash = requiresScorerHash;
    this.description = description;
  }

  public boolean verified() {
    return verified;
  }

  public boolean rankable() {
    return rankable;
  }

  public boolean allowsCandidateExecution() {
    return allowsCandidateExecution;
  }

  public boolean requiresScorerHash() {
    return requiresScorerHash;
  }

  public String description() {
    return description;
  }
}
