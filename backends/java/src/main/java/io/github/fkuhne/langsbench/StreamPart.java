package io.github.fkuhne.langsbench;

import org.jspecify.annotations.Nullable;
import tools.jackson.databind.PropertyNamingStrategies.SnakeCaseStrategy;
import tools.jackson.databind.annotation.JsonNaming;

/** One part of a streamed answer: its event's data. */
public sealed interface StreamPart {
  /** The next piece of the model's reasoning, which comes before the answer. */
  record Reasoning(String text) implements StreamPart {}

  /** The next piece of the answer. */
  record Token(String text) implements StreamPart {}

  /** The last part of a stream that ended normally. */
  @JsonNaming(SnakeCaseStrategy.class)
  record Done(String model, @Nullable String finishReason, Completion.@Nullable Usage usage)
      implements StreamPart {}

  /** The name of the event the contract's stream sends the part as. */
  default String event() {
    return switch (this) {
      case Reasoning _ -> "reasoning";
      case Token _ -> "token";
      case Done _ -> "done";
    };
  }
}
