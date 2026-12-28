package io.github.fkuhne.langsbench;

import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URI;

/** Asks a running backend whether it's ready, for Compose, without starting Spring. */
final class Healthcheck {
  /** How long it waits, for the connection and then for the answer, in milliseconds. */
  private static final int TIMEOUT_MS = 4000;

  private Healthcheck() {}

  /** Whether the backend at `url` says it's ready. */
  static boolean isReady(String url) {
    try {
      var connection =
          (HttpURLConnection) URI.create(url + "/api/health/ready").toURL().openConnection();
      connection.setConnectTimeout(TIMEOUT_MS);
      connection.setReadTimeout(TIMEOUT_MS);
      return connection.getResponseCode() == 200;
    } catch (IOException _) {
      return false;
    }
  }
}
