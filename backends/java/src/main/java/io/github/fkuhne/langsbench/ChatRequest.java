package io.github.fkuhne.langsbench;

import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;
import java.util.stream.Stream;
import org.jspecify.annotations.Nullable;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.annotation.JsonDeserialize;
import tools.jackson.databind.node.JsonNodeFactory;
import tools.jackson.databind.node.ObjectNode;

/**
 * The conversation so far, and any generation parameters, each sent on as given
 * (contract/README.md#the-request). Other fields are ignored.
 *
 * @param messages one or more
 * @param parameters a JSON object, empty when none is sent
 */
public record ChatRequest(
    List<Message> messages,
    @JsonDeserialize(using = ExactNumbers.class) @Nullable JsonNode parameters) {
  /** The parameters the backend sets itself, which a request can't send. */
  private static final List<String> RESERVED =
      List.of("messages", "model", "stream", "stream_options");

  /** Who wrote a message. */
  public enum Role {
    @JsonProperty("system")
    SYSTEM,
    @JsonProperty("user")
    USER,
    @JsonProperty("assistant")
    ASSISTANT
  }

  /** One message of the conversation. */
  public record Message(Role role, String content) {
    // Jackson leaves null what a request leaves out.
    @SuppressWarnings("ConstantValue")
    public Message {
      if (role == null) {
        throw new IllegalArgumentException("role: must be system, user or assistant");
      }
      if (content == null || content.isEmpty()) {
        throw new IllegalArgumentException("content: must be a text, not empty");
      }
    }
  }

  @SuppressWarnings("ConstantValue")
  public ChatRequest {
    if (messages == null || messages.isEmpty() || messages.contains(null)) {
      throw new IllegalArgumentException("messages: one or more are needed");
    }
    // Left out, it's null; sent as null, it's a node that isn't an object.
    if (parameters == null) {
      parameters = JsonNodeFactory.instance.objectNode();
    }
    if (!parameters.isObject()) {
      throw new IllegalArgumentException("parameters: must be an object");
    }
    Stream<String> sent = RESERVED.stream().filter(parameters::has);
    List<String> reserved = sent.toList();
    if (!reserved.isEmpty()) {
      throw new IllegalArgumentException(
          "parameters: the backend sets these itself: " + String.join(", ", reserved));
    }
  }

  /** The parameters, as the object they're checked to be. */
  ObjectNode options() {
    return (ObjectNode) java.util.Objects.requireNonNull(parameters);
  }
}
