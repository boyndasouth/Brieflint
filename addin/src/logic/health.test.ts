/* global setTimeout */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { waitForServer } from "./health";

/** A ping that answers `answers[i]` after `latencyMs` on call i (last answer repeats). */
function fakePing(answers: boolean[], latencyMs: number | number[] = 100) {
  let call = 0;
  const fn = vi.fn((timeoutMs: number) => {
    void timeoutMs; // recorded in mock.calls; asserted in the timeout test
    const i = call++;
    const answer = answers[Math.min(i, answers.length - 1)];
    const latency = Array.isArray(latencyMs)
      ? latencyMs[Math.min(i, latencyMs.length - 1)]
      : latencyMs;
    return new Promise<boolean>((resolve) => setTimeout(() => resolve(answer), latency));
  });
  return fn;
}

async function run<T>(promise: Promise<T>, advanceMs: number): Promise<T> {
  await vi.advanceTimersByTimeAsync(advanceMs);
  return promise;
}

describe("waitForServer", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("is ready at once when the server answers quickly, without a waking state", async () => {
    const onWaking = vi.fn();
    const ping = fakePing([true]);
    await expect(run(waitForServer(ping, { timeoutMs: 120_000, onWaking }), 1_000)).resolves.toBe(
      "ready"
    );
    expect(onWaking).not.toHaveBeenCalled();
    expect(ping).toHaveBeenCalledTimes(1);
  });

  it("shows waking while a cold server comes up, then becomes ready", async () => {
    const onWaking = vi.fn();
    const ping = fakePing([false, false, false, true]);
    await expect(run(waitForServer(ping, { timeoutMs: 120_000, onWaking }), 60_000)).resolves.toBe(
      "ready"
    );
    expect(onWaking).toHaveBeenCalledTimes(1);
    expect(ping).toHaveBeenCalledTimes(4);
  });

  it("shows waking when the first answer is slow even if it succeeds", async () => {
    const onWaking = vi.fn();
    const ping = fakePing([true], 5_000);
    await expect(run(waitForServer(ping, { timeoutMs: 120_000, onWaking }), 10_000)).resolves.toBe(
      "ready"
    );
    expect(onWaking).toHaveBeenCalledTimes(1);
  });

  it("gives up after the configured timeout", async () => {
    const ping = fakePing([false]);
    const start = Date.now();
    const result = waitForServer(ping, { timeoutMs: 30_000 });
    await expect(run(result, 60_000)).resolves.toBe("timeout");
    // Each ping is capped at the time left, so it stops close to the deadline.
    expect(Date.now() - start).toBeLessThanOrEqual(60_000);
    expect(ping.mock.calls.every(([t]) => t <= 30_000)).toBe(true);
  });

  it("keeps trying past 60 s when the timeout is longer (slow Spaces cold start)", async () => {
    const answers = Array(12).fill(false).concat([true]);
    const ping = fakePing(answers, 1_000);
    const result = waitForServer(ping, { timeoutMs: 180_000 });
    await expect(run(result, 180_000)).resolves.toBe("ready");
    expect(ping.mock.calls.length).toBe(13);
  });
});
