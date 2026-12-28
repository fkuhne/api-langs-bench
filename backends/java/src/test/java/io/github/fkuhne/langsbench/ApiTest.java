package io.github.fkuhne.langsbench;

import static io.github.fkuhne.langsbench.Backend.asking;
import static io.github.fkuhne.langsbench.Backend.event;
import static io.github.fkuhne.langsbench.Backend.json;
import static java.nio.charset.StandardCharsets.UTF_8;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.net.http.HttpResponse.BodyHandlers;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

/** The contract's endpoints, answered by the in-process fake, over a real socket. */
class ApiTest {
  private static final String QUESTION =
      """
      {"messages": [{"role": "user", "content": "In one sentence, what is an LLM?"}],
       "parameters": {"max_tokens": 5}}\
      """;

  @Test
  void isAliveAndReady() throws Exception {
    try (var backend = new Backend()) {
      assertThat(backend.get("/api/health"))
          .isEqualTo(new Backend.Answer(200, json("{\"status\": \"ok\"}")));
      assertThat(backend.get("/api/health/ready"))
          .isEqualTo(
              new Backend.Answer(200, json("{\"status\": \"ok\", \"checks\": {\"llm\": \"ok\"}}")));
    }
  }

  @Test
  void theWholeAnswerIsTheContracts() throws Exception {
    try (var backend = new Backend("fake.reasoning-tokens=2")) {
      assertThat(backend.whole(QUESTION))
          .isEqualTo(
              new Backend.Answer(
                  200,
                  json(
                      """
                      {"content": "A backend in front of", "reasoning": "A backend",
                       "model": "fake", "finish_reason": "length",
                       "usage": {"prompt_tokens": 7, "completion_tokens": 7, "total_tokens": 14}}
                      """)));
    }
  }

  @Test
  void theStreamIsTheContracts() throws Exception {
    try (var backend = new Backend("fake.reasoning-tokens=1")) {
      var response = backend.post("/api/chat/stream", QUESTION, BodyHandlers.ofString());

      assertThat(response.headers().firstValue("Content-Type").orElseThrow())
          .startsWith("text/event-stream");
      assertThat(response.headers().firstValue("Cache-Control")).contains("no-cache");
      assertThat(Backend.parse(response.body()))
          .containsExactly(
              event("reasoning", "{\"text\": \"A\"}"),
              event("token", "{\"text\": \"A\"}"),
              event("token", "{\"text\": \" backend\"}"),
              event("token", "{\"text\": \" in\"}"),
              event("token", "{\"text\": \" front\"}"),
              event("token", "{\"text\": \" of\"}"),
              event(
                  "done",
                  """
                  {"model": "fake", "finish_reason": "length",
                   "usage": {"prompt_tokens": 7, "completion_tokens": 6, "total_tokens": 13}}
                  """));
    }
  }

  @Test
  void anInvalidBodyAnswers422() throws Exception {
    List<String> bodies =
        List.of(
            "{\"messages\": [",
            "",
            "[1]",
            "null",
            "{}",
            "{\"messages\": []}",
            "{\"messages\": null}",
            "{\"messages\": [null]}",
            "{\"messages\": [{\"role\": \"tool\", \"content\": \"x\"}]}",
            "{\"messages\": [{\"role\": 1, \"content\": \"x\"}]}",
            "{\"messages\": [{\"content\": \"x\"}]}",
            "{\"messages\": [{\"role\": \"user\", \"content\": \"\"}]}",
            "{\"messages\": [{\"role\": \"user\"}]}",
            "{\"messages\": [{\"role\": \"user\", \"content\": 1}]}",
            asking("[1]"),
            asking("null"),
            asking("{\"stream\": true}"),
            asking("{\"model\": \"x\"}"));
    try (var backend = new Backend()) {
      for (String body : bodies) {
        for (String path : List.of("/api/chat", "/api/chat/stream")) {
          var response = backend.post(path, body, BodyHandlers.ofString());
          assertThat(response.statusCode()).as(path + " " + body).isEqualTo(422);
          assertThat(json(response.body()).has("detail")).isTrue();
        }
      }
    }
  }

  @Test
  void onlyASmallerPositiveWholeNumberCutsTheAnswer() throws Exception {
    try (var backend = new Backend("fake.answer-tokens=9")) {
      for (String limit :
          List.of("9", "0", "-1", "5.0", "5e0", "\"5\"", "true", "null", "1".repeat(30))) {
        var answer = backend.whole(asking("{\"max_tokens\": " + limit + "}")).body();
        assertThat(answer.at("/usage/completion_tokens").intValue()).as(limit).isEqualTo(9);
        assertThat(answer.path("finish_reason").stringValue()).as(limit).isEqualTo("stop");
      }
      var answer = backend.whole(asking("{\"max_tokens\": 5}")).body();
      assertThat(answer.at("/usage/completion_tokens").intValue()).isEqualTo(5);
      assertThat(answer.path("finish_reason").stringValue()).isEqualTo("length");
    }
  }

  @Test
  void anUpstreamsFailureTakesTheNextTokensPlace() throws Exception {
    record Case(int status, String after, int made) {}
    try (var backend = new Backend("fake.answer-tokens=3")) {
      for (Case c :
          List.of(new Case(429, "0", 0), new Case(504, "2", 2), new Case(503, "9".repeat(20), 3))) {
        String body =
            asking(
                "{\"fake_error\": {\"status\": %d, \"after_tokens\": %s}}"
                    .formatted(c.status(), c.after()));

        assertThat(backend.whole(body).status()).isEqualTo(c.status());
        var events = backend.events(body);

        assertThat(events).hasSize(c.made() + 1);
        assertThat(events.getLast().name()).isEqualTo("error");
        assertThat(events.getLast().data().path("status").intValue()).isEqualTo(c.status());
      }
    }
  }

  @Test
  void aMalformedFakeErrorIsA502() throws Exception {
    try (var backend = new Backend()) {
      for (String spec :
          List.of(
              "1",
              "{}",
              "{\"status\": 500}",
              "{\"status\": \"429\"}",
              "{\"status\": 429, \"after_tokens\": -1}",
              "{\"status\": 429, \"after_tokens\": null}",
              "{\"status\": 429, \"after_tokens\": 1.0}")) {
        assertThat(backend.whole(asking("{\"fake_error\": " + spec + "}")).status())
            .as(spec)
            .isEqualTo(502);
      }
      assertThat(backend.whole(asking("{\"fake_error\": null}")).status()).isEqualTo(200);
    }
  }

  @Test
  void eachTokenComesAtItsTime() throws Exception {
    try (var backend =
        new Backend("fake.answer-tokens=4", "fake.first-token-ms=100", "fake.token-gap-ms=50")) {
      long start = System.nanoTime();
      var response = backend.post("/api/chat/stream", asking("{}"), BodyHandlers.ofLines());
      List<Long> times =
          response
              .body()
              .filter(line -> line.startsWith("event:token"))
              .map(_ -> (System.nanoTime() - start) / 1_000_000)
              .toList();

      assertThat(times).hasSize(4);
      for (int index = 0; index < 4; index++) {
        assertThat(times.get(index)).isGreaterThanOrEqualTo(100 + 50L * index);
      }
      long before = System.nanoTime();
      backend.whole(asking("{}"));
      assertThat((System.nanoTime() - before) / 1_000_000).isGreaterThanOrEqualTo(250);
    }
  }

  @Test
  void toldToStopItFinishesOpenRequests() throws Exception {
    var backend = new Backend("fake.answer-tokens=5", "fake.token-gap-ms=100");
    var response = backend.post("/api/chat/stream", asking("{}"), BodyHandlers.ofInputStream());
    var stopped = CompletableFuture.runAsync(backend::close);

    var events = Backend.parse(new String(response.body().readAllBytes(), UTF_8));

    assertThat(events.getLast().name()).isEqualTo("done");
    stopped.join();
  }

  @Test
  void theHealthcheckAsksForReadiness() {
    try (var backend = new Backend()) {
      assertThat(Healthcheck.isReady(backend.url)).isTrue();
    }
    assertThat(Healthcheck.isReady("http://127.0.0.1:1")).isFalse();
  }

  @ParameterizedTest
  @ValueSource(
      strings = {
        "llm.provider=none",
        "llm.base-url=fake-server:8080",
        "llm.base-url=/v1",
        "llm.model=",
        "llm.api-key=",
        "llm.timeout-seconds=0",
        "llm.timeout-seconds=NaN",
        "llm.max-connections=0",
        "fake.answer-tokens=0",
        "fake.reasoning-tokens=-1",
        "fake.first-token-ms=-1",
        "fake.token-gap-ms=x"
      })
  void anInvalidSettingStopsTheStart(String setting) {
    assertThatThrownBy(() -> new Backend(setting).close()).isInstanceOf(RuntimeException.class);
  }

  @Test
  void aMalformedTokensFileIsRefused(@TempDir Path folder) throws Exception {
    Path file = folder.resolve("tokens.json");
    for (String tokens : List.of("[]", "[\"\"]", "{}")) {
      Files.writeString(file, tokens);
      assertThatThrownBy(() -> FakeLlm.loadTokens(file, Backend.JSON))
          .isInstanceOf(RuntimeException.class);
    }
  }
}
