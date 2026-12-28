package io.github.fkuhne.langsbench;

import java.util.function.Consumer;

/**
 * A chat model the backend can call. Its calls block, each on its request's own virtual thread, and
 * fail with a {@link ServiceException}.
 */
public interface Llm extends AutoCloseable {
  /** The whole answer. */
  Completion complete(ChatRequest request);

  /**
   * Gives `parts` the answer piece by piece, then a {@link StreamPart.Done}. An exception `parts`
   * throws stops the model, and goes through.
   */
  void stream(ChatRequest request, Consumer<StreamPart> parts);

  /** Whether the model can take requests right now. */
  boolean ready();

  /** Releases its connections. */
  @Override
  void close();
}
