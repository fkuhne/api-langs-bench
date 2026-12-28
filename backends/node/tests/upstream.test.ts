/**
 * The upstream client, through the backend's API, against an upstream each test writes
 * (contract/README.md#the-upstream).
 */
import assert from "node:assert/strict";
import { once } from "node:events";
import {
  type IncomingHttpHeaders,
  type IncomingMessage,
  type ServerResponse,
  createServer,
} from "node:http";
import { type TestContext, test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";

import { type Variables, asking, events, post, start, urlOf, whole } from "./common.ts";

const USAGE =
  '{"completion_tokens":2,"prompt_tokens":1,"total_tokens":3,"prompt_tokens_details":{}}';
const usage = { prompt_tokens: 1, completion_tokens: 2, total_tokens: 3 };

interface Upstream {
  url: string;
  requests: { path: string | undefined; headers: IncomingHttpHeaders; body: string }[];
  /** The connections opened, and those closed. */
  opened: number;
  closed: number;
}

type Handler = (response: ServerResponse, request: IncomingMessage) => void;

/** An upstream that answers with `handler`, until the test ends. */
async function upstream(t: TestContext, handler: Handler): Promise<Upstream> {
  const server = createServer((request, response) => {
    let body = "";
    request.setEncoding("utf8").on("data", (piece: string) => (body += piece));
    request.on("end", () => {
      up.requests.push({ path: request.url, headers: request.headers, body });
      handler(response, request);
    });
  });
  const up: Upstream = { url: "", requests: [], opened: 0, closed: 0 };
  server.on("connection", (socket) => {
    up.opened++;
    socket.on("close", () => up.closed++);
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => {
    server.close();
    server.closeAllConnections();
  });
  up.url = urlOf(server);
  return up;
}

const answers =
  (status: number, body: string): Handler =>
  (response) => {
    response.writeHead(status).end(body);
  };

/** A backend that calls `up`, with these other variables. */
function backend(t: TestContext, up: Upstream, others: Variables = {}): Promise<string> {
  const variables = { LLM_PROVIDER: "openai-compatible", LLM_BASE_URL: `${up.url}/v1/` };
  return start(t, { ...variables, ...others });
}

const chunk = (delta: string): string =>
  `data: {"choices":[{"finish_reason":null,"index":0,"delta":${delta}}],"model":"m"}\n\n`;

void test("a whole answer is asked for and read", async (t) => {
  const message = '{"content":"A","reasoning_content":"Hm"}';
  const answer = `{"choices":[{"finish_reason":"length","message":${message}}],"model":"m","usage":${USAGE}}`;
  const up = await upstream(t, answers(200, answer));
  const url = await backend(t, up, { LLM_API_KEY: "secret" });
  const parameters = `"seed":5.0,"big":${"1".repeat(30)},"nested":{"a":[1.50,null]}`;

  const got = await whole(url, asking(`{${parameters}}`));

  const want = { content: "A", reasoning: "Hm", model: "m", finish_reason: "length", usage };
  assert.deepEqual(got, [200, want]);
  const [sent] = up.requests;
  assert.equal(sent?.path, "/v1/chat/completions");
  assert.equal(sent.headers.authorization, "Bearer secret");
  assert.equal(sent.headers["content-type"], "application/json");
  const messages = '"messages":[{"role":"user","content":"Hi"}]';
  assert.equal(sent.body, `{${parameters},"model":"local",${messages}}`);
});

void test("a whole answer with little in it", async (t) => {
  const choice = '{"finish_reason":"","message":{"content":null}}';
  const up = await upstream(t, answers(200, `{"choices":[${choice}],"usage":{"prompt_tokens":1}}`));
  const url = await backend(t, up, { LLM_MODEL: "mine" });

  const want = { content: "", reasoning: null, model: "mine", finish_reason: null, usage: null };
  assert.deepEqual(await whole(url, asking("{}")), [200, want]);
});

void test("a stream is read as servers write it, on one connection", async (t) => {
  // A comment; a chunk with only the role; both names of the reasoning; no space after the
  // colon; a carriage return; a chunk with both texts; empty ones; another field; and an accent
  // cut in two.
  const body = Buffer.from(
    ": ping\r\n\r\n" +
      chunk('{"role":"assistant","content":null}') +
      chunk('{"reasoning_content":"Hm"}') +
      'data:{"choices":[{"delta":{"reasoning":"so","content":"é"}}]}\r\n\r\n' +
      chunk('{"content":""}') +
      chunk("null") +
      "event: other\n\n" +
      'data: {"choices":[{"finish_reason":"stop","delta":{}}],"model":"m"}\n\n' +
      `data: {"choices":[],"usage":${USAGE}}\n\n` +
      "data: [DONE]\n\n",
  );
  const cut = body.indexOf("é") + 1;
  const up = await upstream(t, (response) => {
    response.write(body.subarray(0, cut));
    setTimeout(() => response.end(body.subarray(cut)), 20);
  });
  const url = await backend(t, up);

  for (let time = 0; time < 3; time++) {
    assert.deepEqual(await events(url, asking("{}")), [
      ["reasoning", { text: "Hm" }],
      ["reasoning", { text: "so" }],
      ["token", { text: "é" }],
      ["done", { model: "m", finish_reason: "stop", usage }],
    ]);
  }

  assert.equal(up.opened, 1);
  const sent = JSON.parse(up.requests[0]?.body ?? "") as Record<string, unknown>;
  assert.equal(sent.stream, true);
  assert.deepEqual(sent.stream_options, { include_usage: true });
});

void test("a stream may end without [DONE], or its last line's end", async (t) => {
  const up = await upstream(t, answers(200, 'data: {"choices":[{"delta":{"content":"A"}}]}'));
  const url = await backend(t, up);

  assert.deepEqual(await events(url, asking("{}")), [
    ["token", { text: "A" }],
    ["done", { model: "local", finish_reason: null, usage: null }],
  ]);
});

void test("a failed answer gets the contract's status, and its reason", async (t) => {
  for (const [status, body, want, reason] of [
    [429, "", 429, "rate-limiting"],
    [503, '{"error":{"message":" loading "}}', 503, "status 503: loading"],
    [529, '{"error":"busy"}', 503, "status 529: busy"],
    [400, '{"detail":"no"}', 502, "status 400: no"],
    [404, "not JSON", 502, "status 404."],
    [404, "null", 502, "status 404."],
    [200, "not JSON", 502, "can't read"],
    [200, '{"choices":[]}', 502, "can't read"],
  ] as const) {
    const up = await upstream(t, answers(status, body));
    const url = await backend(t, up);

    const [got, { detail }] = await whole(url, asking("{}"));

    assert.equal(got, want, body);
    assert.ok(String(detail).includes(reason), String(detail));
    if (status !== 200) {
      assert.deepEqual(await events(url, asking("{}")), [["error", { status: want, detail }]]);
    }
  }
});

void test("a failure inside a stream is mapped by its code", async (t) => {
  for (const [line, status] of [
    ['data: {"error":{"code":429,"message":"slow"}}', 429],
    ['data: {"error":{"code":503,"message":"down"}}', 503],
    ['data: {"error":{"code":400,"message":"no"}}', 502],
    ['data: {"error":{"code":"x","message":"no"}}', 502],
    ["data: not JSON", 502],
  ] as const) {
    const up = await upstream(t, answers(200, `${chunk('{"content":"A"}')}${line}\n\n`));
    const url = await backend(t, up);

    const [token, end] = await events(url, asking("{}"));

    assert.deepEqual(token, ["token", { text: "A" }]);
    assert.equal(end?.[0], "error");
    assert.equal((end[1] as { status: number }).status, status, line);
  }
});

void test("silence is a 504, and a cut connection a 503", async (t) => {
  const started = 'data: {"choices":[{"delta":{"content":"A"}}]}\n\n';
  const cases: [Handler, number][] = [
    [() => undefined, 504],
    [(response) => response.write(started), 504],
    [(response) => response.destroy(), 503],
    [(response) => response.write(started, () => response.destroy()), 503],
  ];
  for (const [handler, want] of cases) {
    const url = await backend(t, await upstream(t, handler), { LLM_TIMEOUT_SECONDS: "0.2" });

    assert.equal((await whole(url, asking("{}")))[0], want);
    const last = (await events(url, asking("{}"))).at(-1);
    assert.equal((last?.[1] as { status: number }).status, want);
  }
});

void test("an upstream that isn't there is a 503, and not ready", async (t) => {
  const server = createServer().listen(0, "127.0.0.1");
  await once(server, "listening");
  const url = await backend(t, { url: urlOf(server), requests: [], opened: 0, closed: 0 });
  server.close();
  await once(server, "close");

  assert.equal((await whole(url, asking("{}")))[0], 503);
  assert.equal((await fetch(`${url}/api/health/ready`)).status, 503);
});

void test("it is ready when the upstream answers one token, or refuses it", async (t) => {
  for (const [status, ready] of [
    [200, 200],
    [400, 200],
    [503, 503],
  ] as const) {
    const up = await upstream(t, answers(status, "{}"));
    const url = await backend(t, up);

    assert.equal((await fetch(`${url}/api/health/ready`)).status, ready);
    assert.deepEqual(JSON.parse(up.requests[0]?.body ?? ""), {
      model: "local",
      messages: [{ role: "user", content: "ping" }],
      max_tokens: 1,
    });
  }
});

void test("no more connections are opened than the setting allows", async (t) => {
  const up = await upstream(t, (response) => setTimeout(() => response.end("{}"), 100));
  const url = await backend(t, up, { LLM_MAX_CONNECTIONS: "1" });

  await Promise.all([whole(url, asking("{}")), whole(url, asking("{}"))]);

  assert.equal(up.requests.length, 2);
  assert.equal(up.opened, 1);
});

void test("a client that leaves closes the upstream's connection", async (t) => {
  const up = await upstream(t, (response) => response.write(chunk('{"content":"A"}')));
  const url = await backend(t, up);
  const leave = new AbortController();

  const response = await post(url, "/api/chat/stream", asking("{}"), leave.signal);
  await response.body?.getReader().read();
  leave.abort();

  for (let waited = 0; up.closed === 0 && waited < 100; waited++) {
    await sleep(10);
  }
  assert.equal(up.closed, 1);
});
