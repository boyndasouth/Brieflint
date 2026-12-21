/* global setTimeout */
import { describe, expect, it } from "vitest";
import {
  createTrackingGuard,
  type TrackingHost,
  type TrackingMode,
  type TrackingProblem,
} from "./tracking";

function fakeHost(initial: TrackingMode) {
  const log: string[] = [];
  const state = { mode: initial, failRead: false, failWrite: false, failRestore: false };
  const host: TrackingHost = {
    async read() {
      if (state.failRead) throw new Error("read");
      log.push(`read:${state.mode}`);
      return state.mode;
    },
    async write(mode) {
      if (state.failWrite || (state.failRestore && mode !== "Off")) throw new Error("write");
      log.push(`write:${mode}`);
      state.mode = mode;
    },
  };
  return { host, state, log };
}

function guard(host: TrackingHost | null) {
  const problems: TrackingProblem[] = [];
  return { run: createTrackingGuard(host, (p) => problems.push(p)), problems };
}

describe("withTrackingSuspended (D41)", () => {
  it.each(["TrackAll", "TrackMineOnly"] as const)(
    "turns %s off for the batch and restores exactly that mode",
    async (mode) => {
      const { host, state } = fakeHost(mode);
      const { run, problems } = guard(host);
      const seen = await run(async () => state.mode);
      expect(seen).toBe("Off");
      expect(state.mode).toBe(mode);
      expect(problems).toEqual([]);
    }
  );

  it("leaves Off alone: no writes at all", async () => {
    const { host, log } = fakeHost("Off");
    const { run } = guard(host);
    await run(async () => 1);
    expect(log).toEqual(["read:Off"]);
  });

  it("restores after the batch throws, and rethrows", async () => {
    const { host, state } = fakeHost("TrackAll");
    const { run } = guard(host);
    await expect(
      run(async () => {
        throw new Error("Word failed");
      })
    ).rejects.toThrow("Word failed");
    expect(state.mode).toBe("TrackAll");
  });

  it("doesn't overwrite a mode the user picked during the batch", async () => {
    const { host, state } = fakeHost("TrackAll");
    const { run } = guard(host);
    await run(async () => {
      state.mode = "TrackMineOnly"; // user clicked Review → Track Changes → Just Mine
    });
    expect(state.mode).toBe("TrackMineOnly");
  });

  it("queues overlapping batches so the second never captures Off as the user's mode", async () => {
    const { host, state } = fakeHost("TrackAll");
    const { run } = guard(host);
    const order: string[] = [];
    let release!: () => void;
    const first = run(
      () =>
        new Promise<void>((resolve) => {
          order.push(`first starts (${state.mode})`);
          release = () => {
            order.push("first ends");
            resolve();
          };
        })
    );
    const second = run(async () => {
      order.push(`second starts (${state.mode})`);
    });
    await Promise.resolve();
    await new Promise((r) => setTimeout(r, 0));
    expect(order).toEqual(["first starts (Off)"]); // second is waiting
    release();
    await Promise.all([first, second]);
    expect(order).toEqual(["first starts (Off)", "first ends", "second starts (Off)"]);
    expect(state.mode).toBe("TrackAll");
  });

  it("a failed batch doesn't block the queue", async () => {
    const { host } = fakeHost("TrackAll");
    const { run } = guard(host);
    await expect(run(async () => Promise.reject(new Error("x")))).rejects.toThrow();
    await expect(run(async () => "next")).resolves.toBe("next");
  });

  it("runs the batch with tracking on if it can't be turned off, and says so", async () => {
    const { host, state } = fakeHost("TrackAll");
    state.failWrite = true;
    const { run, problems } = guard(host);
    const seen = await run(async () => state.mode);
    expect(seen).toBe("TrackAll");
    expect(problems).toEqual(["suspend_failed"]);
  });

  it("reports a failed restore and still returns the batch result", async () => {
    const { host, state } = fakeHost("TrackAll");
    state.failRestore = true;
    const { run, problems } = guard(host);
    await expect(run(async () => "done")).resolves.toBe("done");
    expect(problems).toEqual(["restore_failed"]);
  });

  it("without WordApi 1.4 (no host) just runs the batch", async () => {
    const { run, problems } = guard(null);
    await expect(run(async () => 7)).resolves.toBe(7);
    expect(problems).toEqual([]);
  });
});
