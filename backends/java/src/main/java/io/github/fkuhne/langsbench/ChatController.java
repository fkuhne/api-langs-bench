package io.github.fkuhne.langsbench;

import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.task.AsyncTaskExecutor;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

/** The contract's four endpoints. */
@RestController
@RequestMapping("/api")
class ChatController {
  private static final Logger log = LoggerFactory.getLogger(ChatController.class);

  private final Llm llm;
  private final AsyncTaskExecutor executor;

  /** `executor` is Spring Boot's own, which gives each task a virtual thread. */
  ChatController(Llm llm, AsyncTaskExecutor executor) {
    this.llm = llm;
    this.executor = executor;
  }

  record Liveness(String status) {}

  record Readiness(String status, Map<String, String> checks) {}

  record Detail(String detail) {}

  /** The data of an `error` event: the upstream failed after the stream had started. */
  record Failure(int status, String detail) {}

  @GetMapping("/health")
  Liveness liveness() {
    return new Liveness("ok");
  }

  @GetMapping("/health/ready")
  ResponseEntity<Readiness> readiness() {
    boolean ready = llm.ready();
    String status = ready ? "ok" : "unavailable";
    return ResponseEntity.status(ready ? 200 : 503)
        .body(new Readiness(status, Map.of("llm", status)));
  }

  /** Answers with the whole answer. */
  @PostMapping("/chat")
  Completion chat(@RequestBody ChatRequest request) {
    return llm.complete(request);
  }

  /** Answers with server-sent events, one for each part as soon as it's made. */
  @PostMapping("/chat/stream")
  SseEmitter chatStream(@RequestBody ChatRequest request, HttpServletResponse response)
      throws IOException {
    response.setContentType(MediaType.TEXT_EVENT_STREAM_VALUE);
    response.setHeader(HttpHeaders.CACHE_CONTROL, "no-cache");
    // The headers go now: Spring would send them with the first event.
    response.flushBuffer();
    // 0 is no limit: Tomcat's own would cut a stream after 30 s.
    var emitter = new SseEmitter(0L);
    executor.execute(() -> relay(request, emitter));
    return emitter;
  }

  private void relay(ChatRequest request, SseEmitter emitter) {
    try {
      try {
        llm.stream(request, part -> send(emitter, part.event(), part));
      } catch (ServiceException error) {
        // The status has gone out, so the failure is an event.
        log.warn("a streamed answer ended with an error: {}", error.detail());
        send(emitter, "error", new Failure(error.status(), error.detail()));
      }
      emitter.complete();
    } catch (UncheckedIOException _) {
      // The client has left. Tomcat ends the request itself, once a write has failed.
    } catch (RuntimeException error) {
      emitter.completeWithError(error);
    }
  }

  /** Sends one event. It fails once the client has left, which stops the model. */
  private static void send(SseEmitter emitter, String event, Object data) {
    try {
      emitter.send(SseEmitter.event().name(event).data(data, MediaType.APPLICATION_JSON));
    } catch (IOException error) {
      throw new UncheckedIOException(error);
    }
  }

  /** Answers an upstream's failure with its status. */
  @ExceptionHandler
  ResponseEntity<Detail> failed(ServiceException error) {
    if (error.status() >= 500) {
      log.warn("the upstream failed: {}", error.detail());
    }
    return ResponseEntity.status(error.status()).body(new Detail(error.detail()));
  }

  /** Answers an invalid body with 422, where Spring's own answer is a 400. */
  @ExceptionHandler
  ResponseEntity<Detail> invalid(HttpMessageNotReadableException error) {
    return ResponseEntity.unprocessableContent()
        .body(new Detail(String.valueOf(error.getMostSpecificCause().getMessage())));
  }
}
