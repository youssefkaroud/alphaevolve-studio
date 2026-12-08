package org.alphaevolve.studio.scores;

import static org.hamcrest.Matchers.containsInAnyOrder;
import static org.hamcrest.Matchers.hasSize;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.alphaevolve.studio.scores.repo.CouncilSessionRepository;
import org.alphaevolve.studio.scores.repo.ModelScoreRepository;
import org.alphaevolve.studio.scores.repo.ServerInstanceRepository;
import org.alphaevolve.studio.scores.repo.ServiceRunRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

/**
 * Boots the real application on H2 (PostgreSQL mode): Flyway V1 migrates first,
 * then spring.jpa.hibernate.ddl-auto=validate checks every entity against it.
 */
@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("h2mem")
class ScoreServiceApiTest {
  private static final String SHA_A = "a".repeat(64);
  private static final String SHA_B = "b".repeat(64);
  private static final String SHA_C = "c".repeat(64);

  @Autowired MockMvc mvc;
  @Autowired ObjectMapper mapper;
  @Autowired CouncilSessionRepository councils;
  @Autowired ModelScoreRepository scores;
  @Autowired ServiceRunRepository runs;
  @Autowired ServerInstanceRepository servers;

  @BeforeEach
  void cleanDatabase() {
    councils.deleteAll();
    scores.deleteAll();
    runs.deleteAll();
    servers.deleteAll();
  }

  @Test
  void healthAndLedgerReportFailClosedLocalBoundaryWithSecurityHeaders() throws Exception {
    mvc.perform(get("/api/v1/health"))
        .andExpect(status().isOk())
        .andExpect(header().string("X-Content-Type-Options", "nosniff"))
        .andExpect(header().string("Cache-Control", "no-store"))
        .andExpect(header().string("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"))
        .andExpect(jsonPath("$.status").value("ok"))
        .andExpect(jsonPath("$.database").value("reachable"))
        .andExpect(jsonPath("$.boundary.mode").value("local"))
        .andExpect(jsonPath("$.boundary.executionAllowed").value(false))
        .andExpect(jsonPath("$.counts.runs").value(0));

    mvc.perform(get("/api/v1/ledger"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.counts.modelScores").value(0))
        .andExpect(jsonPath("$.trustTiers", hasSize(6)))
        .andExpect(jsonPath("$.seatIds", containsInAnyOrder(
            "conductor", "explorer", "scientist", "critic", "arbiter")))
        .andExpect(jsonPath("$.candidateExecution").value("gated"));
  }

  @Test
  void serverUpsertValidatesPathKeyUrlsAndExecutionGate() throws Exception {
    Map<String, Object> body = serverBody("sidecar-main");
    mvc.perform(put("/api/v1/servers/sidecar-main").content(json(body)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated())
        .andExpect(jsonPath("$.created").value(true))
        .andExpect(jsonPath("$.serverKey").value("sidecar-main"));

    mvc.perform(put("/api/v1/servers/sidecar-main").content(json(body)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.created").value(false));

    mvc.perform(put("/api/v1/servers/other-key").content(json(body)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value("invalid_request"));

    Map<String, Object> ipv6 = serverBody("ipv6-loopback");
    ipv6.put("baseUrl", "http://[::1]:8081");
    mvc.perform(post("/api/v1/servers").content(json(ipv6)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated());

    Map<String, Object> cleartextRemote = serverBody("cleartext-remote");
    cleartextRemote.put("baseUrl", "http://203.0.113.10:8080");
    mvc.perform(post("/api/v1/servers").content(json(cleartextRemote)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.code").value("domain_invariant_violation"));

    Map<String, Object> selfApproved = serverBody("self-approved");
    selfApproved.put("executionAllowed", true);
    mvc.perform(post("/api/v1/servers").content(json(selfApproved)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.code").value("domain_invariant_violation"));

    mvc.perform(get("/api/v1/servers/missing"))
        .andExpect(status().isNotFound())
        .andExpect(jsonPath("$.code").value("not_found"));
  }

  @Test
  void runIdempotencySupportsBodyAndHeaderKeysAndRejectsChangedContent() throws Exception {
    registerServer("sidecar-main");
    String key = uniqueKey("run");
    Map<String, Object> body = runBody(key);
    body.put("serverKey", "sidecar-main");
    body.put("durationMs", 12L);
    body.put("latencyBudgetMs", 50L);

    MvcResult created = mvc.perform(post("/api/v1/runs").content(json(body)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated())
        .andExpect(jsonPath("$.idempotentReplay").value(false))
        .andExpect(jsonPath("$.withinBudget").value(true))
        .andExpect(jsonPath("$.serverKey").value("sidecar-main"))
        .andReturn();
    String runId = read(created).get("id").asText();

    mvc.perform(post("/api/v1/runs")
            .header("Idempotency-Key", key)
            .content(json(body)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.idempotentReplay").value(true))
        .andExpect(jsonPath("$.id").value(runId));

    Map<String, Object> changed = new LinkedHashMap<>(body);
    changed.put("durationMs", 13L);
    mvc.perform(post("/api/v1/runs").content(json(changed)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isConflict())
        .andExpect(jsonPath("$.code").value("idempotency_conflict"));

    Map<String, Object> withoutBodyKey = new LinkedHashMap<>(body);
    withoutBodyKey.remove("idempotencyKey");
    mvc.perform(post("/api/v1/runs").header("Idempotency-Key", "different:header:0001")
            .content(json(withoutBodyKey)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value("invalid_request"));

    String headerOnlyKey = uniqueKey("header");
    MvcResult headerCreated = mvc.perform(post("/api/v1/runs")
            .header("Idempotency-Key", headerOnlyKey)
            .content(json(withoutBodyKey)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated())
        .andExpect(jsonPath("$.idempotencyKey").value(headerOnlyKey))
        .andReturn();
    mvc.perform(post("/api/v1/runs")
            .header("Idempotency-Key", headerOnlyKey)
            .content(json(withoutBodyKey)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.id").value(read(headerCreated).get("id").asText()))
        .andExpect(jsonPath("$.idempotentReplay").value(true));

    mvc.perform(get("/api/v1/runs/{id}", runId))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.id").value(runId));
    mvc.perform(get("/api/v1/health/summary?serverKey=sidecar-main"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.runs").value(2));
  }

  @Test
  void runInvariantsAndStrictScalarTypesAreEnforced() throws Exception {
    Map<String, Object> unverifiedOk = runBody(uniqueKey("r1"));
    unverifiedOk.put("workVerified", false);
    expect422(unverifiedOk, "/api/v1/runs");

    Map<String, Object> errorsOnOk = runBody(uniqueKey("r2"));
    errorsOnOk.put("errorCount", 1);
    expect422(errorsOnOk, "/api/v1/runs");

    Map<String, Object> errorWithoutCode = runBody(uniqueKey("r3"));
    errorWithoutCode.put("status", "error");
    expect422(errorWithoutCode, "/api/v1/runs");

    Map<String, Object> localExec = runBody(uniqueKey("r4"));
    localExec.put("executionAllowed", true);
    localExec.put("candidateCodeExecuted", true);
    expect422(localExec, "/api/v1/runs");

    Map<String, Object> qpu = runBody(uniqueKey("r5"));
    qpu.put("quantumHardwareUsed", true);
    expect422(qpu, "/api/v1/runs");

    Map<String, Object> unknownServer = runBody(uniqueKey("r6"));
    unknownServer.put("serverKey", "not-registered");
    mvc.perform(post("/api/v1/runs").content(json(unknownServer)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.code").value("unknown_reference"));

    String stringBool = json(runBody(uniqueKey("r7"))).replace("\"workVerified\":true", "\"workVerified\":\"true\"");
    mvc.perform(post("/api/v1/runs").content(stringBool).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value("invalid_request"));

    String fractionalDuration = json(runBody(uniqueKey("r8"))).replace("\"durationMs\":25", "\"durationMs\":12.5");
    mvc.perform(post("/api/v1/runs").content(fractionalDuration).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest());

    Map<String, Object> overDay = runBody(uniqueKey("r9"));
    overDay.put("durationMs", 86_400_001L);
    mvc.perform(post("/api/v1/runs").content(json(overDay)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest());
  }

  @Test
  void healthRollupSeparatesSingleRunObservationsFromBenchmarks() throws Exception {
    recordRun(runBody(uniqueKey("ok1")));
    Map<String, Object> blocked = runBody(uniqueKey("blk1"));
    blocked.put("status", "blocked");
    blocked.put("workVerified", false);
    blocked.put("durationMs", 75L);
    recordRun(blocked);
    Map<String, Object> failed = runBody(uniqueKey("err1"));
    failed.put("status", "error");
    failed.put("workVerified", false);
    failed.put("errorCode", "gate_refused");
    failed.put("errorCount", 2);
    failed.put("durationMs", 25L);
    recordRun(failed);

    mvc.perform(get("/api/v1/health/summary"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.runs").value(3))
        .andExpect(jsonPath("$.byStatus.ok").value(1))
        .andExpect(jsonPath("$.byStatus.blocked").value(1))
        .andExpect(jsonPath("$.byStatus.error").value(1))
        .andExpect(jsonPath("$.errorEvents").value(2))
        .andExpect(jsonPath("$.workVerifiedRuns").value(1))
        .andExpect(jsonPath("$.latencyMs.min").value(25))
        .andExpect(jsonPath("$.latencyMs.max").value(75))
        .andExpect(jsonPath("$.latencyMs.mean").value(41.667))
        .andExpect(jsonPath("$.latencyMs.withinBudget").value(2))
        .andExpect(jsonPath("$.latencyMs.overBudget").value(1))
        .andExpect(jsonPath("$.measurementNote").isNotEmpty());
  }

  @Test
  void rankingsAreIsolatedByTrustTierAndQuarantineAdvisoryAndUntrustedClaims() throws Exception {
    String runId = recordRun(runBody(uniqueKey("solve")));
    recordScore(scoreBody(uniqueKey("exact"), "exact-classical-ref", "exact_classical", 23.0), 201);
    recordScore(scoreBody(uniqueKey("qaoa"), "qaoa-p1", "local_simulator", 22.5), 201);
    recordScore(scoreBody(uniqueKey("qaoa-best"), "qaoa-p1-seeded", "local_simulator", 23.0), 201);
    recordScore(scoreBody(uniqueKey("ga"), "genetic", "classical_heuristic", 21.0), 201);

    Map<String, Object> untrusted = scoreBody(
        uniqueKey("untrusted"), "candidate-alpha", "untrusted_candidate_claim", 999.0);
    untrusted.put("runId", runId);
    untrusted.put("subjectKind", "candidate");
    untrusted.put("candidateSha256", SHA_C);
    recordScore(untrusted, 201);

    Map<String, Object> advisory = scoreBody(uniqueKey("adv"), "offline-council", "advisory_council", 1000.0);
    advisory.put("subjectKind", "council");
    recordScore(advisory, 201);

    MvcResult result = mvc.perform(get("/api/v1/scores/rankings?taskName=interval_scheduling_qaoa"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.metricName").value("objective"))
        .andExpect(jsonPath("$.rankings", hasSize(3)))
        .andExpect(jsonPath("$.rankings[0].trustTier").value("exact_classical"))
        .andExpect(jsonPath("$.rankings[0].verified").value(true))
        .andExpect(jsonPath("$.rankings[0].items[0].rank").value(1))
        .andExpect(jsonPath("$.rankings[1].trustTier").value("local_simulator"))
        .andExpect(jsonPath("$.rankings[1].verified").value(false))
        .andExpect(jsonPath("$.rankings[1].items[0].subjectId").value("qaoa-p1-seeded"))
        .andExpect(jsonPath("$.rankings[1].items[1].subjectId").value("qaoa-p1"))
        .andExpect(jsonPath("$.rankings[2].trustTier").value("classical_heuristic"))
        .andReturn();
    String rankedJson = read(result).get("rankings").toString();
    assertFalse(rankedJson.contains("candidate-alpha"));
    assertFalse(rankedJson.contains("offline-council"));
    JsonNode excluded = read(result).get("excludedNonRankable");
    Map<String, Integer> excludedCounts = new LinkedHashMap<>();
    excluded.forEach(node -> excludedCounts.put(node.get("trustTier").asText(), node.get("count").asInt()));
    org.junit.jupiter.api.Assertions.assertEquals(
        Map.of("advisory_council", 1, "untrusted_candidate_claim", 1), excludedCounts);
    read(result).get("rankings").forEach(group -> {
      String tier = group.get("trustTier").asText();
      assertFalse(tier.equals("advisory_council") || tier.equals("untrusted_candidate_claim"));
    });

    mvc.perform(get("/api/v1/scores/rankings?taskName=interval_scheduling_qaoa&trustTier=local_simulator"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.rankings", hasSize(1)))
        .andExpect(jsonPath("$.rankings[0].trustTier").value("local_simulator"));

    mvc.perform(get("/api/v1/scores/summary?taskName=interval_scheduling_qaoa"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.totalScores").value(6))
        .andExpect(jsonPath("$.byTrustTier", hasSize(5)));
  }

  @Test
  void scoreInvariantsCoverHashesOptimalityDirectionReplayAndLocalRefusals() throws Exception {
    Map<String, Object> candidateMissingHash = scoreBody(
        uniqueKey("s1"), "cand", "untrusted_candidate_claim", 10.0);
    candidateMissingHash.put("subjectKind", "candidate");
    expect422(candidateMissingHash, "/api/v1/scores");

    Map<String, Object> rescoreNoHash = scoreBody(uniqueKey("s2"), "trusted", "trusted_rescore", 23.0);
    expect422(rescoreNoHash, "/api/v1/scores");

    Map<String, Object> rescoreOnLocal = scoreBody(uniqueKey("s3"), "trusted", "trusted_rescore", 23.0);
    rescoreOnLocal.put("scorerSha256", SHA_B);
    expect422(rescoreOnLocal, "/api/v1/scores");

    Map<String, Object> simulatorExec = scoreBody(uniqueKey("s4"), "sim", "local_simulator", 22.0);
    simulatorExec.put("executionAllowed", true);
    simulatorExec.put("candidateCodeExecuted", true);
    expect422(simulatorExec, "/api/v1/scores");

    Map<String, Object> qpu = scoreBody(uniqueKey("s5"), "sim", "local_simulator", 22.0);
    qpu.put("quantumHardwareUsed", true);
    expect422(qpu, "/api/v1/scores");

    Map<String, Object> unknownRun = scoreBody(uniqueKey("s6"), "sim", "local_simulator", 22.0);
    unknownRun.put("runId", UUID.randomUUID().toString());
    mvc.perform(post("/api/v1/scores").content(json(unknownRun)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.code").value("unknown_reference"));

    Map<String, Object> maximize = scoreBody(uniqueKey("max"), "qaoa-p1", "local_simulator", 22.5);
    maximize.put("exactReference", 23.0);
    mvc.perform(post("/api/v1/scores").content(json(maximize)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated())
        .andExpect(jsonPath("$.optimalityGap").value(0.5));
    mvc.perform(post("/api/v1/scores").content(json(maximize)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.idempotentReplay").value(true));
    Map<String, Object> changed = new LinkedHashMap<>(maximize);
    changed.put("metricValue", 22.0);
    mvc.perform(post("/api/v1/scores").content(json(changed)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isConflict())
        .andExpect(jsonPath("$.code").value("idempotency_conflict"));

    Map<String, Object> minimize = scoreBody(uniqueKey("min"), "heuristic", "classical_heuristic", 3.5);
    minimize.put("metricName", "wall_ms");
    minimize.put("direction", "minimize");
    minimize.put("exactReference", 2.0);
    mvc.perform(post("/api/v1/scores").content(json(minimize)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated())
        .andExpect(jsonPath("$.optimalityGap").value(1.5));
    Map<String, Object> faster = new LinkedHashMap<>(minimize);
    faster.put("idempotencyKey", uniqueKey("min2"));
    faster.put("subjectId", "faster-heuristic");
    faster.put("metricValue", 2.5);
    recordScore(faster, 201);
    mvc.perform(get("/api/v1/scores/rankings?taskName=interval_scheduling_qaoa&metricName=wall_ms"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.rankings[0].items[0].subjectId").value("faster-heuristic"))
        .andExpect(jsonPath("$.rankings[0].items[1].subjectId").value("heuristic"));
  }

  @Test
  void councilSessionsAreAdvisoryIdempotentAndGateBound() throws Exception {
    String key = uniqueKey("council");
    Map<String, Object> body = councilBody(key);
    body.put("vetoedBy", List.of("scientist", "critic"));
    MvcResult created = mvc.perform(post("/api/v1/council/sessions")
            .content(json(body)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated())
        .andExpect(jsonPath("$.verdict").value("revise"))
        .andExpect(jsonPath("$.consensusIsAdvisory").value(true))
        .andExpect(jsonPath("$.vetoedBy[0]").value("critic"))
        .andExpect(jsonPath("$.vetoedBy[1]").value("scientist"))
        .andReturn();
    String id = read(created).get("id").asText();

    // Veto order normalizes to sorted seat ids, so reordering alone is an identical replay.
    Map<String, Object> reordered = new LinkedHashMap<>(body);
    reordered.put("vetoedBy", List.of("critic", "scientist"));
    mvc.perform(post("/api/v1/council/sessions")
            .content(json(reordered)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.idempotentReplay").value(true))
        .andExpect(jsonPath("$.id").value(id));

    Map<String, Object> changed = new LinkedHashMap<>(body);
    changed.put("summary", "Different summary under the same key.");
    mvc.perform(post("/api/v1/council/sessions")
            .content(json(changed)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isConflict());

    Map<String, Object> approvedWithVeto = councilBody(uniqueKey("cv1"));
    approvedWithVeto.put("verdict", "approve_local");
    approvedWithVeto.put("vetoedBy", List.of("critic"));
    expect422(approvedWithVeto, "/api/v1/council/sessions");

    Map<String, Object> gateEscalation = councilBody(uniqueKey("cv2"));
    gateEscalation.put("readinessExecutionAllowed", true);
    expect422(gateEscalation, "/api/v1/council/sessions");

    Map<String, Object> duplicateVeto = councilBody(uniqueKey("cv3"));
    duplicateVeto.put("vetoedBy", List.of("critic", "critic"));
    mvc.perform(post("/api/v1/council/sessions")
            .content(json(duplicateVeto)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest());

    mvc.perform(get("/api/v1/council/sessions?taskName=interval_scheduling_qaoa"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$", hasSize(1)))
        .andExpect(jsonPath("$[0].transcript").doesNotExist());
    mvc.perform(get("/api/v1/council/sessions/{id}", id))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.transcript.schema").value("studio.council/v1"));
  }

  @Test
  void secretFieldsTokenTextAndUnknownFieldsAreRejectedWithoutEchoingSecrets() throws Exception {
    String secret = "sk-abcdefghij0123456789TOPSECRET";
    Map<String, Object> tokenInEvidence = scoreBody(uniqueKey("sec1"), "sim", "local_simulator", 1.0);
    tokenInEvidence.put("evidence", "leaked " + secret);
    MvcResult rejected = mvc.perform(post("/api/v1/scores")
            .content(json(tokenInEvidence)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value("credential_rejected"))
        .andReturn();
    assertFalse(rejected.getResponse().getContentAsString().contains(secret));

    Map<String, Object> council = councilBody(uniqueKey("sec2"));
    council.put("transcript", Map.of("schema", "studio.council/v1", "context", Map.of("apiKey", secret)));
    MvcResult nested = mvc.perform(post("/api/v1/council/sessions")
            .content(json(council)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value("credential_rejected"))
        .andReturn();
    assertFalse(nested.getResponse().getContentAsString().contains(secret));

    mvc.perform(get("/api/v1/ledger").header("Authorization", "Bearer " + secret))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value("credential_rejected"));

    Map<String, Object> unknownField = runBody(uniqueKey("sec3"));
    unknownField.put("unexpected", 1);
    mvc.perform(post("/api/v1/runs").content(json(unknownField)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value("invalid_request"));

    mvc.perform(post("/api/v1/runs").content(json(runBody(uniqueKey("sec4"))) + " {}")
            .contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest());

    String badTier = json(scoreBody(uniqueKey("sec5"), "sim", "local_simulator", 1.0))
        .replace("\"local_simulator\"", "\"" + secret + "\"");
    MvcResult badEnum = mvc.perform(post("/api/v1/scores").content(badTier).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.code").value("invalid_request"))
        .andReturn();
    assertFalse(badEnum.getResponse().getContentAsString().contains(secret));
  }

  @Test
  void queryAllowlistHttpMethodsMediaTypesAndTranscriptSizeAreBounded() throws Exception {
    for (String query : new String[] {"limit=0", "limit=201", "limit=abc", "unknown=1", "limit=5&limit=6"}) {
      mvc.perform(get("/api/v1/scores?" + query))
          .andExpect(status().isBadRequest())
          .andExpect(jsonPath("$.code").value("invalid_request"));
    }
    mvc.perform(delete("/api/v1/runs"))
        .andExpect(status().isMethodNotAllowed())
        .andExpect(header().exists("Allow"))
        .andExpect(jsonPath("$.code").value("method_not_allowed"));
    mvc.perform(post("/api/v1/runs").content("hello").contentType(MediaType.TEXT_PLAIN))
        .andExpect(status().isUnsupportedMediaType())
        .andExpect(jsonPath("$.code").value("unsupported_media_type"));
    mvc.perform(get("/api/v1/does-not-exist"))
        .andExpect(status().isNotFound())
        .andExpect(jsonPath("$.code").value("not_found"));

    Map<String, Object> hugeTranscript = councilBody(uniqueKey("big"));
    hugeTranscript.put("transcript", Map.of("schema", "studio.council/v1", "notes", "x".repeat(240_100)));
    mvc.perform(post("/api/v1/council/sessions")
            .content(json(hugeTranscript)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isPayloadTooLarge())
        .andExpect(jsonPath("$.code").value("payload_too_large"));
  }

  @Test
  void generatedOpenApiDocumentsSidecarRoutesAndErrorComponents() throws Exception {
    mvc.perform(get("/v3/api-docs"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.openapi").value("3.0.1"))
        .andExpect(jsonPath("$.paths['/api/v1/servers']").exists())
        .andExpect(jsonPath("$.paths['/api/v1/runs']").exists())
        .andExpect(jsonPath("$.paths['/api/v1/scores/rankings']").exists())
        .andExpect(jsonPath("$.paths['/api/v1/scores/summary']").exists())
        .andExpect(jsonPath("$.paths['/api/v1/health/summary']").exists())
        .andExpect(jsonPath("$.paths['/api/v1/council/sessions']").exists())
        .andExpect(jsonPath("$.components.schemas.ApiError").exists())
        .andExpect(jsonPath("$.components.responses.IdempotencyConflict").exists());
  }

  // -- helpers -----------------------------------------------------------

  private void expect422(Map<String, Object> body, String path) throws Exception {
    mvc.perform(post(path).content(json(body)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.code").value("domain_invariant_violation"));
  }

  private void registerServer(String key) throws Exception {
    mvc.perform(put("/api/v1/servers/{key}", key)
            .content(json(serverBody(key))).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated());
  }

  private String recordRun(Map<String, Object> body) throws Exception {
    MvcResult result = mvc.perform(post("/api/v1/runs").content(json(body)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated())
        .andReturn();
    return read(result).get("id").asText();
  }

  private void recordScore(Map<String, Object> body, int expectedStatus) throws Exception {
    mvc.perform(post("/api/v1/scores").content(json(body)).contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().is(expectedStatus));
  }

  private static String uniqueKey(String prefix) {
    return prefix + ":" + UUID.randomUUID().toString().replace("-", "");
  }

  private String json(Object value) throws Exception {
    return mapper.writeValueAsString(value);
  }

  private JsonNode read(MvcResult result) throws Exception {
    return mapper.readTree(result.getResponse().getContentAsByteArray());
  }

  private static Map<String, Object> serverBody(String key) {
    Map<String, Object> body = new LinkedHashMap<>();
    body.put("serverKey", key);
    body.put("kind", "spring_score_service");
    body.put("displayName", "Score sidecar");
    body.put("baseUrl", "http://127.0.0.1:8081");
    body.put("status", "online");
    return body;
  }

  private static Map<String, Object> runBody(String key) {
    Map<String, Object> body = new LinkedHashMap<>();
    body.put("idempotencyKey", key);
    body.put("runKind", "solve");
    body.put("taskName", "interval_scheduling_qaoa");
    body.put("status", "ok");
    body.put("durationMs", 25L);
    body.put("latencyBudgetMs", 50L);
    body.put("workVerified", true);
    body.put("limiter", "single observed run; not a benchmark");
    return body;
  }

  private static Map<String, Object> scoreBody(String key, String subject, String tier, double value) {
    Map<String, Object> body = new LinkedHashMap<>();
    body.put("idempotencyKey", key);
    body.put("subjectKind", "solver");
    body.put("subjectId", subject);
    body.put("taskName", "interval_scheduling_qaoa");
    body.put("metricName", "objective");
    body.put("metricValue", value);
    body.put("direction", "maximize");
    body.put("trustTier", tier);
    body.put("sampleCount", 1);
    body.put("backend", "local-cpu");
    body.put("configSha256", SHA_A);
    body.put("evidence", "Deterministic offline fixture.");
    body.put("limiter", "bounded 8-job instance");
    return body;
  }

  private static Map<String, Object> councilBody(String key) {
    Map<String, Object> body = new LinkedHashMap<>();
    body.put("idempotencyKey", key);
    body.put("taskName", "interval_scheduling_qaoa");
    body.put("mode", "offline_deterministic");
    body.put("verdict", "revise");
    body.put("taskSha256", SHA_A);
    body.put("readinessExecutionAllowed", false);
    body.put("consensusScore", 0.5);
    body.put("vetoedBy", List.of("critic"));
    body.put("summary", "Advisory only: single-run simulation is not a benchmark.");
    body.put("transcript", Map.of(
        "schema", "studio.council/v1",
        "consensusIsAdvisory", true,
        "safety", Map.of("executionAllowed", false)));
    return body;
  }
}
