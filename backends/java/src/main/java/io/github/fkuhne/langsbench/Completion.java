package io.github.fkuhne.langsbench;

import org.jspecify.annotations.Nullable;
import tools.jackson.databind.PropertyNamingStrategies.SnakeCaseStrategy;
import tools.jackson.databind.annotation.JsonNaming;

/** A whole answer, with the model's reasoning when it shows it. */
@JsonNaming(SnakeCaseStrategy.class)
public record Completion(
    String content,
    @Nullable String reasoning,
    String model,
    @Nullable String finishReason,
    @Nullable Usage usage) {

  /** The tokens one answer used, as the upstream counts them. */
  @JsonNaming(SnakeCaseStrategy.class)
  public record Usage(long promptTokens, long completionTokens, long totalTokens) {}
}
