/**
 * What the backend needs from a chat model: a request, its answer, whole or in parts, and its
 * failures (contract/README.md#the-request).
 */
import { z } from "zod";

/** The parameters the backend sets itself, which a request can't send. */
const RESERVED = ["messages", "model", "stream", "stream_options"];

/** The conversation so far, and any generation parameters. Other fields are ignored. */
export const ChatRequest = z.object({
  messages: z
    .array(
      z.object({
        role: z.enum(["system", "user", "assistant"]),
        content: z.string().min(1),
      }),
    )
    .min(1),
  parameters: z
    .record(z.string(), z.unknown())
    .refine((parameters) => !RESERVED.some((name) => Object.hasOwn(parameters, name)), {
      error: `the backend sets these parameters itself: ${RESERVED.join(", ")}`,
    })
    .default({}),
});
export type ChatRequest = z.infer<typeof ChatRequest>;

/** The tokens one answer used, as the upstream counts them. */
export interface Usage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

/** How an answer ended: its model, why, and what it used. */
export interface End {
  model: string;
  finish_reason: string | null;
  usage: Usage | null;
}

/** A whole answer, with the model's reasoning when it shows it. */
export interface Completion extends End {
  content: string;
  reasoning: string | null;
}

/** One part of a streamed answer: the event the contract's stream sends it as, and its data. */
export type StreamPart =
  | { event: "reasoning"; data: { text: string } }
  | { event: "token"; data: { text: string } }
  | { event: "done"; data: End };

/**
 * An upstream's failure, with the status the API answers it with: 429 (rate-limited), 502
 * (refused), 503 (unavailable) or 504 (timed out) (contract/README.md#errors).
 */
export class ServiceError extends Error {
  override readonly name = "ServiceError";
  readonly status: number;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
  }
}

/** A chat model the backend can call. It fails with a `ServiceError`. */
export interface Llm {
  /** The whole answer. Aborting `signal` stops the model. */
  complete(request: ChatRequest, signal: AbortSignal): Promise<Completion>;
  /**
   * The answer part by part, then a `done`, or the failure that ends it. Aborting `signal`, or
   * leaving the loop, stops the model.
   */
  stream(request: ChatRequest, signal: AbortSignal): AsyncGenerator<StreamPart, void, undefined>;
  /** Whether the model can take requests right now. */
  ready(): Promise<boolean>;
  /** Releases its connections. */
  close(): Promise<void>;
}
