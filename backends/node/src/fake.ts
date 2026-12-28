/**
 * The in-process fake: the contract's tokens, at the contract's pace
 * (contract/README.md#the-fakes).
 */
import { readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";

import { z } from "zod";

import { whole } from "./json.ts";
import { type ChatRequest, type Completion, type End, type Llm, ServiceError } from "./llm.ts";
import type { StreamPart } from "./llm.ts";
import type { FakeSettings } from "./settings.ts";

/** Where every image and every gate finds the contract's tokens (spec/decisions/0011). */
export const TOKENS_FILE = "/contract/fake-tokens.json";

/** The model the fake says it is. */
const MODEL = "fake";

const Tokens = z.array(z.string().min(1)).min(1);

/** The tokens in the file at `path`, in order. It throws unless they're a list of texts. */
export function loadTokens(path: string): string[] {
  return Tokens.parse(JSON.parse(readFileSync(path, "utf8")));
}

/** What one request gets: how many tokens, how it ends, and where it fails, if it does. */
interface Answer {
  reasoningTokens: number;
  answerTokens: number;
  end: End;
  /** The failure `fake_error` asks for, and the token it takes the place of. */
  failure: { error: ServiceError; at: number } | null;
}

/** Answers with the contract's tokens, wrapping around, each at its time. */
export class Fake implements Llm {
  readonly #settings: FakeSettings;
  readonly #tokens: readonly string[];

  constructor(settings: FakeSettings, tokens: readonly string[]) {
    this.#settings = settings;
    this.#tokens = tokens;
  }

  /** The whole answer, at the last token's time. */
  async complete(request: ChatRequest, signal: AbortSignal): Promise<Completion> {
    const start = performance.now();
    const { reasoningTokens, answerTokens, end, failure } = this.#answer(request);
    if (failure) {
      await this.#waitFor(start, failure.at, signal);
      throw failure.error;
    }
    await this.#waitFor(start, reasoningTokens + answerTokens - 1, signal);
    return {
      content: this.#text(answerTokens),
      reasoning: reasoningTokens > 0 ? this.#text(reasoningTokens) : null,
      ...end,
    };
  }

  /** The reasoning, then the answer, a token at a time, then the end. */
  async *stream(
    request: ChatRequest,
    signal: AbortSignal,
  ): AsyncGenerator<StreamPart, void, undefined> {
    const start = performance.now();
    const { reasoningTokens, answerTokens, end, failure } = this.#answer(request);
    const made = failure ? failure.at : reasoningTokens + answerTokens;
    for (let index = 0; index < made; index++) {
      await this.#waitFor(start, index, signal);
      yield index < reasoningTokens
        ? { event: "reasoning", data: { text: this.#token(index) } }
        : { event: "token", data: { text: this.#token(index - reasoningTokens) } };
    }
    if (failure) {
      await this.#waitFor(start, failure.at, signal);
      throw failure.error;
    }
    yield { event: "done", data: end };
  }

  /** Always: the fake has nothing to wait for. */
  ready(): Promise<boolean> {
    return Promise.resolve(true);
  }

  /** It has nothing to release. */
  close(): Promise<void> {
    return Promise.resolve();
  }

  /**
   * Waits until the token at `index` is due, counting the reasoning and the answer together; not at
   * all once its time has passed, so delays don't add up. Node.js's timers count whole
   * milliseconds, and may wake just before their time, so it waits again if one did.
   */
  async #waitFor(start: number, index: number, signal: AbortSignal): Promise<void> {
    const due = start + this.#settings.firstTokenMs + index * this.#settings.tokenGapMs;
    for (let left; (left = due - performance.now()) > 0;) {
      await sleep(Math.ceil(left), undefined, { signal });
    }
    signal.throwIfAborted();
  }

  #token(index: number): string {
    return this.#tokens[index % this.#tokens.length] ?? "";
  }

  #text(tokens: number): string {
    return Array.from({ length: tokens }, (_, index) => this.#token(index)).join("");
  }

  #answer({ messages, parameters }: ChatRequest): Answer {
    const { answerTokens: length, reasoningTokens } = this.#settings;
    const limit = whole(parameters.max_tokens) ?? 0;
    const cut = limit >= 1 && limit < length;
    const answerTokens = cut ? limit : length;
    const completion = reasoningTokens + answerTokens;
    const prompt = messages.reduce((sum, message) => sum + words(message.content), 0);
    return {
      reasoningTokens,
      answerTokens,
      end: {
        model: MODEL,
        finish_reason: cut ? "length" : "stop",
        usage: {
          prompt_tokens: prompt,
          completion_tokens: completion,
          total_tokens: prompt + completion,
        },
      },
      failure: failureOf(parameters.fake_error ?? null, completion),
    };
  }
}

/** How many words `text` has, split by spaces, tabs, line feeds and carriage returns alone. */
function words(text: string): number {
  return text.match(/[^ \t\n\r]+/g)?.length ?? 0;
}

/**
 * The failure `fake_error` asks for, and the token it takes the place of. A malformed one fails at
 * once, with 502, as an upstream refuses a parameter it doesn't accept.
 */
function failureOf(spec: unknown, tokens: number): Answer["failure"] {
  const refused = (reason: string): ServiceError =>
    new ServiceError(502, `The fake refused fake_error: ${reason}`);
  if (spec === null) {
    return null;
  }
  if (typeof spec !== "object" || Array.isArray(spec)) {
    throw refused("it must be an object");
  }
  const { status, after_tokens: after = 0 } = spec as { status?: unknown; after_tokens?: unknown };
  const code = whole(status) ?? 0;
  if (![429, 502, 503, 504].includes(code)) {
    throw refused("status must be 429, 502, 503 or 504");
  }
  const at = whole(after);
  if (at === undefined) {
    throw refused("after_tokens must be 0 or more");
  }
  const detail = `The fake failed with ${String(code)}, as fake_error asked`;
  return { error: new ServiceError(code, detail), at: Math.min(at, tokens) };
}
