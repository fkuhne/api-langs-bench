package io.github.fkuhne.langsbench;

import static java.nio.charset.StandardCharsets.UTF_8;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.InterruptedIOException;
import java.io.UncheckedIOException;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Consumer;
import org.apache.hc.client5.http.classic.methods.HttpPost;
import org.apache.hc.client5.http.config.ConnectionConfig;
import org.apache.hc.client5.http.config.RequestConfig;
import org.apache.hc.client5.http.impl.classic.CloseableHttpClient;
import org.apache.hc.client5.http.impl.classic.HttpClients;
import org.apache.hc.client5.http.impl.io.PoolingHttpClientConnectionManagerBuilder;
import org.apache.hc.core5.http.ClassicHttpResponse;
import org.apache.hc.core5.http.ContentType;
import org.apache.hc.core5.http.HttpHeaders;
import org.apache.hc.core5.http.io.entity.ByteArrayEntity;
import org.apache.hc.core5.http.io.entity.EntityUtils;
import org.apache.hc.core5.util.Timeout;
import org.jspecify.annotations.Nullable;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.PropertyNamingStrategies.SnakeCaseStrategy;
import tools.jackson.databind.annotation.JsonNaming;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.ObjectNode;

/**
 * The upstream client: `POST {LLM_BASE_URL}/chat/completions` of an OpenAI-compatible chat API,
 * whole or streamed, with Apache HttpClient (contract/README.md#the-upstream, spec/decisions/0038).
 * It sends the caller's parameters as given, and adds none of its own.
 */
final class UpstreamLlm implements Llm {
  /** How long a readiness check waits at most, or the setting's timeout if that's shorter. */
  private static final Duration READINESS_TIMEOUT = Duration.ofSeconds(5);

  /** How a stream says it has ended. */
  private static final String DONE = "[DONE]";

  /** How the upstream is named in an error's detail. */
  private static final String SERVICE = "The LLM endpoint";

  /** How much of the upstream's own reason an error's detail carries. */
  private static final int REASON_CHARACTERS = 200;

  private final CloseableHttpClient http;
  private final JsonMapper json;
  private final LlmSettings settings;
  private final String url;

  UpstreamLlm(LlmSettings settings, JsonMapper json) {
    this.settings = settings;
    this.json = json;
    this.url = settings.baseUrl().toString().replaceAll("/+$", "") + "/chat/completions";
    // Each wait is bounded, not the whole answer, which would cut a long stream.
    Timeout timeout = Timeout.of(settings.timeout());
    var connections =
        PoolingHttpClientConnectionManagerBuilder.create()
            .setMaxConnTotal(settings.maxConnections())
            .setMaxConnPerRoute(settings.maxConnections())
            .setDefaultConnectionConfig(
                ConnectionConfig.custom()
                    .setConnectTimeout(timeout)
                    .setSocketTimeout(timeout)
                    .build())
            .build();
    this.http =
        HttpClients.custom()
            .setConnectionManager(connections)
            .setDefaultRequestConfig(
                RequestConfig.custom()
                    .setConnectionRequestTimeout(timeout)
                    .setResponseTimeout(timeout)
                    .build())
            .disableAutomaticRetries()
            .disableRedirectHandling()
            .disableCookieManagement()
            .disableContentCompression()
            .build();
  }

  /**
   * What a message or a delta carries. Servers put the model's reasoning under two names: llama.cpp
   * and DeepSeek use the first, Ollama and OpenRouter the second.
   */
  @JsonIgnoreProperties(ignoreUnknown = true)
  @JsonNaming(SnakeCaseStrategy.class)
  private record Texts(
      @Nullable String content, @Nullable String reasoningContent, @Nullable String reasoning) {
    @Nullable String thought() {
      String first = notEmpty(reasoningContent);
      return first == null ? notEmpty(reasoning) : first;
    }
  }

  @JsonIgnoreProperties(ignoreUnknown = true)
  @JsonNaming(SnakeCaseStrategy.class)
  private record Choice(
      @Nullable String finishReason, @Nullable Texts message, @Nullable Texts delta) {}

  /** The tokens an answer used. llama.cpp adds details the contract doesn't carry. */
  @JsonIgnoreProperties(ignoreUnknown = true)
  @JsonNaming(SnakeCaseStrategy.class)
  private record Counts(
      @Nullable Long promptTokens, @Nullable Long completionTokens, @Nullable Long totalTokens) {
    /** The three counts, when the upstream gives all three. */
    static Completion.@Nullable Usage all(@Nullable Counts counts) {
      return counts == null
              || counts.promptTokens == null
              || counts.completionTokens == null
              || counts.totalTokens == null
          ? null
          : new Completion.Usage(counts.promptTokens, counts.completionTokens, counts.totalTokens);
    }
  }

  /**
   * A whole answer, or one chunk of a stream, whose `error` is set when the upstream fails.
   *
   * <p>Here and in the records above, the fields the backend doesn't read are named as ignored:
   * Jackson would otherwise keep a copy of each until the record is made, for every token.
   */
  @JsonIgnoreProperties(ignoreUnknown = true)
  private record Answer(
      @Nullable JsonNode error,
      @Nullable String model,
      @Nullable Counts usage,
      @JsonProperty("choices") @Nullable List<Choice> choices) {
    @Nullable Choice choice() {
      return choices == null || choices.isEmpty() ? null : choices.getFirst();
    }
  }

  @Override
  public Completion complete(ChatRequest request) {
    try (ClassicHttpResponse response = send(post(call(request)))) {
      byte[] body = EntityUtils.toByteArray(response.getEntity());
      if (!succeeded(response)) {
        throw statusError(response.getCode(), body);
      }
      Answer answer = read(body);
      Choice choice = answer.choice();
      Texts message = choice == null ? null : choice.message();
      if (choice == null || message == null) {
        throw unreadable();
      }
      return new Completion(
          message.content() == null ? "" : message.content(),
          message.thought(),
          or(notEmpty(answer.model()), settings.model()),
          notEmpty(choice.finishReason()),
          Counts.all(answer.usage()));
    } catch (IOException error) {
      throw failed(error);
    }
  }

  @Override
  public void stream(ChatRequest request, Consumer<StreamPart> parts) {
    ObjectNode call = call(request).put("stream", true);
    // The usage comes in a last chunk without choices.
    call.putObject("stream_options").put("include_usage", true);
    HttpPost post = post(call);
    try (ClassicHttpResponse response = send(post)) {
      if (!succeeded(response)) {
        throw statusError(response.getCode(), EntityUtils.toByteArray(response.getEntity()));
      }
      try {
        parts.accept(relay(response, parts));
      } catch (IOException | RuntimeException error) {
        // It closes the connection, which stops the model. Closing the response alone would first
        // read the rest of the answer.
        post.abort();
        throw error;
      }
    } catch (IOException error) {
      throw failed(error);
    }
  }

  /** Gives `parts` each piece of text a stream sends, and returns its end. */
  private StreamPart.Done relay(ClassicHttpResponse response, Consumer<StreamPart> parts)
      throws IOException {
    String model = settings.model();
    String finishReason = null;
    Completion.Usage usage = null;
    var lines = new BufferedReader(new InputStreamReader(response.getEntity().getContent(), UTF_8));
    boolean done = false;
    for (String line = lines.readLine(); line != null; line = lines.readLine()) {
      // After [DONE] it reads on: HTTP/1.1 uses a connection again only once its answer is read to
      // the end, which comes just after.
      if (done || !line.startsWith("data:")) {
        continue;
      }
      String data = line.substring("data:".length()).strip();
      if (data.equals(DONE)) {
        done = true;
        continue;
      }
      Answer chunk = read(data.getBytes(UTF_8));
      JsonNode error = chunk.error();
      if (error != null && !error.isNull()) {
        throw streamError(error);
      }
      model = or(notEmpty(chunk.model()), model);
      Completion.Usage counts = Counts.all(chunk.usage());
      usage = counts == null ? usage : counts;
      Choice choice = chunk.choice();
      if (choice == null) {
        continue;
      }
      String reason = notEmpty(choice.finishReason());
      finishReason = reason == null ? finishReason : reason;
      Texts delta = choice.delta();
      if (delta == null) {
        continue;
      }
      String thought = delta.thought();
      if (thought != null) {
        parts.accept(new StreamPart.Reasoning(thought));
      }
      String text = notEmpty(delta.content());
      if (text != null) {
        parts.accept(new StreamPart.Token(text));
      }
    }
    return new StreamPart.Done(model, finishReason, usage);
  }

  /**
   * Tries a completion of one token, as ai-bootstrap does: a server can list its model before it
   * can serve it. A 400 counts as ready: the upstream answered, and refused only the check's own
   * max_tokens.
   */
  @Override
  public boolean ready() {
    ObjectNode call = json.createObjectNode().put("model", settings.model()).put("max_tokens", 1);
    call.putArray("messages").addObject().put("role", "user").put("content", "ping");
    HttpPost request = post(call);
    var check =
        new FutureTask<Boolean>(() -> {
          try (ClassicHttpResponse response = send(request)) {
            // Read to the end, so the connection can be used again.
            EntityUtils.consume(response.getEntity());
            return succeeded(response) || response.getCode() == 400;
          }
        });
    Thread.ofVirtual().start(check);
    Duration timeout = settings.timeout();
    long wait = Math.min(READINESS_TIMEOUT.toMillis(), timeout.toMillis());
    try {
      return check.get(wait, TimeUnit.MILLISECONDS);
    } catch (InterruptedException _) {
      Thread.currentThread().interrupt();
      return false;
    } catch (ExecutionException | TimeoutException _) {
      request.abort();
      return false;
    }
  }

  @Override
  public void close() {
    try {
      http.close();
    } catch (IOException error) {
      throw new UncheckedIOException(error);
    }
  }

  /**
   * The body sent to the upstream. The parameters can't hold the other fields: they're reserved.
   */
  private ObjectNode call(ChatRequest request) {
    ObjectNode call = json.createObjectNode();
    call.setAll(request.options());
    call.put("model", settings.model());
    call.set("messages", json.valueToTree(request.messages()));
    return call;
  }

  private HttpPost post(ObjectNode call) {
    var request = new HttpPost(url);
    request.setHeader(HttpHeaders.AUTHORIZATION, "Bearer " + settings.apiKey());
    request.setEntity(
        new ByteArrayEntity(json.writeValueAsBytes(call), ContentType.APPLICATION_JSON));
    return request;
  }

  private ClassicHttpResponse send(HttpPost request) throws IOException {
    return http.executeOpen(null, request, null);
  }

  private Answer read(byte[] data) {
    try {
      Answer answer = json.readValue(data, Answer.class);
      if (answer != null) {
        return answer;
      }
    } catch (JacksonException _) {
      // It isn't the API's, as below.
    }
    throw unreadable();
  }

  private static boolean succeeded(ClassicHttpResponse response) {
    return response.getCode() >= 200 && response.getCode() < 300;
  }

  private static @Nullable String notEmpty(@Nullable String text) {
    return text == null || text.isEmpty() ? null : text;
  }

  private static String or(@Nullable String text, String otherwise) {
    return text == null ? otherwise : text;
  }

  /**
   * The error a request that got no whole answer is: a timeout, for a connection or for the next
   * piece, or an upstream that can't be reached.
   */
  private static ServiceException failed(IOException error) {
    return error instanceof InterruptedIOException
        ? new ServiceException(504, SERVICE + " didn't answer in time.")
        : new ServiceException(503, SERVICE + " can't be reached.");
  }

  /** The upstream answered something that isn't the API's answer. */
  private static ServiceException unreadable() {
    return new ServiceException(502, SERVICE + " sent an answer the backend can't read.");
  }

  /**
   * The error a failed answer is: rate-limited for a 429; unavailable while the upstream is down;
   * any other status a refusal, with its reason.
   */
  private ServiceException statusError(int status, byte[] body) {
    return switch (status) {
      case 429 -> new ServiceException(429, SERVICE + " is rate-limiting requests.");
      case 502, 503, 504, 529 ->
          new ServiceException(503, SERVICE + " failed with status " + status + reason(body));
      default ->
          new ServiceException(
              502, SERVICE + " refused the request with status " + status + reason(body));
    };
  }

  /**
   * The error an `error` object inside a stream is, by its code. Without a whole number as its
   * code, it's a refusal.
   */
  private ServiceException streamError(JsonNode error) {
    byte[] body = json.writeValueAsBytes(json.createObjectNode().set("error", error));
    JsonNode code = error.path("code");
    return code.isInt()
        ? statusError(code.intValue(), body)
        : new ServiceException(502, SERVICE + " failed inside its stream" + reason(body));
  }

  /**
   * The upstream's own reason in an error's body: ": reason", or "." when it gives none. It reads
   * OpenAI's {"error": {"message": …}}, a plain {"error": …} and {"detail": …}.
   */
  private String reason(byte[] body) {
    try {
      JsonNode fields = json.readTree(body);
      JsonNode found = fields.path(fields.has("error") ? "error" : "detail");
      String text = found.path("message").asString(found.asString("")).strip();
      return text.isEmpty()
          ? "."
          : ": " + text.substring(0, Math.min(text.length(), REASON_CHARACTERS));
    } catch (JacksonException _) {
      return ".";
    }
  }
}
