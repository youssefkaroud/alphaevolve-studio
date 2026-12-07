package org.alphaevolve.studio.client;

import java.net.URI;

/** Prints local readiness data; no credentials or provider calls are used. */
public final class StudioApiExample {
  private StudioApiExample() {}

  public static void main(String[] args) throws Exception {
    URI base = URI.create(args.length == 0 ? "http://127.0.0.1:8765" : args[0]);
    StudioApiClient client = new StudioApiClient(base);
    System.out.println(client.status());
    System.out.println(client.readiness());
    System.out.println("No API key was supplied to the Java client.");
  }
}
