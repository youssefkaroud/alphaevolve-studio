package org.alphaevolve.studio.scores;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;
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

/** When BOTH independent-scorer and isolation gates pass, hashed trusted rescores may be recorded. */
@SpringBootTest(properties = {
    "studio.scores.boundary=trusted",
    "studio.scores.trusted-scorer-ready=true",
    "studio.scores.isolation-integration-passed=true",
    "studio.scores.max-body-bytes=1024"
})
@AutoConfigureMockMvc
@ActiveProfiles("h2mem")
class ApprovedTrustedBoundaryTest {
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
  void acceptsHashedTrustedRescoreOnlyWhenBothGatesAreTrue() throws Exception {
    mvc.perform(get("/api/v1/health"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.boundary.executionAllowed").value(true));

    Map<String, Object> rescore = TrustedBoundaryGateTest.rescoreBody("approved:rescore:0001");
    mvc.perform(post("/api/v1/scores").content(mapper.writeValueAsString(rescore))
            .contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated())
        .andExpect(jsonPath("$.trustTier").value("trusted_rescore"))
        .andExpect(jsonPath("$.verified").value(true))
        .andExpect(jsonPath("$.rankable").value(true));

    Map<String, Object> run = TrustedBoundaryGateTest.runBody("approved:run:0001");
    mvc.perform(post("/api/v1/runs").content(mapper.writeValueAsString(run))
            .contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isCreated());
  }

  @Test
  void enforcesConfiguredMaxBodyBytes() throws Exception {
    Map<String, Object> run = TrustedBoundaryGateTest.runBody("oversize:run:0001");
    run.put("detail", "x".repeat(1500));
    mvc.perform(post("/api/v1/runs").content(mapper.writeValueAsString(run))
            .contentType(MediaType.APPLICATION_JSON))
        .andExpect(status().isPayloadTooLarge())
        .andExpect(jsonPath("$.code").value("payload_too_large"));
  }
}
