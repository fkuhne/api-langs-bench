/**
 * The upstream client: an OpenAI-compatible chat API, such as llama.cpp's server or the fake
 * server, called with undici, the HTTP client Node.js's own fetch is made of
 * (contract/README.md#the-upstream, spec/decisions/0037).
 */
import { type Dispatcher, Pool, errors } from "undici";
import { z } from "zod";

import {
  type ChatRequest,
  type Completion,
  type Llm,
  ServiceError,
  type StreamPart,
  type Usage,
} from "./llm.ts";
import type { Settings } from "./settings.ts";

/** How long a readiness check waits at most, or the setting's timeout if that's shorter. */
const READINESS_TIMEOUT_MS = 5000;

/** How a stream says it has ended. */
const DONE = "[DONE]";

/** The longest line of a stream the client reads, in characters: one chunk. */
const MAX_LINE = 16 << 20;

/** How the upstream is named in an error's detail. */
const SERVICE = "The LLM endpoint";

/** How much of the upstream's own reason an error's detail carries. */
const REASON_CHARACTERS = 200;

/**
 * What a message or a delta carries. Servers put the model's reasoning under two names: llama.cpp
 * and DeepSeek use the first, Ollama and OpenRouter the second.
 */
interface Texts {
  content?: string | null;
  reasoning_content?: string | null;
  reasoning?: string | null;
}

/** A whole answer, or one chunk of a stream. */
interface Answer {
  /** Set when the upstream fails inside its stream. */
  error?: unknown;
  model?: string | null;
  usage?: Partial<Usage> | null;
  choices?:
    { finish_reason?: string | null; message?: Texts | null; delta?: Texts | null }[] | null;
}

const text = z.string().nullish();
const Texts = z.object({ content: text, reasoning_content: text, reasoning: text }).nullish();
const count = z.int().nullish();

/** The answer's shape, checked before it's read. */
const Answer = z.object({
  error: z.unknown().optional(),
  model: text,
  usage: z
    .object({ prompt_tokens: count, completion_tokens: count, total_tokens: count })
    .nullish(),
  choices: z.array(z.object({ finish_reason: text, message: Texts, delta: Texts })).nullish(),
}) as z.ZodType<Answer>;

/**
 * Calls `POST {LLM_BASE_URL}/chat/completions`, whole or streamed. It sends the caller's parameters
 * as given, and adds none of its own.
 */
export class Upstream implements Llm {
  readonly #pool: Pool;
  readonly #path: string;
  readonly #headers: Record<string, string>;
  readonly #model: string;
  readonly #timeoutMs: number;

  constructor(settings: Settings) {
    const url = new URL(`${settings.baseUrl.replace(/\/+$/, "")}/chat/completions`);
    this.#pool = new Pool(url.origin, {
      connections: settings.maxConnections,
      connect: { timeout: settings.timeoutMs },
      // The wait for the answer's start is bounded in #post, with the wait for a connection.
      headersTimeout: 0,
      // For each next piece of the body, not the whole of it, which would cut a long stream.
      bodyTimeout: settings.timeoutMs,
    });
    this.#path = url.pathname + url.search;
    this.#headers = {
      "content-type": "application/json",
      authorization: `Bearer ${settings.apiKey}`,
    };
    this.#model = settings.model;
    this.#timeoutMs = settings.timeoutMs;
  }

  async complete(request: ChatRequest, signal: AbortSignal): Promise<Completion> {
    try {
      const { statusCode, body } = await this.#post(this.#call(request), signal);
      const answered = await body.text();
      if (!succeeded(statusCode)) {
        throw statusError(statusCode, answered);
      }
      const answer = read(answered);
      const choice = answer.choices?.[0];
      if (!choice?.message) {
        throw unreadable();
      }
      return {
        content: choice.message.content ?? "",
        reasoning: reasoningOf(choice.message),
        model: notEmpty(answer.model) ?? this.#model,
        finish_reason: notEmpty(choice.finish_reason),
        usage: usageOf(answer),
      };
    } catch (error) {
      throw failed(error, signal);
    }
  }

  async *stream(
    request: ChatRequest,
    signal: AbortSignal,
  ): AsyncGenerator<StreamPart, void, undefined> {
    try {
      const call = {
        ...this.#call(request),
        stream: true,
        // The usage comes in a last chunk without choices.
        stream_options: { include_usage: true },
      };
      const { statusCode, body } = await this.#post(call, signal);
      if (!succeeded(statusCode)) {
        throw statusError(statusCode, await body.text());
      }
      let model = this.#model;
      let finishReason: string | null = null;
      let usage: Usage | null = null;
      let done = false;
      for await (const line of lines(body)) {
        // After [DONE] it reads on: HTTP/1.1 uses a connection again only once its answer is read
        // to the end, which comes just after.
        if (done || !line.startsWith("data:")) {
          continue;
        }
        const data = line.slice("data:".length).trim();
        if (data === DONE) {
          done = true;
          continue;
        }
        const chunk = read(data);
        if (chunk.error !== undefined) {
          throw streamError(chunk.error);
        }
        model = notEmpty(chunk.model) ?? model;
        usage = usageOf(chunk) ?? usage;
        const choice = chunk.choices?.[0];
        finishReason = notEmpty(choice?.finish_reason) ?? finishReason;
        const reasoning = choice?.delta ? reasoningOf(choice.delta) : null;
        if (reasoning) {
          yield { event: "reasoning", data: { text: reasoning } };
        }
        if (choice?.delta?.content) {
          yield { event: "token", data: { text: choice.delta.content } };
        }
      }
      yield { event: "done", data: { model, finish_reason: finishReason, usage } };
    } catch (error) {
      throw failed(error, signal);
    }
  }

  /**
   * Tries a completion of one token, as ai-bootstrap does: a server can list its model before it can
   * serve it. A 400 counts as ready: the upstream answered, and refused only the check's own
   * max_tokens.
   */
  async ready(): Promise<boolean> {
    const signal = AbortSignal.timeout(Math.min(READINESS_TIMEOUT_MS, this.#timeoutMs));
    const messages = [{ role: "user", content: "ping" }];
    try {
      const call = { model: this.#model, messages, max_tokens: 1 };
      const { statusCode, body } = await this.#post(call, signal);
      // Read to the end, so the connection can be used again.
      await body.dump();
      return succeeded(statusCode) || statusCode === 400;
    } catch {
      return false;
    }
  }

  close(): Promise<void> {
    return this.#pool.destroy();
  }

  /** The body sent to the upstream. The parameters can't hold the other fields: they're reserved. */
  #call({ messages, parameters }: ChatRequest): Record<string, unknown> {
    return { ...parameters, model: this.#model, messages };
  }

  /**
   * Sends `call`, and waits for the answer's start. Aborting `signal`, then or later, closes the
   * connection, which stops the model.
   */
  async #post(
    call: Record<string, unknown>,
    signal: AbortSignal,
  ): Promise<Dispatcher.ResponseData> {
    const late = new AbortController();
    const timer = setTimeout(() => {
      late.abort(timedOut());
    }, this.#timeoutMs);
    try {
      return await this.#pool.request({
        path: this.#path,
        method: "POST",
        headers: this.#headers,
        body: JSON.stringify(call),
        signal: AbortSignal.any([signal, late.signal]),
      });
    } finally {
      clearTimeout(timer);
    }
  }
}

/** A body's lines, without their ends. Leaving the loop closes the connection. */
async function* lines(body: Dispatcher.ResponseData["body"]): AsyncGenerator<string, void> {
  let rest = "";
  body.setEncoding("utf8");
  for await (const piece of body as AsyncIterable<string>) {
    rest += piece;
    let from = 0;
    for (let end; (end = rest.indexOf("\n", from)) !== -1; from = end + 1) {
      yield rest.slice(from, end);
    }
    rest = rest.slice(from);
    if (rest.length > MAX_LINE) {
      throw unreadable();
    }
  }
  if (rest) {
    yield rest;
  }
}

function read(data: string): Answer {
  try {
    return Answer.parse(JSON.parse(data));
  } catch {
    throw unreadable();
  }
}

function reasoningOf(texts: Texts): string | null {
  return notEmpty(texts.reasoning_content) ?? notEmpty(texts.reasoning);
}

function notEmpty(text: string | null | undefined): string | null {
  return text === "" ? null : (text ?? null);
}

/** The three counts, when the upstream gives all three. llama.cpp adds details, left out. */
function usageOf({ usage }: Answer): Usage | null {
  if (
    usage?.prompt_tokens == null ||
    usage.completion_tokens == null ||
    usage.total_tokens == null
  ) {
    return null;
  }
  const { prompt_tokens, completion_tokens, total_tokens } = usage;
  return { prompt_tokens, completion_tokens, total_tokens };
}

function succeeded(status: number): boolean {
  return status >= 200 && status < 300;
}

/**
 * The error a request that got no whole answer is: its own, if it's the contract's already or the
 * caller stopped it; else a timeout, or an upstream that can't be reached.
 */
function failed(error: unknown, signal: AbortSignal): unknown {
  if (error instanceof ServiceError || signal.aborted) {
    return error;
  }
  return error instanceof errors.BodyTimeoutError || error instanceof errors.ConnectTimeoutError
    ? timedOut()
    : new ServiceError(503, `${SERVICE} can't be reached.`);
}

function timedOut(): ServiceError {
  return new ServiceError(504, `${SERVICE} didn't answer in time.`);
}

/** The upstream answered something that isn't the API's answer. */
function unreadable(): ServiceError {
  return new ServiceError(502, `${SERVICE} sent an answer the backend can't read.`);
}

/**
 * The error a failed answer is: rate-limited for a 429; unavailable while the upstream is down; any
 * other status a refusal, with its reason.
 */
function statusError(status: number, body: string): ServiceError {
  if (status === 429) {
    return new ServiceError(429, `${SERVICE} is rate-limiting requests.`);
  }
  const told = `with status ${String(status)}${reason(body)}`;
  return [502, 503, 504, 529].includes(status)
    ? new ServiceError(503, `${SERVICE} failed ${told}`)
    : new ServiceError(502, `${SERVICE} refused the request ${told}`);
}

/**
 * The error an `error` object inside a stream is, by its code. Without a whole number as its code,
 * it's a refusal.
 */
function streamError(error: unknown): ServiceError {
  const body = JSON.stringify({ error });
  const code = (error as { code?: unknown } | null)?.code;
  return typeof code === "number" && Number.isInteger(code)
    ? statusError(code, body)
    : new ServiceError(502, `${SERVICE} failed inside its stream${reason(body)}`);
}

/**
 * The upstream's own reason in an error's body: ": <reason>", or "." when it gives none. It reads
 * OpenAI's `{"error": {"message": …}}`, a plain `{"error": …}` and `{"detail": …}`.
 */
function reason(body: string): string {
  try {
    const fields = JSON.parse(body) as { error?: unknown; detail?: unknown } | null;
    const found = fields?.error ?? fields?.detail;
    const message = (found as { message?: unknown } | null | undefined)?.message ?? found;
    const told = typeof message === "string" ? message.trim() : "";
    return told ? `: ${told.slice(0, REASON_CHARACTERS)}` : ".";
  } catch {
    return ".";
  }
}
