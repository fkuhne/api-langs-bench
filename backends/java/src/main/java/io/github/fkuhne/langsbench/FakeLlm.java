package io.github.fkuhne.langsbench;

import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.Set;
import java.util.StringTokenizer;
import java.util.function.Consumer;
import org.jspecify.annotations.Nullable;
import tools.jackson.core.type.TypeReference;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * The in-process fake: the contract's tokens, wrapping around, each at its time
 * (contract/README.md#the-fakes).
 */
final class FakeLlm implements Llm {
  /** The model the fake says it is. */
  private static final String MODEL = "fake";

  private static final Set<Integer> STATUSES = Set.of(429, 502, 503, 504);

  private final FakeSettings settings;
  private final List<String> tokens;

  FakeLlm(FakeSettings settings, List<String> tokens) {
    this.settings = settings;
    this.tokens = List.copyOf(tokens);
  }

  /** The tokens in the file at `path`, in order. */
  static List<String> loadTokens(Path path, JsonMapper json) {
    List<String> tokens = json.readValue(path.toFile(), new TypeReference<>() {});
    if (tokens.isEmpty() || tokens.contains("")) {
      throw new IllegalArgumentException(path + ": no tokens, or an empty one");
    }
    return tokens;
  }

  /** The failure `fake_error` asks for, and the token it takes the place of. */
  private record Failure(ServiceException error, int at) {}

  /** What one request gets: how many tokens, how it ends, and where it fails, if it does. */
  private record Answer(int tokens, StreamPart.Done end, @Nullable Failure failure) {}

  @Override
  public Completion complete(ChatRequest request) {
    long start = System.nanoTime();
    Answer answer = answer(request);
    if (answer.failure() instanceof Failure(ServiceException error, int at)) {
      waitFor(start, at);
      throw error;
    }
    int reasoning = settings.reasoningTokens();
    waitFor(start, reasoning + answer.tokens() - 1);
    StreamPart.Done end = answer.end();
    return new Completion(
        text(answer.tokens()),
        reasoning > 0 ? text(reasoning) : null,
        end.model(),
        end.finishReason(),
        end.usage());
  }

  @Override
  public void stream(ChatRequest request, Consumer<StreamPart> parts) {
    long start = System.nanoTime();
    Answer answer = answer(request);
    int reasoning = settings.reasoningTokens();
    Failure failure = answer.failure();
    int made = failure == null ? reasoning + answer.tokens() : failure.at();
    for (int index = 0; index < made; index++) {
      waitFor(start, index);
      parts.accept(
          index < reasoning
              ? new StreamPart.Reasoning(token(index))
              : new StreamPart.Token(token(index - reasoning)));
    }
    if (failure != null) {
      waitFor(start, failure.at());
      throw failure.error();
    }
    parts.accept(answer.end());
  }

  /** Always: the fake has nothing to wait for. */
  @Override
  public boolean ready() {
    return true;
  }

  /** It has nothing to release. */
  @Override
  public void close() {}

  /**
   * Waits until the token at `index` is due, counting the reasoning and the answer together; not at
   * all once its time has passed, so delays don't add up.
   */
  private void waitFor(long start, int index) {
    long due = settings.firstTokenMs() + index * settings.tokenGapMs();
    Duration left = Duration.ofMillis(due).minusNanos(System.nanoTime() - start);
    if (left.isPositive()) {
      try {
        Thread.sleep(left);
      } catch (InterruptedException _) {
        Thread.currentThread().interrupt();
        throw new ServiceException(503, "The backend is stopping");
      }
    }
  }

  private String token(int index) {
    return tokens.get(index % tokens.size());
  }

  private String text(int count) {
    StringBuilder text = new StringBuilder();
    for (int index = 0; index < count; index++) {
      text.append(token(index));
    }
    return text.toString();
  }

  private Answer answer(ChatRequest request) {
    int length = settings.answerTokens();
    long limit = whole(request.options().path("max_tokens"));
    boolean cut = limit >= 1 && limit < length;
    int count = cut ? (int) limit : length;
    int made = settings.reasoningTokens() + count;
    // Words are separated by these four characters alone.
    int prompt =
        request.messages().stream()
            .mapToInt(message -> new StringTokenizer(message.content(), " \t\n\r").countTokens())
            .sum();
    var usage = new Completion.Usage(prompt, made, (long) prompt + made);
    var end = new StreamPart.Done(MODEL, cut ? "length" : "stop", usage);
    return new Answer(count, end, failure(request.options().path("fake_error"), made));
  }

  /**
   * A JSON whole number, 0 or more: 5, but not 5.0, "5" or true; -1 for anything else. One too
   * large is the largest.
   */
  private static long whole(JsonNode value) {
    if (!value.isIntegralNumber() || value.bigIntegerValue().signum() < 0) {
      return -1;
    }
    return value.canConvertToLong() ? value.longValue() : Long.MAX_VALUE;
  }

  /**
   * The failure `spec` asks for. A malformed one fails at once, with 502, as an upstream refuses a
   * parameter it doesn't accept.
   */
  private static @Nullable Failure failure(JsonNode spec, int tokens) {
    if (spec.isMissingNode() || spec.isNull()) {
      return null;
    }
    if (!spec.isObject()) {
      throw refused("it must be an object");
    }
    int status = (int) Math.min(whole(spec.path("status")), Integer.MAX_VALUE);
    if (!STATUSES.contains(status)) {
      throw refused("status must be 429, 502, 503 or 504");
    }
    long after = spec.has("after_tokens") ? whole(spec.path("after_tokens")) : 0;
    if (after < 0) {
      throw refused("after_tokens must be 0 or more");
    }
    String detail = "The fake failed with " + status + ", as fake_error asked";
    return new Failure(new ServiceException(status, detail), (int) Math.min(after, tokens));
  }

  private static ServiceException refused(String reason) {
    return new ServiceException(502, "The fake refused fake_error: " + reason);
  }
}
