package io.github.fkuhne.langsbench;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * The in-process fake's settings, from the `FAKE_*` variables (contract/README.md#the-fakes). An
 * invalid one stops the start-up.
 *
 * @param answerTokens the answer's length when `max_tokens` doesn't cut it
 * @param reasoningTokens reasoning tokens before the answer
 * @param firstTokenMs milliseconds from the start to the first token
 * @param tokenGapMs milliseconds between one token and the next
 */
@ConfigurationProperties("fake")
public record FakeSettings(
    @DefaultValue("256") int answerTokens,
    @DefaultValue("0") int reasoningTokens,
    @DefaultValue("0") long firstTokenMs,
    @DefaultValue("0") long tokenGapMs) {

  public FakeSettings {
    check(answerTokens >= 1, "FAKE_ANSWER_TOKENS must be 1 or more");
    check(reasoningTokens >= 0, "FAKE_REASONING_TOKENS must be 0 or more");
    check(firstTokenMs >= 0, "FAKE_FIRST_TOKEN_MS must be 0 or more");
    check(tokenGapMs >= 0, "FAKE_TOKEN_GAP_MS must be 0 or more");
  }

  static void check(boolean valid, String rule) {
    if (!valid) {
      throw new IllegalArgumentException(rule);
    }
  }
}
