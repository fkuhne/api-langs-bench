/**
 * The Node.js backend's command. With the argument `healthcheck`, it asks a running backend whether
 * it's ready; otherwise it serves until it's told to stop.
 */
import { PORT, createLlm, isReady, serve, stop } from "./app.ts";
import { TOKENS_FILE } from "./fake.ts";
import { load } from "./settings.ts";

if (process.argv[2] === "healthcheck") {
  process.exitCode = (await isReady(PORT)) ? 0 : 1;
} else {
  const llm = createLlm(load(process.env), TOKENS_FILE);
  const server = await serve(llm, PORT);
  console.info("listening on port", PORT);
  // As process 1 of its container, Node.js has no default for these signals.
  for (const signal of ["SIGINT", "SIGTERM"]) {
    process.once(signal, () => void stop(server, llm));
  }
}
