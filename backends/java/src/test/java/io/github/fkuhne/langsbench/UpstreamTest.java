package io.github.fkuhne.langsbench;

import static io.github.fkuhne.langsbench.Backend.asking;
import static io.github.fkuhne.langsbench.Backend.event;
import static io.github.fkuhne.langsbench.Backend.json;
import static java.nio.charset.StandardCharsets.UTF_8;
import static org.assertj.core.api.Assertions.assertThat;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.http.HttpResponse.BodyHandlers;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;

/**
 * The upstream client, through the backend's API, against an upstream each test writes
 * (contract/README.md#the-upstream).
 */
class UpstreamTest {
  private static final String USAGE =
      "{\"completion_tokens\":2,\"prompt_tokens\":1,\"total_tokens\":3,\"details\":{}}";

  private static final String COUNTS =
      "{\"prompt_tokens\":1,\"completion_tokens\":2,\"total_tokens\":3}";

  /** What an upstream does with a request, its body already read. */
  private interface Handler {
    void handle(HttpExchange exchange) throws IOException, InterruptedException;
  }

  /** An upstream that answers with a handler, and keeps what it was sent. */
  private static final class Upstream implements AutoCloseable {
    private final HttpServer server;
    final List<String> bodies = new CopyOnWriteArrayList<>();
    final List<HttpExchange> exchanges = new CopyOnWriteArrayList<>();
    final Set<InetSocketAddress> connections = ConcurrentHashMap.newKeySet();

    Upstream(Handler handler) throws IOException {
      server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
      server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
      server.createContext(
          "/",
          exchange -> {
            bodies.add(new String(exchange.getRequestBody().readAllBytes(), UTF_8));
            exchanges.add(exchange);
            connections.add(exchange.getRemoteAddress());
            try (exchange) {
              handler.handle(exchange);
            } catch (InterruptedException _) {
              Thread.currentThread().interrupt();
            }
          });
      server.start();
    }

    /** A backend that calls it, with these other settings. */
    Backend backend(String... others) {
      var settings = new java.util.ArrayList<>(List.of(others));
      settings.add("llm.provider=openai-compatible");
      settings.add("llm.base-url=http://127.0.0.1:" + server.getAddress().getPort() + "/v1/");
      return new Backend(settings.toArray(String[]::new));
    }

    @Override
    public void close() {
      server.stop(0);
    }
  }

  private static Handler answers(int status, String body) {
    return exchange -> {
      byte[] bytes = body.getBytes(UTF_8);
      exchange.sendResponseHeaders(status, bytes.length == 0 ? -1 : bytes.length);
      exchange.getResponseBody().write(bytes);
    };
  }

  private static String chunk(String delta) {
    return "data: {\"choices\":[{\"finish_reason\":null,\"delta\":%s}],\"model\":\"m\"}\n\n"
        .formatted(delta);
  }

  @Test
  void aWholeAnswerIsAskedForAndRead() throws Exception {
    String answer =
        "{\"choices\":[{\"finish_reason\":\"length\",\"message\":"
            + "{\"content\":\"A\",\"reasoning_content\":\"Hm\"}}],\"model\":\"m\",\"usage\":"
            + USAGE
            + "}";
    String parameters =
        "\"seed\":5.0,\"top\":5e0,\"big\":" + "1".repeat(30) + ",\"nested\":{\"a\":[1.50,null]}";
    try (var upstream = new Upstream(answers(200, answer));
        var backend = upstream.backend("llm.api-key=secret")) {
      var got = backend.whole(asking("{" + parameters + "}"));

      assertThat(got)
          .isEqualTo(
              new Backend.Answer(
                  200,
                  json(
                      "{\"content\":\"A\",\"reasoning\":\"Hm\",\"model\":\"m\","
                          + "\"finish_reason\":\"length\",\"usage\":"
                          + COUNTS
                          + "}")));
      HttpExchange sent = upstream.exchanges.getFirst();
      assertThat(sent.getRequestURI().getPath()).isEqualTo("/v1/chat/completions");
      assertThat(sent.getRequestHeaders().getFirst("Authorization")).isEqualTo("Bearer secret");
      assertThat(upstream.bodies)
          .containsExactly(
              "{"
                  + parameters
                  + ",\"model\":\"local\",\"messages\":[{\"role\":\"user\",\"content\":\"Hi\"}]}");
    }
  }

  @Test
  void aWholeAnswerWithLittleInIt() throws Exception {
    String answer =
        "{\"choices\":[{\"finish_reason\":\"\",\"message\":{\"content\":null}}],"
            + "\"usage\":{\"prompt_tokens\":1}}";
    try (var upstream = new Upstream(answers(200, answer));
        var backend = upstream.backend("llm.model=mine")) {
      assertThat(backend.whole(asking("{}")))
          .isEqualTo(
              new Backend.Answer(
                  200,
                  json(
                      "{\"content\":\"\",\"reasoning\":null,\"model\":\"mine\","
                          + "\"finish_reason\":null,\"usage\":null}")));
    }
  }

  @Test
  void aStreamIsReadAsServersWriteItOnOneConnection() throws Exception {
    // A comment; a chunk with only the role; both names of the reasoning; no space after the
    // colon; a carriage return; a chunk with both texts; empty ones; another field; and an accent
    // cut in two.
    byte[] body =
        (": ping\r\n\r\n"
                + chunk("{\"role\":\"assistant\",\"content\":null}")
                + chunk("{\"reasoning_content\":\"Hm\"}")
                + "data:{\"choices\":[{\"delta\":{\"reasoning\":\"so\",\"content\":\"é\"}}]}\r\n\r\n"
                + chunk("{\"content\":\"\"}")
                + chunk("null")
                + "event: other\n\n"
                + "data: {\"choices\":[{\"finish_reason\":\"stop\",\"delta\":{}}]}\n\n"
                + "data: {\"choices\":[],\"usage\":"
                + USAGE
                + "}\n\ndata: [DONE]\n\n")
            .getBytes(UTF_8);
    int cut = new String(body, java.nio.charset.StandardCharsets.ISO_8859_1).indexOf('Ã') + 1;
    Handler streams =
        exchange -> {
          exchange.sendResponseHeaders(200, 0);
          exchange.getResponseBody().write(body, 0, cut);
          exchange.getResponseBody().flush();
          Thread.sleep(20);
          exchange.getResponseBody().write(body, cut, body.length - cut);
        };
    try (var upstream = new Upstream(streams);
        var backend = upstream.backend()) {
      for (int time = 0; time < 3; time++) {
        assertThat(backend.events(asking("{}")))
            .containsExactly(
                event("reasoning", "{\"text\":\"Hm\"}"),
                event("reasoning", "{\"text\":\"so\"}"),
                event("token", "{\"text\":\"é\"}"),
                event(
                    "done",
                    "{\"model\":\"m\",\"finish_reason\":\"stop\",\"usage\":" + COUNTS + "}"));
      }
      assertThat(upstream.connections).hasSize(1);
      assertThat(upstream.bodies.getFirst())
          .endsWith("\"stream\":true,\"stream_options\":{\"include_usage\":true}}");
    }
  }

  @Test
  void aFailedAnswerGetsTheContractsStatusAndItsReason() throws Exception {
    record Case(int status, String body, int want, String detail) {}
    for (Case c :
        List.of(
            new Case(429, "", 429, "The LLM endpoint is rate-limiting requests."),
            new Case(503, "", 503, "The LLM endpoint failed with status 503."),
            new Case(
                502,
                "{\"error\":{\"message\":\"down\"}}",
                503,
                "The LLM endpoint failed with status 502: down"),
            new Case(
                400,
                "{\"error\":\"no\"}",
                502,
                "The LLM endpoint refused the request with status 400: no"),
            new Case(
                404,
                "{\"detail\":\"what\"}",
                502,
                "The LLM endpoint refused the request with status 404: what"),
            new Case(302, "<html>", 502, "The LLM endpoint refused the request with status 302."),
            new Case(200, "<html>", 502, "The LLM endpoint sent an answer the backend can't read."),
            new Case(200, "{}", 502, "The LLM endpoint sent an answer the backend can't read."),
            new Case(
                200, "null", 502, "The LLM endpoint sent an answer the backend can't read."))) {
      try (var upstream = new Upstream(answers(c.status(), c.body()));
          var backend = upstream.backend()) {
        var got = backend.whole(asking("{}"));
        assertThat(got.status()).as(c.toString()).isEqualTo(c.want());
        assertThat(got.body().path("detail").stringValue()).isEqualTo(c.detail());
        if (c.status() != 200) {
          var last = backend.events(asking("{}")).getLast();
          assertThat(last.data().path("status").intValue()).isEqualTo(c.want());
        }
      }
    }
  }

  @Test
  void aFailureInsideAStreamIsMappedByItsCode() throws Exception {
    record Case(String error, int want) {}
    for (Case c :
        List.of(
            new Case("{\"code\":429,\"message\":\"slow\"}", 429),
            new Case("{\"code\":503}", 503),
            new Case("{\"code\":\"x\",\"message\":\"bad\"}", 502),
            new Case("\"bad\"", 502))) {
      String body = chunk("{\"content\":\"A\"}") + "data: {\"error\":" + c.error() + "}\n\n";
      try (var upstream = new Upstream(answers(200, body));
          var backend = upstream.backend()) {
        var events = backend.events(asking("{}"));
        assertThat(events).hasSize(2);
        assertThat(events.getLast().name()).isEqualTo("error");
        assertThat(events.getLast().data().path("status").intValue()).isEqualTo(c.want());
      }
    }
  }

  @Test
  void silenceIsA504AndAnUpstreamThatIsntThereA503() throws Exception {
    var over = new CountDownLatch(1);
    try (var upstream = new Upstream(_ -> over.await());
        var backend = upstream.backend("llm.timeout-seconds=0.2")) {
      assertThat(backend.whole(asking("{}")).status()).isEqualTo(504);
      assertThat(backend.get("/api/health/ready").status()).isEqualTo(503);
      over.countDown();
    }
    try (var backend =
        new Backend("llm.provider=openai-compatible", "llm.base-url=http://127.0.0.1:1/v1")) {
      assertThat(backend.whole(asking("{}")).status()).isEqualTo(503);
      assertThat(backend.get("/api/health/ready").body())
          .isEqualTo(json("{\"status\":\"unavailable\",\"checks\":{\"llm\":\"unavailable\"}}"));
    }
  }

  @Test
  void itIsReadyWhenTheUpstreamAnswersOneTokenOrRefusesIt() throws Exception {
    record Case(int status, int want) {}
    for (Case c : List.of(new Case(200, 200), new Case(400, 200), new Case(500, 503))) {
      try (var upstream = new Upstream(answers(c.status(), "{}"));
          var backend = upstream.backend()) {
        assertThat(backend.get("/api/health/ready").status()).isEqualTo(c.want());
        assertThat(json(upstream.bodies.getFirst()).path("max_tokens").intValue()).isEqualTo(1);
      }
    }
  }

  @Test
  void aClientThatLeavesClosesTheUpstreamsConnection() throws Exception {
    var closed = new CountDownLatch(1);
    Handler endless =
        exchange -> {
          exchange.sendResponseHeaders(200, 0);
          try {
            while (true) {
              exchange.getResponseBody().write(chunk("{\"content\":\"A\"}").getBytes(UTF_8));
              exchange.getResponseBody().flush();
              Thread.sleep(10);
            }
          } catch (IOException _) {
            closed.countDown();
          }
        };
    try (var upstream = new Upstream(endless);
        var backend = upstream.backend()) {
      var response = backend.post("/api/chat/stream", asking("{}"), BodyHandlers.ofInputStream());
      assertThat(response.body().read()).isNotNegative();
      response.body().close();

      assertThat(closed.await(5, TimeUnit.SECONDS)).isTrue();
    }
  }
}
