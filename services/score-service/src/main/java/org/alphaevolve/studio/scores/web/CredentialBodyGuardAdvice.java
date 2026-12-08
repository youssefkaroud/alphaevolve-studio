package org.alphaevolve.studio.scores.web;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.lang.reflect.Type;
import org.alphaevolve.studio.scores.config.ScoreBoundaryProperties;
import org.alphaevolve.studio.scores.domain.PayloadGuard;
import org.springframework.core.MethodParameter;
import org.springframework.http.HttpInputMessage;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.servlet.mvc.method.annotation.RequestBodyAdviceAdapter;

/** Recursively scans every deserialized DTO (including nested maps/lists) for secret fields or token text. */
@RestControllerAdvice
public class CredentialBodyGuardAdvice extends RequestBodyAdviceAdapter {
  private final ObjectMapper mapper;
  private final PayloadGuard guard;
  private final ScoreBoundaryProperties properties;

  public CredentialBodyGuardAdvice(
      ObjectMapper mapper, PayloadGuard guard, ScoreBoundaryProperties properties) {
    this.mapper = mapper;
    this.guard = guard;
    this.properties = properties;
  }

  @Override
  public boolean supports(MethodParameter methodParameter, Type targetType,
      Class<? extends HttpMessageConverter<?>> converterType) {
    Class<?> declaring = methodParameter.getContainingClass();
    return declaring.getPackageName().startsWith("org.alphaevolve.studio.scores.web");
  }

  @Override
  public Object afterBodyRead(Object body, HttpInputMessage inputMessage, MethodParameter parameter,
      Type targetType, Class<? extends HttpMessageConverter<?>> converterType) {
    guard.guardTree(mapper.valueToTree(body), "$", properties.getMaxTranscriptBytes());
    return body;
  }
}
