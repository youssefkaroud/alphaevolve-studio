package org.alphaevolve.studio.scores.web;

import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

@Configuration
public class WebConfig implements WebMvcConfigurer {
  private final QueryGuard queryGuard;

  public WebConfig(QueryGuard queryGuard) {
    this.queryGuard = queryGuard;
  }

  @Override
  public void addInterceptors(InterceptorRegistry registry) {
    registry.addInterceptor(queryGuard).addPathPatterns("/api/v1/**");
  }
}
