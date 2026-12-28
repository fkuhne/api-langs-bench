/** What the tests share: a backend on a real socket, and what it answers. */
import assert from "node:assert/strict";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import type { TestContext } from "node:test";

import { createLlm, serve, stop } from "../src/app.ts";
import { TOKENS_FILE } from "../src/fake.ts";
import type { Llm } from "../src/llm.ts";
import { load } from "../src/settings.ts";

export type Variables = Record<string, string>;
export type Event = [name: string, data: unknown];

export function urlOf(server: { address(): AddressInfo | string | null }): string {
  return `http://127.0.0.1:${String((server.address() as AddressInfo).port)}`;
}

/** Starts a backend with these variables, or this model, until the test ends. */
export async function start(t: TestContext, from: Variables | { llm: Llm }): Promise<string> {
  const llm = isLlm(from) ? from.llm : createLlm(load(from), TOKENS_FILE);
  const server: Server = await serve(llm, 0);
  t.after(() => stop(server, llm, 0));
  return urlOf(server);
}

function isLlm(from: Variables | { llm: Llm }): from is { llm: Llm } {
  return typeof from.llm === "object";
}

export function post(
  url: string,
  path: string,
  body: string,
  signal: AbortSignal | null = null,
): Promise<Response> {
  const headers = { "Content-Type": "application/json" };
  return fetch(url + path, { method: "POST", headers, body, signal });
}

/** A one-message request with these parameters. */
export function asking(parameters: string): string {
  return `{"messages": [{"role": "user", "content": "Hi"}], "parameters": ${parameters}}`;
}

/** The whole answer's status and body. */
export async function whole(url: string, body: string): Promise<[number, Record<string, unknown>]> {
  const response = await post(url, "/api/chat", body);
  return [response.status, (await response.json()) as Record<string, unknown>];
}

/** A stream's events, each its name and its data. */
export async function events(url: string, body: string): Promise<Event[]> {
  const response = await post(url, "/api/chat/stream", body);
  assert.equal(response.status, 200);
  return parse(await response.text());
}

export function parse(text: string): Event[] {
  return text
    .split("\n\n")
    .slice(0, -1)
    .map((block) => {
      const found = /^event: (\w+)\ndata: (.*)$/.exec(block);
      assert.ok(found, block);
      return [found[1] ?? "", JSON.parse(found[2] ?? "")];
    });
}
