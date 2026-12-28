package io.github.fkuhne.langsbench;

import java.net.URI;
import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * The upstream's settings, from the `LLM_*` variables (contract/README.md#settings). An invalid one
 * stops the start-up.
 *
 * @param provider where the answers come from
 * @param baseUrl where the upstream's API is
 * @param model the model asked for
 * @param apiKey the upstream's key
 * @param timeoutSeconds how long to wait while nothing arrives from the upstream
 * @param maxConnections how many connections to open at most, and to keep idle
 */
@ConfigurationProperties("llm")
public record LlmSettings(
    @DefaultValue("fake") Provider provider,
    @DefaultValue("http://fake-server:8080/v1") URI baseUrl,
    @DefaultValue("local") String model,
    @DefaultValue("local") String apiKey,
    @DefaultValue("300") double timeoutSeconds,
    @DefaultValue("10000") int maxConnections) {

  /** Where the answers come from: the fake inside this process, or the upstream. */
  public enum Provider {
    FAKE,
    OPENAI_COMPATIBLE
  }

  public LlmSettings {
    String scheme = baseUrl.getScheme();
    boolean web = "http".equals(scheme) || "https".equals(scheme);
    FakeSettings.check(
        web && baseUrl.getHost() != null, "LLM_BASE_URL must be an http or https URL");
    FakeSettings.check(!model.isEmpty(), "LLM_MODEL must not be empty");
    FakeSettings.check(!apiKey.isEmpty(), "LLM_API_KEY must not be empty");
    FakeSettings.check(
        timeoutSeconds > 0 && Double.isFinite(timeoutSeconds),
        "LLM_TIMEOUT_SECONDS must be a number above 0");
    FakeSettings.check(maxConnections >= 1, "LLM_MAX_CONNECTIONS must be 1 or more");
  }

  /** The timeout, to the millisecond. */
  Duration timeout() {
    return Duration.ofMillis(Math.max(1, Math.round(timeoutSeconds * 1000)));
  }
}
