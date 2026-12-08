package org.alphaevolve.studio.scores.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.persistence.criteria.Join;
import jakarta.persistence.criteria.JoinType;
import jakarta.persistence.criteria.Predicate;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.alphaevolve.studio.scores.config.ScoreBoundaryProperties;
import org.alphaevolve.studio.scores.domain.LedgerException;
import org.alphaevolve.studio.scores.domain.MetricDirection;
import org.alphaevolve.studio.scores.domain.PayloadGuard;
import org.alphaevolve.studio.scores.domain.RunKind;
import org.alphaevolve.studio.scores.domain.RunStatus;
import org.alphaevolve.studio.scores.domain.SeatId;
import org.alphaevolve.studio.scores.domain.ServerStatus;
import org.alphaevolve.studio.scores.domain.TrustTier;
import org.alphaevolve.studio.scores.dto.CouncilSessionRequest;
import org.alphaevolve.studio.scores.dto.RunRecordRequest;
import org.alphaevolve.studio.scores.dto.ScoreRecordRequest;
import org.alphaevolve.studio.scores.dto.ServerUpsertRequest;
import org.alphaevolve.studio.scores.entity.CouncilSessionEntity;
import org.alphaevolve.studio.scores.entity.ModelScoreEntity;
import org.alphaevolve.studio.scores.entity.ServerInstanceEntity;
import org.alphaevolve.studio.scores.entity.ServiceRunEntity;
import org.alphaevolve.studio.scores.repo.CouncilSessionRepository;
import org.alphaevolve.studio.scores.repo.ModelScoreRepository;
import org.alphaevolve.studio.scores.repo.ServerInstanceRepository;
import org.alphaevolve.studio.scores.repo.ServiceRunRepository;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Sort;
import org.springframework.data.jpa.domain.Specification;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class LedgerService {
  private static final String RANKING_POLICY =
      "Scores are ranked only within the same task, metric, and trust tier; "
          + "advisory and untrusted claims are never promoted.";
  private static final String HEALTH_NOTE =
      "Observed service run wall-clock durations; min/mean/max over recorded runs, "
          + "not load-test percentiles. Single-run records are not benchmarks.";

  private final ServerInstanceRepository servers;
  private final ServiceRunRepository runs;
  private final ModelScoreRepository scores;
  private final CouncilSessionRepository councils;
  private final ScoreBoundaryProperties boundary;
  private final PayloadGuard guard;
  private final LedgerCodec codec;
  private final IdempotentWriter idempotent;
  private final ObjectMapper mapper;
  private final Clock clock;

  public LedgerService(
      ServerInstanceRepository servers,
      ServiceRunRepository runs,
      ModelScoreRepository scores,
      CouncilSessionRepository councils,
      ScoreBoundaryProperties boundary,
      PayloadGuard guard,
      LedgerCodec codec,
      IdempotentWriter idempotent,
      ObjectMapper mapper) {
    this.servers = servers;
    this.runs = runs;
    this.scores = scores;
    this.councils = councils;
    this.boundary = boundary;
    this.guard = guard;
    this.codec = codec;
    this.idempotent = idempotent;
    this.mapper = mapper;
    this.clock = Clock.systemUTC();
  }

  private OffsetDateTime now() {
    return OffsetDateTime.now(clock).withOffsetSameInstant(ZoneOffset.UTC);
  }

  private static String newId() {
    return UUID.randomUUID().toString();
  }

  private String mergeKey(String bodyKey, String headerKey) {
    if (bodyKey != null && headerKey != null && !bodyKey.equals(headerKey)) {
      throw LedgerException.invalid("Idempotency-Key header must match idempotencyKey when both are supplied.");
    }
    String key = bodyKey != null ? bodyKey : headerKey;
    if (key == null || !PayloadGuard.IDEMPOTENCY.matcher(key).matches()) {
      throw LedgerException.invalid(
          "idempotencyKey must be 8-128 characters using letters, digits, '.', '_', ':', or '-' (body or Idempotency-Key header).");
    }
    return key;
  }

  private void checkExecutionClaim(boolean executionAllowed, boolean candidateExecuted, boolean providerCalled) {
    if (boundary.isLocalBoundary() && (executionAllowed || candidateExecuted || providerCalled)) {
      throw LedgerException.invariant(
          "The local sidecar boundary records offline observations only: executionAllowed, candidateCodeExecuted, "
              + "and providerCallsMade must be false/0.");
    }
    if ((executionAllowed || candidateExecuted) && !boundary.effectiveExecutionAllowed()) {
      throw LedgerException.invariant(
          "Candidate execution claims require SCORE_BOUNDARY=trusted with both trusted-scorer and isolation gates ready.");
    }
  }

  // -- Servers -----------------------------------------------------------

  @Transactional
  public Map<String, Object> upsertServer(ServerUpsertRequest request, String pathKey) {
    if (pathKey != null && request.serverKey() != null && !pathKey.equals(request.serverKey())) {
      throw LedgerException.invalid("Path serverKey must match body serverKey.");
    }
    String key = pathKey != null ? pathKey : request.serverKey();
    if (key == null || !PayloadGuard.SLUG.matcher(key).matches()) {
      throw LedgerException.invalid("serverKey is required and must be a valid identifier.");
    }
    String displayName = PayloadGuard.text(request.displayName(), "displayName", 120, true);
    String baseUrl = PayloadGuard.serviceUrl(request.baseUrl());
    String version = PayloadGuard.text(request.version(), "version", 40, false);
    String notes = PayloadGuard.text(request.notes(), "notes", 1000, false);
    boolean executionAllowed = Boolean.TRUE.equals(request.executionAllowed());
    if (executionAllowed && (boundary.isLocalBoundary() || !boundary.effectiveExecutionAllowed())) {
      throw LedgerException.invariant(
          "executionAllowed=true is not accepted while this service's readiness gates are not approved.");
    }
    OffsetDateTime now = now();
    Optional<ServerInstanceEntity> existing = servers.findByServerKey(key);
    boolean created = existing.isEmpty();
    ServerInstanceEntity entity = existing.orElseGet(ServerInstanceEntity::new);
    if (created) {
      entity.setId(newId());
      entity.setServerKey(key);
      entity.setCreatedAt(now);
    }
    entity.setKind(request.kind());
    entity.setDisplayName(displayName);
    entity.setBaseUrl(baseUrl);
    entity.setVersion(version);
    entity.setStatus(request.status() == null ? ServerStatus.unknown : request.status());
    entity.setExecutionAllowed(executionAllowed);
    entity.setReadinessDigest(request.readinessDigest());
    entity.setNotes(notes);
    entity.setUpdatedAt(now);
    entity.setLastSeenAt(now);
    Map<String, Object> body = codec.serverJson(servers.saveAndFlush(entity));
    body.put("created", created);
    return body;
  }

  @Transactional(readOnly = true)
  public List<Map<String, Object>> listServers() {
    return servers.findAllByOrderByCreatedAtAscServerKeyAsc().stream().map(codec::serverJson).toList();
  }

  @Transactional(readOnly = true)
  public Map<String, Object> getServer(String serverKey) {
    requireSlug(serverKey, "serverKey");
    ServerInstanceEntity entity = servers.findByServerKey(serverKey)
        .orElseThrow(() -> LedgerException.notFound("Server instance was not found."));
    Map<String, Object> body = codec.serverJson(entity);
    body.put("recentRuns", runs.findTop50ByServerServerKeyOrderByCreatedAtDescIdDesc(serverKey)
        .stream().map(run -> codec.runJson(run, false)).toList());
    body.put("health", healthSummary(serverKey));
    return body;
  }

  // -- Runs --------------------------------------------------------------

  public Map<String, Object> recordRun(RunRecordRequest request, String headerKey) {
    String key = mergeKey(request.idempotencyKey(), headerKey);
    RunRecordRequest bound = request.withIdempotencyKey(key);
    PayloadGuard.text(bound.limiter(), "limiter", 500, false);
    PayloadGuard.text(bound.detail(), "detail", 1000, false);
    boolean executionAllowed = Boolean.TRUE.equals(bound.executionAllowed());
    boolean candidateExecuted = Boolean.TRUE.equals(bound.candidateCodeExecuted());
    int providerCalls = bound.providerCallsMade() == null ? 0 : bound.providerCallsMade();
    checkExecutionClaim(executionAllowed, candidateExecuted, providerCalls > 0);
    if (bound.spreadMs() != null) {
      PayloadGuard.optionalNonNegative(bound.spreadMs(), "spreadMs");
    }
    Map<String, Object> normalized = codec.normalizedRun(bound);
    String digest = guard.digest(normalized);
    return idempotent.write(
        key, digest, runs::findByIdempotencyKey, ServiceRunEntity::getRecordDigest,
        () -> runs.saveAndFlush(
            codec.toRunEntity(normalized, newId(), digest, now(), requireServer(bound.serverKey()))),
        codec::runJson).value();
  }

  @Transactional(readOnly = true)
  public List<Map<String, Object>> listRuns(
      int limit, String serverKey, RunKind runKind, String taskName, RunStatus status) {
    Specification<ServiceRunEntity> spec = (root, query, cb) -> {
      List<Predicate> predicates = new ArrayList<>();
      if (serverKey != null) {
        Join<ServiceRunEntity, ServerInstanceEntity> joined = root.join("server", JoinType.LEFT);
        predicates.add(cb.equal(joined.get("serverKey"), serverKey));
      }
      if (runKind != null) predicates.add(cb.equal(root.get("runKind"), runKind));
      if (taskName != null) predicates.add(cb.equal(root.get("taskName"), taskName));
      if (status != null) predicates.add(cb.equal(root.get("status"), status));
      return cb.and(predicates.toArray(Predicate[]::new));
    };
    PageRequest page = PageRequest.of(0, limit,
        Sort.by(Sort.Direction.DESC, "createdAt").and(Sort.by(Sort.Direction.DESC, "id")));
    return runs.findAll(spec, page).getContent().stream().map(run -> codec.runJson(run, false)).toList();
  }

  @Transactional(readOnly = true)
  public Map<String, Object> getRun(String id) {
    requireUuid(id, "runId");
    ServiceRunEntity entity = runs.findById(id)
        .orElseThrow(() -> LedgerException.notFound("Service run was not found."));
    return codec.runJson(entity, false);
  }

  // -- Scores ------------------------------------------------------------

  public Map<String, Object> recordScore(ScoreRecordRequest request, String headerKey) {
    String key = mergeKey(request.idempotencyKey(), headerKey);
    ScoreRecordRequest bound = request.withIdempotencyKey(key);
    PayloadGuard.finite(bound.metricValue(), "metricValue");
    if (bound.exactReference() != null) PayloadGuard.finite(bound.exactReference(), "exactReference");
    if (bound.spread() != null) PayloadGuard.optionalNonNegative(bound.spread(), "spread");
    PayloadGuard.text(bound.limiter(), "limiter", 500, false);
    PayloadGuard.text(bound.backend(), "backend", 80, true);
    PayloadGuard.text(bound.evidence(), "evidence", 1000, true);
    boolean executionAllowed = Boolean.TRUE.equals(bound.executionAllowed());
    boolean candidateExecuted = Boolean.TRUE.equals(bound.candidateCodeExecuted());
    boolean providerCalled = Boolean.TRUE.equals(bound.providerCallsMade());
    checkExecutionClaim(executionAllowed, candidateExecuted, providerCalled);
    if (bound.trustTier() == TrustTier.trusted_rescore
        && (boundary.isLocalBoundary() || !boundary.effectiveExecutionAllowed())) {
      throw LedgerException.invariant(
          "trusted_rescore is refused until an independent trusted scorer and adversarial isolation are approved.");
    }
    Map<String, Object> normalized = codec.normalizedScore(bound);
    String digest = guard.digest(normalized);
    return idempotent.write(
        key, digest, scores::findByIdempotencyKey, ModelScoreEntity::getRecordDigest,
        () -> scores.saveAndFlush(
            codec.toScoreEntity(normalized, newId(), digest, now(), requireRun(bound.runId()))),
        codec::scoreJson).value();
  }

  private ServerInstanceEntity requireServer(String serverKey) {
    if (serverKey == null) return null;
    return servers.findByServerKey(serverKey)
        .orElseThrow(() -> LedgerException.unknownReference("Referenced serverKey is not registered."));
  }

  private ServiceRunEntity requireRun(String runId) {
    if (runId == null) return null;
    return runs.findById(runId)
        .orElseThrow(() -> LedgerException.unknownReference("Referenced runId was not found."));
  }

  @Transactional(readOnly = true)
  public List<Map<String, Object>> listScores(
      int limit, String taskName, String metricName, TrustTier trustTier, String subjectId) {
    Specification<ModelScoreEntity> spec = (root, query, cb) -> {
      List<Predicate> predicates = new ArrayList<>();
      if (taskName != null) predicates.add(cb.equal(root.get("taskName"), taskName));
      if (metricName != null) predicates.add(cb.equal(root.get("metricName"), metricName));
      if (trustTier != null) predicates.add(cb.equal(root.get("trustTier"), trustTier));
      if (subjectId != null) predicates.add(cb.equal(root.get("subjectId"), subjectId));
      return cb.and(predicates.toArray(Predicate[]::new));
    };
    PageRequest page = PageRequest.of(0, limit,
        Sort.by(Sort.Direction.DESC, "createdAt").and(Sort.by(Sort.Direction.DESC, "id")));
    return scores.findAll(spec, page).getContent().stream()
        .map(score -> codec.scoreJson(score, false)).toList();
  }

  @Transactional(readOnly = true)
  public Map<String, Object> getScore(String id) {
    requireUuid(id, "scoreId");
    ModelScoreEntity entity = scores.findById(id)
        .orElseThrow(() -> LedgerException.notFound("Model score was not found."));
    return codec.scoreJson(entity, false);
  }

  @Transactional(readOnly = true)
  public Map<String, Object> rankScores(String taskName, String metricName, TrustTier tierFilter, int limit) {
    requireTask(taskName);
    if (metricName == null || !PayloadGuard.METRIC.matcher(metricName).matches()) {
      throw LedgerException.invalid("metricName has an invalid identifier format.");
    }
    List<ModelScoreEntity> rows =
        scores.findAllByTaskNameAndMetricNameOrderByCreatedAtAscIdAsc(taskName, metricName);
    Map<TrustTier, List<Map<String, Object>>> groups = new LinkedHashMap<>();
    Map<TrustTier, Long> excluded = new LinkedHashMap<>();
    for (ModelScoreEntity row : rows) {
      TrustTier tier = row.getTrustTier();
      if (tierFilter != null && tier != tierFilter) continue;
      if (!tier.rankable()) {
        excluded.merge(tier, 1L, Long::sum);
        continue;
      }
      groups.computeIfAbsent(tier, ignored -> new ArrayList<>()).add(codec.scoreJson(row, false));
    }
    List<Map<String, Object>> rankings = new ArrayList<>();
    for (TrustTier tier : TrustTier.values()) {
      List<Map<String, Object>> items = groups.get(tier);
      if (items == null || items.isEmpty()) continue;
      MetricDirection direction = MetricDirection.valueOf((String) items.get(0).get("direction"));
      Comparator<Map<String, Object>> byValue = Comparator.comparingDouble(
          item -> (Double) item.get("metricValue"));
      if (direction == MetricDirection.maximize) byValue = byValue.reversed();
      items.sort(byValue
          .thenComparing(item -> (String) item.get("createdAt"))
          .thenComparing(item -> (String) item.get("id")));
      List<Map<String, Object>> ranked = new ArrayList<>();
      for (int index = 0; index < Math.min(limit, items.size()); index++) {
        Map<String, Object> copy = new LinkedHashMap<>(items.get(index));
        copy.put("rank", index + 1);
        ranked.add(copy);
      }
      Map<String, Object> group = new LinkedHashMap<>();
      group.put("taskName", taskName);
      group.put("metricName", metricName);
      group.put("trustTier", tier.name());
      group.put("verified", tier.verified());
      group.put("direction", direction.name());
      group.put("totalRecords", items.size());
      group.put("items", ranked);
      rankings.add(group);
    }
    List<Map<String, Object>> excludedList = new ArrayList<>();
    excluded.entrySet().stream()
        .sorted(Map.Entry.comparingByKey(Comparator.comparing((TrustTier tier) -> tier.name())))
        .forEach(entry -> {
          Map<String, Object> item = new LinkedHashMap<>();
          item.put("trustTier", entry.getKey().name());
          item.put("count", entry.getValue());
          item.put("reason", entry.getKey().description());
          excludedList.add(item);
        });
    Map<String, Object> response = new LinkedHashMap<>();
    response.put("taskName", taskName);
    response.put("metricName", metricName);
    response.put("rankings", rankings);
    response.put("excludedNonRankable", excludedList);
    response.put("policy", RANKING_POLICY);
    return response;
  }

  @Transactional(readOnly = true)
  public Map<String, Object> scoreSummary(String taskName) {
    Map<TrustTier, Map<String, Object>> byTier = new LinkedHashMap<>();
    for (TrustTier tier : TrustTier.values()) {
      Map<String, Object> entry = new LinkedHashMap<>();
      entry.put("trustTier", tier.name());
      entry.put("verified", tier.verified());
      entry.put("rankable", tier.rankable());
      entry.put("count", 0L);
      entry.put("bySubjectKind", new LinkedHashMap<String, Long>());
      byTier.put(tier, entry);
    }
    long total = 0L;
    for (ModelScoreRepository.TierSubjectCount row : scores.countByTierAndSubject(taskName)) {
      Map<String, Object> entry = byTier.get(row.getTrustTier());
      long previous = (Long) entry.get("count");
      entry.put("count", previous + row.getCount());
      @SuppressWarnings("unchecked")
      Map<String, Long> kinds = (Map<String, Long>) entry.get("bySubjectKind");
      kinds.put(row.getSubjectKind().name(), row.getCount());
      total += row.getCount();
    }
    List<Map<String, Object>> populated = new ArrayList<>();
    for (Map<String, Object> entry : byTier.values()) {
      if ((Long) entry.get("count") > 0) populated.add(entry);
    }
    Map<String, Object> response = new LinkedHashMap<>();
    response.put("taskName", taskName);
    response.put("totalScores", total);
    response.put("byTrustTier", populated);
    return response;
  }

  // -- Health ------------------------------------------------------------

  @Transactional(readOnly = true)
  public Map<String, Object> healthSummary(String serverKey) {
    if (serverKey != null) requireSlug(serverKey, "serverKey");
    ServiceRunRepository.RunAggregate totals = runs.aggregate(serverKey);
    long runTotal = totals.getRuns();
    Map<String, Object> byStatus = new LinkedHashMap<>();
    byStatus.put("ok", totals.getOk());
    byStatus.put("blocked", totals.getBlocked());
    byStatus.put("error", totals.getError());
    byStatus.put("partial", totals.getPartial());
    Map<String, Object> latency = new LinkedHashMap<>();
    latency.put("min", totals.getMinMs());
    latency.put("mean", totals.getAvgMs() == null ? null : LedgerCodec.round3(totals.getAvgMs()));
    latency.put("max", totals.getMaxMs());
    latency.put("withinBudget", totals.getWithinBudget());
    latency.put("overBudget", totals.getOverBudget());
    List<Map<String, Object>> byKind = new ArrayList<>();
    for (ServiceRunRepository.KindAggregate row : runs.aggregateByKind(serverKey)) {
      Map<String, Object> item = new LinkedHashMap<>();
      item.put("runKind", row.getRunKind().name());
      item.put("status", row.getStatus().name());
      item.put("count", row.getCount());
      item.put("meanDurationMs", LedgerCodec.round3(row.getMeanDurationMs()));
      byKind.add(item);
    }
    Map<String, Object> response = new LinkedHashMap<>();
    response.put("serverKey", serverKey);
    response.put("runs", runTotal);
    response.put("byStatus", byStatus);
    response.put("errorEvents", totals.getErrorEvents());
    response.put("errorRate", runTotal == 0 ? 0.0 : (double) totals.getError() / runTotal);
    response.put("workVerifiedRuns", totals.getVerifiedRuns());
    response.put("latencyMs", latency);
    response.put("lastRunAt", LedgerCodec.iso(totals.getLastRunAt()));
    response.put("byKind", byKind);
    response.put("measurementNote", HEALTH_NOTE);
    return response;
  }

  // -- Advisory council sessions ----------------------------------------

  public Map<String, Object> recordCouncilSession(CouncilSessionRequest request, String headerKey) {
    String key = mergeKey(request.idempotencyKey(), headerKey);
    CouncilSessionRequest bound = request.withIdempotencyKey(key);
    PayloadGuard.text(bound.summary(), "summary", 2000, true);
    if (bound.readinessExecutionAllowed()
        && (boundary.isLocalBoundary() || !boundary.effectiveExecutionAllowed())) {
      throw LedgerException.invariant(
          "readinessExecutionAllowed must mirror fail-closed readiness; council records cannot open gates.");
    }
    JsonNode transcriptTree = mapper.valueToTree(bound.transcript());
    guard.guardTree(transcriptTree, "transcript", boundary.getMaxTranscriptBytes());
    if (bound.vetoedBy().stream().distinct().count() != bound.vetoedBy().size()) {
      throw LedgerException.invalid("vetoedBy must not contain duplicate seat ids.");
    }
    List<String> vetoed = codec.sortedSeatNames(bound.vetoedBy());
    String vetoedJson = guard.canonicalJson(vetoed);
    Map<String, Object> normalized = codec.normalizedCouncil(bound, vetoed);
    String transcriptJson = guard.canonicalJson(bound.transcript());
    if (transcriptJson.getBytes(StandardCharsets.UTF_8).length > boundary.getMaxTranscriptBytes()) {
      throw LedgerException.tooLarge("transcript exceeds the council transcript size limit.");
    }
    String digest = guard.digest(normalized);
    return idempotent.write(
        key, digest, councils::findByIdempotencyKey, CouncilSessionEntity::getRecordDigest,
        () -> {
          CouncilSessionEntity entity = new CouncilSessionEntity();
          entity.setId(newId());
          entity.setIdempotencyKey(key);
          entity.setRun(requireRun(bound.runId()));
          entity.setTaskName(bound.taskName());
          entity.setMode(bound.mode());
          entity.setVerdict(bound.verdict());
          entity.setTaskSha256(bound.taskSha256());
          entity.setReadinessExecutionAllowed(bound.readinessExecutionAllowed());
          entity.setConsensusScore(bound.consensusScore());
          entity.setVetoedByJson(vetoedJson);
          entity.setSummary(bound.summary());
          entity.setTranscriptJson(transcriptJson);
          entity.setRecordDigest(digest);
          entity.setCreatedAt(now());
          return councils.saveAndFlush(entity);
        },
        (saved, replay) -> codec.councilJson(saved, replay, true)).value();
  }

  @Transactional(readOnly = true)
  public List<Map<String, Object>> listCouncilSessions(String taskName, int limit) {
    Specification<CouncilSessionEntity> spec = (root, query, cb) -> taskName == null
        ? cb.conjunction() : cb.equal(root.get("taskName"), taskName);
    PageRequest page = PageRequest.of(0, limit,
        Sort.by(Sort.Direction.DESC, "createdAt").and(Sort.by(Sort.Direction.DESC, "id")));
    return councils.findAll(spec, page).getContent().stream()
        .map(session -> codec.councilJson(session, false, false)).toList();
  }

  @Transactional(readOnly = true)
  public Map<String, Object> getCouncilSession(String id) {
    requireUuid(id, "sessionId");
    CouncilSessionEntity entity = councils.findById(id)
        .orElseThrow(() -> LedgerException.notFound("Council session was not found."));
    return codec.councilJson(entity, false, true);
  }

  // -- Stats / policy ----------------------------------------------------

  @Transactional(readOnly = true)
  public Map<String, Object> stats() {
    Map<String, Object> counts = new LinkedHashMap<>();
    counts.put("servers", servers.count());
    counts.put("runs", runs.count());
    counts.put("modelScores", scores.count());
    counts.put("councilSessions", councils.count());
    List<Map<String, Object>> tiers = new ArrayList<>();
    for (TrustTier tier : TrustTier.values()) {
      Map<String, Object> item = new LinkedHashMap<>();
      item.put("id", tier.name());
      item.put("verified", tier.verified());
      item.put("rankable", tier.rankable());
      item.put("description", tier.description());
      tiers.add(item);
    }
    List<String> seats = new ArrayList<>();
    for (SeatId seat : SeatId.values()) seats.add(seat.name());
    Map<String, Object> response = new LinkedHashMap<>();
    response.put("service", "alphaevolve-studio-score-service");
    response.put("persistence", "spring-data-jpa + flyway");
    response.put("boundary", boundary.getBoundary().name().toLowerCase(Locale.ROOT));
    response.put("localBoundary", boundary.isLocalBoundary());
    response.put("executionAllowed", boundary.effectiveExecutionAllowed());
    response.put("counts", counts);
    response.put("trustTiers", tiers);
    response.put("seatIds", seats);
    response.put("candidateExecution",
        boundary.effectiveExecutionAllowed() ? "approved-external-boundary-only" : "gated");
    response.put("note", "This service stores provenance-bound observations; it never runs candidate code or models.");
    return response;
  }

  private static void requireSlug(String value, String field) {
    if (value == null || !PayloadGuard.SLUG.matcher(value).matches()) {
      throw LedgerException.invalid(field + " has an invalid identifier format.");
    }
  }

  private static void requireTask(String value) {
    if (value == null || !PayloadGuard.TASK.matcher(value).matches()) {
      throw LedgerException.invalid("taskName has an invalid identifier format.");
    }
  }

  private static void requireUuid(String value, String field) {
    if (value == null || !PayloadGuard.UUID_VALUE.matcher(value).matches()) {
      throw LedgerException.invalid(field + " must be a canonical lowercase UUID.");
    }
  }
}
