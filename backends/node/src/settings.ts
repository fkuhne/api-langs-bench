/** The backend's settings, read from the environment at start-up (contract/README.md#settings). */

/** The in-process fake's settings (contract/README.md#the-fakes). */
export interface FakeSettings {
  answerTokens: number;
  reasoningTokens: number;
  firstTokenMs: number;
  tokenGapMs: number;
}

/** Every setting the contract names. */
export interface Settings {
  provider: "fake" | "openai-compatible";
  baseUrl: string;
  model: string;
  apiKey: string;
  timeoutMs: number;
  maxConnections: number;
  fake: FakeSettings;
}

/** Each setting as `variables` gives it, or its default when it's unset. An invalid one throws. */
export function load(variables: Record<string, string | undefined>): Settings {
  function read<T>(name: string, initial: T, must: string, parse: (value: string) => T | null): T {
    const value = variables[name];
    if (value === undefined) {
      return initial;
    }
    const parsed = parse(value);
    if (parsed === null) {
      throw new Error(`${name} must be ${must}, not ${JSON.stringify(value)}`);
    }
    return parsed;
  }

  const text = (name: string): string =>
    read(name, "local", "not empty", (value) => (value === "" ? null : value));
  const count = (name: string, initial: number, least: number): number =>
    read(name, initial, `a whole number, ${String(least)} or more`, (value) => {
      const number = /^\d+$/.test(value) ? Number(value) : NaN;
      return Number.isSafeInteger(number) && number >= least ? number : null;
    });

  return {
    provider: read<Settings["provider"]>(
      "LLM_PROVIDER",
      "fake",
      "fake or openai-compatible",
      (value) => (value === "fake" || value === "openai-compatible" ? value : null),
    ),
    baseUrl: read("LLM_BASE_URL", "http://fake-server:8080/v1", "an http or https URL", (value) =>
      /^https?:$/.test(URL.parse(value)?.protocol ?? "") ? value : null,
    ),
    model: text("LLM_MODEL"),
    apiKey: text("LLM_API_KEY"),
    timeoutMs:
      1000 *
      read("LLM_TIMEOUT_SECONDS", 300, "a number above 0", (value) => {
        const seconds = value.trim() === "" ? NaN : Number(value);
        return Number.isFinite(seconds) && seconds > 0 ? seconds : null;
      }),
    maxConnections: count("LLM_MAX_CONNECTIONS", 10_000, 1),
    fake: {
      answerTokens: count("FAKE_ANSWER_TOKENS", 256, 1),
      reasoningTokens: count("FAKE_REASONING_TOKENS", 0, 0),
      firstTokenMs: count("FAKE_FIRST_TOKEN_MS", 0, 0),
      tokenGapMs: count("FAKE_TOKEN_GAP_MS", 0, 0),
    },
  };
}
