/* global Response, ReadableStream, TextEncoder, RequestInit, fetch */
import { describe, expect, it, vi } from "vitest";
import { ApiError, streamCheck } from "./client";
import type { CheckEvent } from "./types";
import { applyEvent, budgetNotice, stageLabel, startView } from "../logic/checkview";

const enc = new TextEncoder();

function msg(id: number, event: string, data: unknown): string {
  return `id: ${id}\r\nevent: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`;
}

/** A Response whose body yields `chunks`, then either ends or errors (a dropped connection). */
function sse(chunks: string[], end: "close" | "drop" = "close"): Response {
  let i = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (i < chunks.length) controller.enqueue(enc.encode(chunks[i++]));
      else if (end === "drop") controller.error(new TypeError("network error"));
      else controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

const cite = (id: string) => ({ id, verdict: "verified" });
const DONE = { citations: 2, verified: 2, problems: 0, warnings: 0, unverifiable: 0 };

function fakeFetch(responses: Array<Response | Error>) {
  const calls: Array<Record<string, string>> = [];
  const fn = vi.fn(async (_url: string, init?: RequestInit) => {
    const raw = (init?.headers ?? {}) as Record<string, string>;
    calls.push(Object.fromEntries(Object.entries(raw).map(([k, v]) => [k.toLowerCase(), v])));
    const next = responses.shift();
    if (!next) throw new Error("no more responses");
    if (next instanceof Error) throw next;
    return next;
  });
  return { fn: fn as unknown as typeof fetch, calls };
}

const noSleep = async (): Promise<void> => undefined;

describe("streamCheck", () => {
  it("delivers events in order, ignores heartbeats, resolves on done", async () => {
    const { fn } = fakeFetch([
      sse([
        msg(1, "progress", { done: 0, total: 2, stage: "looking_up" }),
        ": ping - x\r\n\r\n",
        msg(2, "citation", cite("c1")),
        msg(3, "citation", cite("c2")),
        msg(4, "done", DONE),
      ]),
    ]);
    const seen: string[] = [];
    await streamCheck("chk_1", (ev) => seen.push(ev.event), { fetchImpl: fn, sleep: noSleep });
    expect(seen).toEqual(["progress", "citation", "citation", "done"]);
  });

  it("reconnects after a drop with Last-Event-ID, losing and repeating nothing", async () => {
    const { fn, calls } = fakeFetch([
      sse([msg(1, "progress", { done: 0, total: 2 }), msg(2, "citation", cite("c1"))], "drop"),
      new TypeError("offline for a moment"),
      sse([msg(3, "citation", cite("c2")), msg(4, "done", DONE)]),
    ]);
    const ids: string[] = [];
    await streamCheck(
      "chk_1",
      (ev) => {
        if (ev.event === "citation") ids.push((ev.data as { id: string }).id);
      },
      { fetchImpl: fn, sleep: noSleep }
    );
    expect(ids).toEqual(["c1", "c2"]);
    expect(calls[0]["last-event-id"]).toBeUndefined();
    expect(calls[1]["last-event-id"]).toBe("2");
    expect(calls[2]["last-event-id"]).toBe("2");
  });

  it("turns an error event into the server's plain message", async () => {
    const { fn } = fakeFetch([
      sse([msg(1, "error", { message: "Something went wrong while checking. Try again." })]),
    ]);
    await expect(streamCheck("chk_1", () => undefined, { fetchImpl: fn })).rejects.toEqual(
      new ApiError("Something went wrong while checking. Try again.")
    );
  });

  it("gives up with a plain message after repeated failures", async () => {
    const { fn } = fakeFetch([new TypeError("x"), new TypeError("x"), new TypeError("x")]);
    const err = await streamCheck("chk_1", () => undefined, {
      fetchImpl: fn,
      sleep: noSleep,
      maxReconnects: 2,
    }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).message).toMatch(/Lost the connection/);
  });

  it("reports an expired check (404) without retrying", async () => {
    const expired = new Response(
      JSON.stringify({ message: "This check has finished or expired." }),
      {
        status: 404,
      }
    );
    const { fn } = fakeFetch([expired]);
    await expect(streamCheck("chk_1", () => undefined, { fetchImpl: fn })).rejects.toMatchObject({
      message: "This check has finished or expired.",
      status: 404,
    });
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it("reconnects when the line goes silent (no heartbeat) for the idle timeout", async () => {
    const silent = new Response(new ReadableStream<Uint8Array>({ pull: () => undefined }), {
      status: 200,
    });
    const { fn, calls } = fakeFetch([silent, sse([msg(1, "done", DONE)])]);
    await streamCheck("chk_1", () => undefined, {
      fetchImpl: fn,
      sleep: noSleep,
      idleTimeoutMs: 20,
    });
    expect(calls).toHaveLength(2);
  });
});

describe("check view", () => {
  it("builds up as events arrive; a repeated citation replaces the earlier one", () => {
    let v = startView({ check_id: "chk_1", citation_count: 2 });
    const events: CheckEvent[] = [
      { event: "progress", data: { done: 0, total: 2, stage: "quotes" } },
      { event: "citation", data: cite("c1") as never },
      { event: "citation", data: { ...cite("c1"), verdict: "problem" } as never },
      {
        event: "budget",
        data: { degraded: true, checking_available: true, ai_review_available: false },
      },
      { event: "done", data: DONE as never },
    ];
    for (const ev of events) v = applyEvent(v, ev);
    expect(v.citations).toEqual([{ id: "c1", verdict: "problem" }]);
    expect(v.summary).toEqual(DONE);
    expect(budgetNotice(v.budget)).toMatch(/AI review isn't available/);
  });

  it("labels each stage in plain English", () => {
    expect(stageLabel({ done: 0, total: 3, stage: "queued" })).toBe(
      "Waiting for another check to finish…"
    );
    expect(stageLabel({ done: 1, total: 3, stage: "propositions" })).toBe(
      "Checking what each case says… (1 of 3 citations done)"
    );
    expect(
      budgetNotice({ degraded: true, checking_available: false, ai_review_available: true })
    ).toMatch(/daily checking limit was reached/);
    expect(budgetNotice(null)).toBeNull();
  });
});
