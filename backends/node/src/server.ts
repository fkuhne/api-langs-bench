/** The contract's four endpoints, on Express. */
import { once } from "node:events";

import express, {
  type ErrorRequestHandler,
  type Express,
  type Request,
  type Response,
} from "express";
import { ZodError } from "zod";

import { keepNumbers } from "./json.ts";
import { ChatRequest, type Llm, ServiceError } from "./llm.ts";

/** The largest body read, where Express's own limit is 100 kB: a long conversation is larger. */
const BODY_LIMIT = "2mb";

/** The contract's endpoints, under `/api`, answered by `llm`. */
export function createApp(llm: Llm): Express {
  const app = express();
  app.disable("x-powered-by");
  // The answers to a POST aren't cached, so their ETags would be work for nothing.
  app.disable("etag");
  const body = express.json({ limit: BODY_LIMIT, reviver: keepNumbers, type: () => true });

  app.get("/api/health", (_request, response) => {
    response.json({ status: "ok" });
  });

  app.get("/api/health/ready", async (_request, response) => {
    const ready = await llm.ready();
    const status = ready ? "ok" : "unavailable";
    response.status(ready ? 200 : 503).json({ status, checks: { llm: status } });
  });

  app.post("/api/chat", body, async (request: Request, response: Response) => {
    response.json(await llm.complete(ChatRequest.parse(request.body), leaving(response)));
  });

  app.post("/api/chat/stream", body, async (request: Request, response: Response) => {
    const chat = ChatRequest.parse(request.body);
    const signal = leaving(response);
    response.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
    response.flushHeaders();
    try {
      for await (const { event, data } of llm.stream(chat, signal)) {
        await send(response, event, data, signal);
      }
    } catch (error) {
      if (signal.aborted) {
        // The client has left, and there's no one to tell.
        return;
      }
      if (!(error instanceof ServiceError)) {
        throw error;
      }
      // The status has gone out, so the failure is an event.
      console.warn("a streamed answer ended with an error:", error.message);
      await send(response, "error", { status: error.status, detail: error.message }, signal);
    }
    response.end();
  });

  app.use(answerError);
  return app;
}

/** Aborts once the client leaves, which stops the model. */
function leaving(response: Response): AbortSignal {
  const controller = new AbortController();
  response.once("close", () => {
    if (!response.writableFinished) {
      controller.abort();
    }
  });
  return controller.signal;
}

/** Writes one server-sent event, and waits while the client reads slower than it's sent. */
async function send(
  response: Response,
  event: string,
  data: object,
  signal: AbortSignal,
): Promise<void> {
  if (!response.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)) {
    await once(response, "drain", { signal });
  }
}

/** Answers an invalid body with 422, and an upstream's failure with its status. */
const answerError: ErrorRequestHandler = (error: unknown, _request, response, next) => {
  if (response.destroyed || response.headersSent) {
    // Express closes a connection whose answer has started.
    next(error);
  } else if (error instanceof ServiceError) {
    if (error.status >= 500) {
      console.warn("the upstream failed:", error.message);
    }
    response.status(error.status).json({ detail: error.message });
  } else if (error instanceof ZodError) {
    response.status(422).json({ detail: error.issues });
  } else if (error instanceof SyntaxError) {
    // express.json()'s, for a body that isn't JSON.
    response.status(422).json({ detail: error.message });
  } else {
    // Express answers express.json()'s other errors, such as a body too large, with their status.
    next(error);
  }
};
