package org.alphaevolve.studio.scores;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.LinkedHashMap;
import java.util.Map;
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

/** A trusted label alone never opens execution or trusted_rescore; both evidence gates must pass. */
@SpringBootTest(properties = {
    "studio.scores.boundary=trusted",
    "studio.scores.trusted-scorer-ready=true",
    "studio.scores.isolation-integration-passed=false"
})
@AutoConfigureMockMvc
@ActiveProfiles("h2mem")
class TrustedBoundaryGateTest {
  @Autowired MockMvc mvc;
  @Autowired ObjectMapper mapper;
  @Autowired CouncilSessionRepository councils;
  @Autowired ModelScoreRepository scores;
  @Autowired ServiceRunRepository runs;
  @Autowired ServerInstanceRepository servers;

  @BeforeEach
  void clean() {
    councils.deleteAll();
    scores.deleteAll();
    runs.deleteAll();
    servers.deleteAll();
  }

  @Test
  void staysFailClosedUntilIsolationAlsoPasses() throws Exception {
    mvc.perform(get("/api/v1/health"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.boundary.mode").value("trusted"))
        .andExpect(jsonPath("$.boundary.trustedScorerReady").value(true))
        .andExpect(jsonPath("$.boundary.isolationIntegrationPassed").value(false))
        .andExpect(jsonPath("$.boundary.executionAllowed").value(false));

    Map<String, Object> rescore = rescoreBody("missing-isolation:0001");
    mvc.perform(post("/api/v1/scores").content(mapper.writeValueAsString(rescore))
            .contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.code").value("domain_invariant_violation"));

    Map<String, Object> run = runBody("missing-isolation:run01");
    run.put("executionAllowed", true);
    mvc.perform(post("/api/v1/runs").content(mapper.writeValueAsString(run))
            .contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isUnprocessableEntity())
        .andExpect(jsonPath("$.code").value("domain_invariant_violation"));
  }

  static Map<String, Object> rescoreBody(String key) {
    Map<String, Object> body = new LinkedHashMap<>();
    body.put("idempotencyKey", key);
    body.put("subjectKind", "candidate");
    body.put("subjectId", "candidate-alpha");
    body.put("taskName", "interval_scheduling_qaoa");
    body.put("metricName", "objective");
    body.put("metricValue", 23.0);
    body.put("direction", "maximize");
    body.put("trustTier", "trusted_rescore");
    body.put("backend", "independent-controller-scorer");
    body.put("candidateSha256", "c".repeat(64));
    body.put("scorerSha256", "b".repeat(64));
    body.put("configSha256", "a".repeat(64));
    body.put("evidence", "Controller-side rescore bound to immutable candidate and scorer hashes.");
    return body;
  }

  static Map<String, Object> runBody(String key) {
    Map<String, Object> body = new LinkedHashMap<>();
    body.put("idempotencyKey", key);
    body.put("runKind", "gated_evaluation");
    body.put("taskName", "interval_scheduling_qaoa");
    body.put("status", "ok");
    body.put("durationMs", 10L);
    body.put("workVerified", true);
    return body;
  }
}
