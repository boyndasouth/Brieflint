/* global fetch, AbortController, setTimeout, clearTimeout, RequestInit, Response, TextDecoder, ReadableStreamDefaultReader */
import { API_BASE } from "../config";
import { SseParser } from "../logic/sse";
import type { Budget, CheckAccepted, CheckEvent, CheckRequest, ErrorEvent, Health } from "./types";

/** An error whose message is plain English, safe to show in the pane. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status?: number
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const UNREACHABLE = "Couldn't reach the Brieflint server. Check your connection and try again.";

async function request(path: string, init: RequestInit, timeoutMs: number): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(`${API_BASE}${path}`, { ...init, signal: controller.signal });
  } catch {
    throw new ApiError(UNREACHABLE);
  } finally {
    clearTimeout(timer);
  }
}

/** GET /health. Resolves true when the server answers "ok". Never throws. */
export async function ping(timeoutMs = 10_000): Promise<boolean> {
  try {
    const response = await request("/health", { method: "GET" }, timeoutMs);
    if (!response.ok) return false;
    const body = (await response.json()) as Health;
    return body.status === "ok";
  } catch {
    return false;
  }
}

async function messageOf(response: Response, fallback: string): Promise<string> {
  try {
    const error = (await response.json()) as Partial<ErrorEvent>;
    if (typeof error.message === "string" && error.message) return error.message;
  } catch {
    // keep the fallback
  }
  return fallback;
}

/**
 * POST /checks (DECISIONS D38): starts a check and answers 202 with its id. Errors carry the
 * server's plain-English message (too long, too many checks this hour, daily limit, busy).
 */
export async function startCheck(body: CheckRequest, timeoutMs = 120_000): Promise<CheckAccepted> {
  const response = await request(
    "/checks",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    timeoutMs
  );
  if (response.status === 202) return (await response.json()) as CheckAccepted;
  const fallback = `The check couldn't start (server error ${response.status}). Try again.`;
  throw new ApiError(await messageOf(response, fallback), response.status);
}

/** GET /budget (D39). Null if the server can't say; never throws. */
export async function getBudget(timeoutMs = 10_000): Promise<Budget | null> {
  try {
    const response = await request("/budget", { method: "GET" }, timeoutMs);
    return response.ok ? ((await response.json()) as Budget) : null;
  } catch {
    return null;
  }
}

const LOST =
  "Lost the connection to the Brieflint server while checking. Check your connection and run the check again.";
const EXPIRED = "This check has finished or expired. Run the check again.";
const KNOWN_EVENTS = new Set(["citation", "progress", "budget", "done", "error"]);

export interface StreamOptions {
  /** Reconnect attempts in a row without receiving an event, before giving up. */
  maxReconnects?: number;
  /** Reconnect if nothing (not even a heartbeat) arrives for this long. */
  idleTimeoutMs?: number;
  /** Wait before reconnecting: first delay, doubled each time. */
  reconnectDelayMs?: number;
  fetchImpl?: typeof fetch;
  sleep?: (ms: number) => Promise<void>;
}

const realSleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * GET /checks/{id}/events (SSE). Calls `onEvent` for each citation, progress, budget and done
 * event, and resolves after `done`. An `error` event rejects with its plain-English message. A
 * dropped or silent connection is reopened with Last-Event-ID, so nothing is lost or repeated.
 */
export async function streamCheck(
  checkId: string,
  onEvent: (ev: CheckEvent) => void,
  options: StreamOptions = {}
): Promise<void> {
  const doFetch = options.fetchImpl ?? fetch;
  const sleep = options.sleep ?? realSleep;
  const maxReconnects = options.maxReconnects ?? 4;
  const idleTimeoutMs = options.idleTimeoutMs ?? 45_000;
  let delay = options.reconnectDelayMs ?? 1000;
  let lastEventId: string | null = null;
  let failures = 0;

  for (;;) {
    let finished = false;
    let failure: string | null = null;
    const parser = new SseParser((m) => {
      if (m.id !== null) lastEventId = m.id;
      if (!KNOWN_EVENTS.has(m.event)) return;
      let data: unknown;
      try {
        data = JSON.parse(m.data);
      } catch {
        return;
      }
      failures = 0;
      if (m.event === "error") {
        finished = true;
        const message = (data as Partial<ErrorEvent>).message;
        failure = typeof message === "string" && message ? message : LOST;
        return;
      }
      onEvent({ event: m.event, data } as CheckEvent);
      if (m.event === "done") finished = true;
    });

    const controller = new AbortController();
    let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    let idle: ReturnType<typeof setTimeout> | undefined;
    const arm = (): void => {
      if (idle !== undefined) clearTimeout(idle);
      idle = setTimeout(() => {
        // Silent line: drop it and reconnect. Cancel the reader too, in case the body
        // doesn't notice the abort (then read() would wait forever).
        controller.abort();
        void reader?.cancel().catch(() => undefined);
      }, idleTimeoutMs);
    };
    try {
      arm();
      const headers: Record<string, string> = { Accept: "text/event-stream" };
      if (lastEventId !== null) headers["Last-Event-ID"] = lastEventId;
      const response = await doFetch(`${API_BASE}/checks/${encodeURIComponent(checkId)}/events`, {
        method: "GET",
        headers,
        signal: controller.signal,
      });
      if (response.status === 404) throw new ApiError(await messageOf(response, EXPIRED), 404);
      if (response.ok && response.body) {
        reader = response.body.getReader();
        const decoder = new TextDecoder();
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          arm();
          parser.feed(decoder.decode(value, { stream: true }));
          if (finished) {
            void reader.cancel().catch(() => undefined);
            break;
          }
        }
        parser.feed(decoder.decode());
      }
    } catch (e) {
      if (e instanceof ApiError) throw e;
      // a network drop or the idle watchdog: reconnect below
    } finally {
      if (idle !== undefined) clearTimeout(idle);
    }
    if (failure !== null) throw new ApiError(failure);
    if (finished) return;
    failures += 1;
    if (failures > maxReconnects) throw new ApiError(LOST);
    await sleep(delay);
    delay = Math.min(delay * 2, 15_000);
  }
}
