package org.alphaevolve.studio.scores.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.alphaevolve.studio.scores.domain.MetricDirection;
import org.alphaevolve.studio.scores.domain.SeatId;
import org.alphaevolve.studio.scores.domain.TrustTier;
import org.alphaevolve.studio.scores.dto.CouncilSessionRequest;
import org.alphaevolve.studio.scores.dto.RunRecordRequest;
import org.alphaevolve.studio.scores.dto.ScoreRecordRequest;
import org.alphaevolve.studio.scores.entity.CouncilSessionEntity;
import org.alphaevolve.studio.scores.entity.ModelScoreEntity;
import org.alphaevolve.studio.scores.entity.ServerInstanceEntity;
import org.alphaevolve.studio.scores.entity.ServiceRunEntity;
import org.springframework.stereotype.Component;

/** Pure mapping between normalized domain maps (digest input), JPA entities, and JSON responses. */
@Component
public class LedgerCodec {
  private static final TypeReference<List<String>> STRING_LIST = new TypeReference<>() {};
  private static final TypeReference<Map<String, Object>> JSON_OBJECT = new TypeReference<>() {};

  private final ObjectMapper mapper;

  public LedgerCodec(ObjectMapper mapper) {
    this.mapper = mapper;
  }

  static String iso(OffsetDateTime timestamp) {
    return timestamp == null ? null
        : DateTimeFormatter.ISO_OFFSET_DATE_TIME.format(timestamp.withOffsetSameInstant(ZoneOffset.UTC));
  }

  static double round3(double value) {
    return BigDecimal.valueOf(value).setScale(3, RoundingMode.HALF_UP).doubleValue();
  }

  public Map<String, Object> normalizedRun(RunRecordRequest request) {
    long duration = request.durationMs();
    Long budget = request.latencyBudgetMs();
    Map<String, Object> map = new LinkedHashMap<>();
    map.put("idempotencyKey", request.idempotencyKey());
    map.put("serverKey", request.serverKey());
    map.put("runKind", request.runKind().name());
    map.put("taskName", request.taskName());
    map.put("status", request.status().name());
    map.put("httpStatus", request.httpStatus());
    map.put("durationMs", duration);
    map.put("latencyBudgetMs", budget);
    map.put("withinBudget", budget == null ? null : duration <= budget);
    map.put("runCount", request.runCount() == null ? 1 : request.runCount());
    map.put("spreadMs", request.spreadMs());
    map.put("limiter", request.limiter());
    map.put("workVerified", request.workVerified());
    map.put("executionAllowed", Boolean.TRUE.equals(request.executionAllowed()));
    map.put("candidateCodeExecuted", Boolean.TRUE.equals(request.candidateCodeExecuted()));
    map.put("providerCallsMade", request.providerCallsMade() == null ? 0 : request.providerCallsMade());
    map.put("quantumHardwareUsed", false);
    map.put("errorCount", request.errorCount() == null ? 0 : request.errorCount());
    map.put("errorCode", request.errorCode());
    map.put("detail", request.detail());
    return map;
  }

  public Map<String, Object> normalizedScore(ScoreRecordRequest request) {
    double value = request.metricValue();
    Double reference = request.exactReference();
    Double gap = reference == null ? null
        : (request.direction() == MetricDirection.maximize ? reference - value : value - reference);
    Map<String, Object> map = new LinkedHashMap<>();
    map.put("idempotencyKey", request.idempotencyKey());
    map.put("runId", request.runId());
    map.put("subjectKind", request.subjectKind().name());
    map.put("subjectId", request.subjectId());
    map.put("taskName", request.taskName());
    map.put("problemId", request.problemId());
    map.put("metricName", request.metricName());
    map.put("metricValue", value);
    map.put("direction", request.direction().name());
    map.put("trustTier", request.trustTier().name());
    map.put("exactReference", reference);
    map.put("optimalityGap", gap);
    map.put("evaluations", request.evaluations());
    map.put("sampleCount", request.sampleCount() == null ? 1L : request.sampleCount());
    map.put("spread", request.spread());
    map.put("limiter", request.limiter());
    map.put("seed", request.seed());
    map.put("backend", request.backend());
    map.put("candidateSha256", request.candidateSha256());
    map.put("scorerSha256", request.scorerSha256());
    map.put("configSha256", request.configSha256());
    map.put("executionAllowed", Boolean.TRUE.equals(request.executionAllowed()));
    map.put("candidateCodeExecuted", Boolean.TRUE.equals(request.candidateCodeExecuted()));
    map.put("providerCallsMade", Boolean.TRUE.equals(request.providerCallsMade()));
    map.put("quantumHardwareUsed", false);
    map.put("evidence", request.evidence());
    return map;
  }

  public Map<String, Object> normalizedCouncil(CouncilSessionRequest request, List<String> vetoedSorted) {
    Map<String, Object> map = new LinkedHashMap<>();
    map.put("idempotencyKey", request.idempotencyKey());
    map.put("runId", request.runId());
    map.put("taskName", request.taskName());
    map.put("mode", request.mode().name());
    map.put("verdict", request.verdict().name());
    map.put("taskSha256", request.taskSha256());
    map.put("readinessExecutionAllowed", request.readinessExecutionAllowed());
    map.put("consensusScore", request.consensusScore());
    map.put("vetoedBy", vetoedSorted);
    map.put("summary", request.summary());
    map.put("transcript", request.transcript());
    return map;
  }

  public ServiceRunEntity toRunEntity(Map<String, Object> n, String id, String digest,
      OffsetDateTime now, ServerInstanceEntity server) {
    ServiceRunEntity entity = new ServiceRunEntity();
    entity.setId(id);
    entity.setIdempotencyKey((String) n.get("idempotencyKey"));
    entity.setServer(server);
    entity.setRunKind(org.alphaevolve.studio.scores.domain.RunKind.valueOf((String) n.get("runKind")));
    entity.setTaskName((String) n.get("taskName"));
    entity.setStatus(org.alphaevolve.studio.scores.domain.RunStatus.valueOf((String) n.get("status")));
    entity.setHttpStatus((Integer) n.get("httpStatus"));
    entity.setDurationMs((Long) n.get("durationMs"));
    entity.setLatencyBudgetMs((Long) n.get("latencyBudgetMs"));
    entity.setWithinBudget((Boolean) n.get("withinBudget"));
    entity.setRunCount((Integer) n.get("runCount"));
    entity.setSpreadMs((Double) n.get("spreadMs"));
    entity.setLimiter((String) n.get("limiter"));
    entity.setWorkVerified((Boolean) n.get("workVerified"));
    entity.setExecutionAllowed((Boolean) n.get("executionAllowed"));
    entity.setCandidateCodeExecuted((Boolean) n.get("candidateCodeExecuted"));
    entity.setProviderCallsMade((Integer) n.get("providerCallsMade"));
    entity.setQuantumHardwareUsed(false);
    entity.setErrorCount((Integer) n.get("errorCount"));
    entity.setErrorCode((String) n.get("errorCode"));
    entity.setDetail((String) n.get("detail"));
    entity.setRecordDigest(digest);
    entity.setCreatedAt(now);
    return entity;
  }

  public ModelScoreEntity toScoreEntity(Map<String, Object> n, String id, String digest,
      OffsetDateTime now, ServiceRunEntity run) {
    ModelScoreEntity entity = new ModelScoreEntity();
    entity.setId(id);
    entity.setIdempotencyKey((String) n.get("idempotencyKey"));
    entity.setRun(run);
    entity.setSubjectKind(org.alphaevolve.studio.scores.domain.SubjectKind.valueOf((String) n.get("subjectKind")));
    entity.setSubjectId((String) n.get("subjectId"));
    entity.setTaskName((String) n.get("taskName"));
    entity.setProblemId((String) n.get("problemId"));
    entity.setMetricName((String) n.get("metricName"));
    entity.setMetricValue((Double) n.get("metricValue"));
    entity.setDirection(MetricDirection.valueOf((String) n.get("direction")));
    entity.setTrustTier(TrustTier.valueOf((String) n.get("trustTier")));
    entity.setExactReference((Double) n.get("exactReference"));
    entity.setOptimalityGap((Double) n.get("optimalityGap"));
    entity.setEvaluations((Long) n.get("evaluations"));
    entity.setSampleCount((Long) n.get("sampleCount"));
    entity.setSpread((Double) n.get("spread"));
    entity.setLimiter((String) n.get("limiter"));
    entity.setSeed((Long) n.get("seed"));
    entity.setBackend((String) n.get("backend"));
    entity.setCandidateSha256((String) n.get("candidateSha256"));
    entity.setScorerSha256((String) n.get("scorerSha256"));
    entity.setConfigSha256((String) n.get("configSha256"));
    entity.setExecutionAllowed((Boolean) n.get("executionAllowed"));
    entity.setCandidateCodeExecuted((Boolean) n.get("candidateCodeExecuted"));
    entity.setProviderCallsMade((Boolean) n.get("providerCallsMade"));
    entity.setQuantumHardwareUsed(false);
    entity.setEvidence((String) n.get("evidence"));
    entity.setRecordDigest(digest);
    entity.setCreatedAt(now);
    return entity;
  }

  public Map<String, Object> serverJson(ServerInstanceEntity entity) {
    Map<String, Object> map = new LinkedHashMap<>();
    map.put("id", entity.getId());
    map.put("serverKey", entity.getServerKey());
    map.put("kind", entity.getKind().name());
    map.put("displayName", entity.getDisplayName());
    map.put("baseUrl", entity.getBaseUrl());
    map.put("version", entity.getVersion());
    map.put("status", entity.getStatus().name());
    map.put("executionAllowed", entity.isExecutionAllowed());
    map.put("readinessDigest", entity.getReadinessDigest());
    map.put("notes", entity.getNotes());
    map.put("createdAt", iso(entity.getCreatedAt()));
    map.put("updatedAt", iso(entity.getUpdatedAt()));
    map.put("lastSeenAt", iso(entity.getLastSeenAt()));
    return map;
  }

  public Map<String, Object> runJson(ServiceRunEntity entity, boolean replay) {
    Map<String, Object> map = new LinkedHashMap<>();
    map.put("id", entity.getId());
    map.put("idempotencyKey", entity.getIdempotencyKey());
    map.put("serverKey", entity.getServer() == null ? null : entity.getServer().getServerKey());
    map.put("runKind", entity.getRunKind().name());
    map.put("taskName", entity.getTaskName());
    map.put("status", entity.getStatus().name());
    map.put("httpStatus", entity.getHttpStatus());
    map.put("durationMs", entity.getDurationMs());
    map.put("latencyBudgetMs", entity.getLatencyBudgetMs());
    map.put("withinBudget", entity.getWithinBudget());
    map.put("runCount", entity.getRunCount());
    map.put("spreadMs", entity.getSpreadMs());
    map.put("limiter", entity.getLimiter());
    map.put("workVerified", entity.isWorkVerified());
    map.put("executionAllowed", entity.isExecutionAllowed());
    map.put("candidateCodeExecuted", entity.isCandidateCodeExecuted());
    map.put("providerCallsMade", entity.getProviderCallsMade());
    map.put("quantumHardwareUsed", entity.isQuantumHardwareUsed());
    map.put("errorCount", entity.getErrorCount());
    map.put("errorCode", entity.getErrorCode());
    map.put("detail", entity.getDetail());
    map.put("recordDigest", entity.getRecordDigest());
    map.put("createdAt", iso(entity.getCreatedAt()));
    map.put("idempotentReplay", replay);
    return map;
  }

  public Map<String, Object> scoreJson(ModelScoreEntity entity, boolean replay) {
    TrustTier tier = entity.getTrustTier();
    Map<String, Object> map = new LinkedHashMap<>();
    map.put("id", entity.getId());
    map.put("idempotencyKey", entity.getIdempotencyKey());
    map.put("runId", entity.getRun() == null ? null : entity.getRun().getId());
    map.put("subjectKind", entity.getSubjectKind().name());
    map.put("subjectId", entity.getSubjectId());
    map.put("taskName", entity.getTaskName());
    map.put("problemId", entity.getProblemId());
    map.put("metricName", entity.getMetricName());
    map.put("metricValue", entity.getMetricValue());
    map.put("direction", entity.getDirection().name());
    map.put("trustTier", tier.name());
    map.put("verified", tier.verified());
    map.put("rankable", tier.rankable());
    map.put("exactReference", entity.getExactReference());
    map.put("optimalityGap", entity.getOptimalityGap());
    map.put("evaluations", entity.getEvaluations());
    map.put("sampleCount", entity.getSampleCount());
    map.put("spread", entity.getSpread());
    map.put("limiter", entity.getLimiter());
    map.put("seed", entity.getSeed());
    map.put("backend", entity.getBackend());
    map.put("candidateSha256", entity.getCandidateSha256());
    map.put("scorerSha256", entity.getScorerSha256());
    map.put("configSha256", entity.getConfigSha256());
    map.put("executionAllowed", entity.isExecutionAllowed());
    map.put("candidateCodeExecuted", entity.isCandidateCodeExecuted());
    map.put("providerCallsMade", entity.isProviderCallsMade());
    map.put("quantumHardwareUsed", entity.isQuantumHardwareUsed());
    map.put("evidence", entity.getEvidence());
    map.put("recordDigest", entity.getRecordDigest());
    map.put("createdAt", iso(entity.getCreatedAt()));
    map.put("idempotentReplay", replay);
    return map;
  }

  public List<String> readVetoedBy(String json) {
    try {
      return mapper.readValue(json, STRING_LIST);
    } catch (Exception exception) {
      throw new IllegalStateException("Stored vetoedBy JSON is unreadable.");
    }
  }

  public Map<String, Object> readTranscript(String json) {
    try {
      return mapper.readValue(json, JSON_OBJECT);
    } catch (Exception exception) {
      throw new IllegalStateException("Stored transcript JSON is unreadable.");
    }
  }

  public List<String> sortedSeatNames(List<SeatId> seats) {
    List<String> names = new ArrayList<>();
    for (SeatId seat : seats) names.add(seat.name());
    names.sort(String::compareTo);
    return names;
  }

  public Map<String, Object> councilJson(CouncilSessionEntity entity, boolean replay, boolean includeTranscript) {
    Map<String, Object> map = new LinkedHashMap<>();
    map.put("id", entity.getId());
    map.put("idempotencyKey", entity.getIdempotencyKey());
    map.put("runId", entity.getRun() == null ? null : entity.getRun().getId());
    map.put("taskName", entity.getTaskName());
    map.put("mode", entity.getMode().name());
    map.put("verdict", entity.getVerdict().name());
    map.put("taskSha256", entity.getTaskSha256());
    map.put("readinessExecutionAllowed", entity.isReadinessExecutionAllowed());
    map.put("consensusScore", entity.getConsensusScore());
    map.put("consensusIsAdvisory", true);
    map.put("vetoedBy", readVetoedBy(entity.getVetoedByJson()));
    map.put("summary", entity.getSummary());
    map.put("recordDigest", entity.getRecordDigest());
    map.put("createdAt", iso(entity.getCreatedAt()));
    map.put("idempotentReplay", replay);
    if (includeTranscript) {
      map.put("transcript", readTranscript(entity.getTranscriptJson()));
    }
    return map;
  }
}
