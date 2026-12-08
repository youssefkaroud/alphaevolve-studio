package org.alphaevolve.studio.scores.web;

import java.io.IOException;

/** Thrown by the bounded servlet stream when a chunked body exceeds max-body-bytes. */
public final class BodyLimitExceededException extends IOException {
  public BodyLimitExceededException() {
    super("Request body exceeds the configured byte limit.");
  }
}
