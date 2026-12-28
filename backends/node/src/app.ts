/** Starts the backend: the model's client the settings name, and the server until it's stopped. */
import { once } from "node:events";
import { type Server, createServer } from "node:http";

import { Fake, loadTokens } from "./fake.ts";
import type { Llm } from "./llm.ts";
import { createApp } from "./server.ts";
import type { Settings } from "./settings.ts";
import { Upstream } from "./upstream.ts";

/** Where every backend listens in its container (spec/decisions/0011). */
export const PORT = 8000;

/** How long open requests get to finish once the backend is told to stop. */
const SHUTDOWN_GRACE_MS = 10_000;

/** The client `settings` name: the upstream's, or the in-process fake. */
export function createLlm(settings: Settings, tokensFile: string): Llm {
  return settings.provider === "fake"
    ? new Fake(settings.fake, loadTokens(tokensFile))
    : new Upstream(settings);
}

/**
 * Serves on `port` of every interface of the container. Compose publishes it on 127.0.0.1 only
 * (spec/decisions/0008).
 */
export async function serve(llm: Llm, port: number): Promise<Server> {
  const server = createServer(createApp(llm));
  server.listen(port, "0.0.0.0");
  await once(server, "listening");
  return server;
}

/** Takes no more requests, gives the open ones time to finish, and closes the rest. */
export async function stop(server: Server, llm: Llm, graceMs = SHUTDOWN_GRACE_MS): Promise<void> {
  const timer = setTimeout(() => {
    server.closeAllConnections();
  }, graceMs);
  // It closes the idle connections too.
  server.close();
  await once(server, "close");
  clearTimeout(timer);
  await llm.close();
}

/** Whether the backend on `port` of this machine says it's ready within 4 seconds, for Compose. */
export async function isReady(port: number): Promise<boolean> {
  try {
    const url = `http://127.0.0.1:${String(port)}/api/health/ready`;
    return (await fetch(url, { signal: AbortSignal.timeout(4000) })).ok;
  } catch {
    return false;
  }
}
