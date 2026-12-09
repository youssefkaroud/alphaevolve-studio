package org.alphaevolve.studio.scores.config;

import com.fasterxml.jackson.core.JsonFactory;
import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.MapperFeature;
import org.springframework.boot.autoconfigure.jackson.Jackson2ObjectMapperBuilderCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * Bounded JSON parser depth/token/string/document sizes. Non-finite numbers stay
 * disabled; string-to-number/boolean and float-to-integer coercions are refused so
 * typed fields obey the same strict shapes as studio_ledger.domain.
 */
@Configuration
public class JacksonConfig {
  @Bean
  Jackson2ObjectMapperBuilderCustomizer studioJsonConstraints() {
    return builder -> {
      StreamReadConstraints constraints = StreamReadConstraints.builder()
          .maxNestingDepth(32)
          .maxNumberLength(64)
          .maxStringLength(1_200_000)
          .maxNameLength(128)
          .maxDocumentLength(1_600_000L)
          .build();
      builder.factory(JsonFactory.builder().streamReadConstraints(constraints).build());
      builder.featuresToDisable(
          MapperFeature.ALLOW_COERCION_OF_SCALARS,
          DeserializationFeature.ACCEPT_FLOAT_AS_INT);
    };
  }
}
