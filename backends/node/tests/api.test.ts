/** The contract's endpoints, answered by the in-process fake, over a real socket. */
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";

import { createLlm, isReady, serve, stop } from "../src/app.ts";
import { TOKENS_FILE, loadTokens } from "../src/fake.ts";
import type { Llm } from "../src/llm.ts";
import { load } from "../src/settings.ts";
import { asking, events, parse, post, start, urlOf, whole } from "./common.ts";

const QUESTION = `{"messages": [{"role": "user", "content": "In one sentence, what is an LLM?"}],
  "parameters": {"max_tokens": 5}}`;

/** A model whose answers the test sets. */
function stub(methods: Partial<Llm>): Llm {
  return {
    complete: () => Promise.reject(new Error("a bug")),
    stream: () => {
      throw new Error("a bug");
    },
    ready: () => Promise.resolve(false),
    close: () => Promise.resolve(),
    ...methods,
  };
}

void test("it is alive and ready", async (t) => {
  const url = await start(t, {});

  const alive = await fetch(`${url}/api/health`);
  assert.deepEqual([alive.status, await alive.json()], [200, { status: "ok" }]);
  const ready = await fetch(`${url}/api/health/ready`);
  assert.deepEqual(
    [ready.status, await ready.json()],
    [200, { status: "ok", checks: { llm: "ok" } }],
  );
});

void test("it is unready while its model is", async (t) => {
  const url = await start(t, { llm: stub({}) });

  const ready = await fetch(`${url}/api/health/ready`);
  const want = { status: "unavailable", checks: { llm: "unavailable" } };
  assert.deepEqual([ready.status, await ready.json()], [503, want]);
});

void test("the whole answer is the contract's", async (t) => {
  const url = await start(t, { FAKE_REASONING_TOKENS: "2" });

  assert.deepEqual(await whole(url, QUESTION), [
    200,
    {
      content: "A backend in front of",
      reasoning: "A backend",
      model: "fake",
      finish_reason: "length",
      usage: { prompt_tokens: 7, completion_tokens: 7, total_tokens: 14 },
    },
  ]);
});

void test("the stream is the contract's", async (t) => {
  const url = await start(t, { FAKE_REASONING_TOKENS: "1" });

  const response = await post(url, "/api/chat/stream", QUESTION);
  assert.equal(response.headers.get("content-type"), "text/event-stream");
  assert.equal(response.headers.get("cache-control"), "no-cache");
  const usage = { prompt_tokens: 7, completion_tokens: 6, total_tokens: 13 };
  assert.deepEqual(parse(await response.text()), [
    ["reasoning", { text: "A" }],
    ...["A", " backend", " in", " front", " of"].map((text) => ["token", { text }]),
    ["done", { model: "fake", finish_reason: "length", usage }],
  ]);
});

void test("an invalid body answers 422", async (t) => {
  const url = await start(t, {});
  const bodies = [
    '{"messages": [',
    "",
    "[1]",
    "{}",
    '{"messages": []}',
    '{"messages": null}',
    '{"messages": [{"role": "tool", "content": "x"}]}',
    '{"messages": [{"content": "x"}]}',
    '{"messages": [{"role": "user", "content": ""}]}',
    '{"messages": [{"role": "user"}]}',
    '{"messages": [{"role": "user", "content": 1}]}',
    asking("[1]"),
    asking("null"),
    asking('{"stream": true}'),
    asking('{"model": "x"}'),
  ];

  for (const body of bodies) {
    for (const path of ["/api/chat", "/api/chat/stream"]) {
      const response = await post(url, path, body);
      assert.equal(response.status, 422, `${path} ${body}`);
      assert.ok("detail" in ((await response.json()) as object));
    }
  }
});

void test("a body past the limit is refused", async (t) => {
  const url = await start(t, {});

  const response = await post(url, "/api/chat", asking(`{"x": "${"x".repeat(3 << 20)}"}`));

  assert.equal(response.status, 413);
});

void test("only a smaller positive whole number cuts the answer", async (t) => {
  const url = await start(t, { FAKE_ANSWER_TOKENS: "9" });
  const cuts: [string, number, string][] = [
    ["5", 5, "length"],
    ["9", 9, "stop"],
    ["0", 9, "stop"],
    ["-1", 9, "stop"],
    ["5.0", 9, "stop"],
    ["5e0", 9, "stop"],
    ['"5"', 9, "stop"],
    ["true", 9, "stop"],
    ["null", 9, "stop"],
    ["1".repeat(30), 9, "stop"],
  ];

  for (const [limit, tokens, reason] of cuts) {
    const [, answer] = await whole(url, asking(`{"max_tokens": ${limit}}`));
    assert.equal((answer.usage as { completion_tokens: number }).completion_tokens, tokens, limit);
    assert.equal(answer.finish_reason, reason, limit);
  }
});

void test("an upstream's failure takes the next token's place", async (t) => {
  const url = await start(t, { FAKE_ANSWER_TOKENS: "3" });

  for (const [status, after, made] of [
    [429, "0", 0],
    [504, "2", 2],
    [503, "9".repeat(20), 3],
  ] as const) {
    const body = asking(`{"fake_error": {"status": ${String(status)}, "after_tokens": ${after}}}`);
    const [got, { detail }] = await whole(url, body);
    assert.equal(got, status);
    const streamed = await events(url, body);
    assert.equal(streamed.length, made + 1);
    assert.deepEqual(streamed.at(-1), ["error", { status, detail }]);
  }
});

void test("a malformed fake_error is a 502", async (t) => {
  const url = await start(t, {});

  for (const error of [
    '"soon"',
    "[429]",
    "{}",
    '{"status": 500}',
    '{"status": 503.0}',
    '{"status": 503, "after_tokens": -1}',
    '{"status": 503, "after_tokens": null}',
  ]) {
    const body = asking(`{"fake_error": ${error}}`);
    const [status, { detail }] = await whole(url, body);
    assert.equal(status, 502, error);
    assert.deepEqual(await events(url, body), [["error", { status, detail }]]);
  }
});

void test("each token comes at its time, and the headers before", async (t) => {
  const url = await start(t, {
    FAKE_FIRST_TOKEN_MS: "100",
    FAKE_TOKEN_GAP_MS: "50",
    FAKE_ANSWER_TOKENS: "4",
  });

  const started = performance.now();
  const response = await post(url, "/api/chat/stream", asking("{}"));
  assert.ok(performance.now() - started < 100);
  let token = 0;
  for await (const chunk of response.body ?? []) {
    if (
      Buffer.from(chunk as Uint8Array)
        .toString()
        .startsWith("event: token")
    ) {
      assert.ok(performance.now() - started >= 100 + 50 * token);
      token++;
    }
  }
  assert.equal(token, 4);
  const again = performance.now();
  await whole(url, asking("{}"));
  assert.ok(performance.now() - again >= 250);
});

void test("a client that leaves stops the model", async (t) => {
  const stopped = Promise.withResolvers<undefined>();
  const waits = async (signal: AbortSignal): Promise<never> => {
    try {
      return await sleep(5000, undefined as never, { signal });
    } finally {
      stopped.resolve(undefined);
    }
  };
  const llm = stub({
    async *stream(_request, signal) {
      yield { event: "token", data: { text: "A" } };
      await waits(signal);
    },
    complete: (_request, signal) => waits(signal),
  });
  const url = await start(t, { llm });
  const leave = new AbortController();

  const response = await post(url, "/api/chat/stream", asking("{}"), leave.signal);
  await response.body?.getReader().read();
  const left = performance.now();
  leave.abort();
  await stopped.promise;

  assert.ok(performance.now() - left < 1000);
});

void test("an unexpected error is a 500, or cuts the stream", async (t) => {
  t.mock.method(console, "error", () => undefined);
  const url = await start(t, { llm: stub({}) });

  assert.equal((await post(url, "/api/chat", asking("{}"))).status, 500);
  const streamed = await post(url, "/api/chat/stream", asking("{}"));
  await assert.rejects(streamed.text());
});

void test("a client that reads slowly gets every event", async (t) => {
  const text = "x".repeat(1 << 20);
  const llm = stub({
    // eslint-disable-next-line @typescript-eslint/require-await
    async *stream() {
      for (let index = 0; index < 8; index++) {
        yield { event: "token", data: { text } };
      }
    },
  });
  const url = await start(t, { llm });

  const response = await post(url, "/api/chat/stream", asking("{}"));
  await sleep(100);

  assert.equal(parse(await response.text()).length, 8);
});

void test("told to stop, it finishes the open requests", async () => {
  const llm = createLlm(load({ FAKE_FIRST_TOKEN_MS: "200" }), TOKENS_FILE);
  const server = await serve(llm, 0);
  const answer = whole(urlOf(server), QUESTION);
  await sleep(100);

  await stop(server, llm);

  assert.equal((await answer)[0], 200);
});

void test("the healthcheck asks for readiness", async (t) => {
  const port = Number(new URL(await start(t, {})).port);
  assert.equal(await isReady(port), true);

  const server = await serve(stub({}), 0);
  const free = Number(new URL(urlOf(server)).port);
  await stop(server, stub({}));
  assert.equal(await isReady(free), false);
});

void test("an invalid setting is refused by name", () => {
  for (const [name, value] of [
    ["LLM_PROVIDER", "psychic"],
    ["LLM_BASE_URL", "fake-server:8080"],
    ["LLM_BASE_URL", "ftp://x"],
    ["LLM_MODEL", ""],
    ["LLM_API_KEY", ""],
    ["LLM_TIMEOUT_SECONDS", "0"],
    ["LLM_TIMEOUT_SECONDS", ""],
    ["LLM_TIMEOUT_SECONDS", "Infinity"],
    ["LLM_MAX_CONNECTIONS", "0"],
    ["FAKE_ANSWER_TOKENS", "0"],
    ["FAKE_REASONING_TOKENS", "-1"],
    ["FAKE_FIRST_TOKEN_MS", "1.5"],
    ["FAKE_TOKEN_GAP_MS", "soon"],
  ] as const) {
    assert.throws(() => load({ [name]: value }), new RegExp(`^Error: ${name} must be`));
  }
});

void test("a malformed tokens file is refused", (t) => {
  const folder = mkdtempSync(join(tmpdir(), "tokens-"));
  t.after(() => {
    rmSync(folder, { recursive: true });
  });
  const file = join(folder, "tokens.json");
  for (const content of ["", "{}", "[]", '["A", ""]']) {
    writeFileSync(file, content);
    assert.throws(() => loadTokens(file), content);
  }
  assert.throws(() => loadTokens(join(folder, "none.json")));
});
