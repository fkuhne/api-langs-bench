package io.github.fkuhne.langsbench;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpResponse.BodyHandlers;
import java.util.ArrayList;
import java.util.List;
import java.util.stream.Stream;
import org.springframework.boot.SpringApplication;
import org.springframework.context.ConfigurableApplicationContext;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** A backend on a port of its own, and what it answers. */
final class Backend implements AutoCloseable {
  static final JsonMapper JSON = new JsonMapper();

  private final HttpClient client = HttpClient.newHttpClient();
  private final ConfigurableApplicationContext context;
  final String url;

  /** Starts a backend with these settings, each `name=value`, the others at their defaults. */
  Backend(String... settings) {
    var application = new SpringApplication(Application.class);
    context =
        application.run(
            Stream.concat(Stream.of("server.port=0"), Stream.of(settings))
                .map(setting -> "--" + setting)
                .toArray(String[]::new));
    // Spring Boot sets it to the port it took.
    url = "http://127.0.0.1:" + context.getEnvironment().getRequiredProperty("local.server.port");
  }

  /** One server-sent event. */
  record Event(String name, JsonNode data) {}

  /** An answer's status and body. */
  record Answer(int status, JsonNode body) {}

  static JsonNode json(String text) {
    return JSON.readTree(text);
  }

  static Event event(String name, String data) {
    return new Event(name, json(data));
  }

  /** A one-message request with these parameters. */
  static String asking(String parameters) {
    return "{\"messages\": [{\"role\": \"user\", \"content\": \"Hi\"}], \"parameters\": %s}"
        .formatted(parameters);
  }

  Answer get(String path) throws IOException, InterruptedException {
    var request = HttpRequest.newBuilder(URI.create(url + path)).build();
    HttpResponse<String> response = client.send(request, BodyHandlers.ofString());
    return new Answer(response.statusCode(), json(response.body()));
  }

  <T> HttpResponse<T> post(String path, String body, HttpResponse.BodyHandler<T> handler)
      throws IOException, InterruptedException {
    var request =
        HttpRequest.newBuilder(URI.create(url + path))
            .header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofString(body))
            .build();
    return client.send(request, handler);
  }

  Answer whole(String body) throws IOException, InterruptedException {
    HttpResponse<String> response = post("/api/chat", body, BodyHandlers.ofString());
    return new Answer(response.statusCode(), json(response.body()));
  }

  List<Event> events(String body) throws IOException, InterruptedException {
    return parse(post("/api/chat/stream", body, BodyHandlers.ofString()).body());
  }

  static List<Event> parse(String stream) {
    var events = new ArrayList<Event>();
    for (String block : stream.strip().split("\n\n", -1)) {
      List<String> lines = block.lines().toList();
      String name = lines.getFirst().substring("event:".length()).strip();
      events.add(event(name, lines.get(1).substring("data:".length())));
    }
    return events;
  }

  /** Stops it as SIGTERM does. */
  @Override
  public void close() {
    context.close();
    client.close();
  }
}
