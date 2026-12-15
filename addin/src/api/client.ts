/* global fetch, AbortController, setTimeout, clearTimeout, RequestInit, Response */
import { API_BASE } from "../config";
import type { CheckRequest, CheckResponse, ErrorEvent, Health } from "./types";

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

/** POST /checks (DECISIONS D12: every result in one response until SSE in M6). */
export async function postCheck(body: CheckRequest, timeoutMs = 300_000): Promise<CheckResponse> {
  const response = await request(
    "/checks",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    timeoutMs
  );
  if (response.ok) {
    return (await response.json()) as CheckResponse;
  }
  let message = `The check failed (server error ${response.status}). Try again.`;
  try {
    const error = (await response.json()) as Partial<ErrorEvent>;
    if (typeof error.message === "string" && error.message) message = error.message;
  } catch {
    // keep the generic message
  }
  throw new ApiError(message, response.status);
}
