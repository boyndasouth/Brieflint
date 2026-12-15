/* global setTimeout */

export interface WakeOptions {
  /** Give up after this long (configurable: Spaces cold starts can exceed 60 s). */
  timeoutMs: number;
  /** Show "waking server" only if the server hasn't answered within this long. */
  graceMs?: number;
  /** Per-ping timeout. */
  pingTimeoutMs?: number;
  /** Backoff between attempts: first delay, doubling up to maxDelayMs. */
  firstDelayMs?: number;
  maxDelayMs?: number;
  now?: () => number;
  sleep?: (ms: number) => Promise<void>;
  /** Called once, when the server is slow to answer (cold start). */
  onWaking?: () => void;
}

const realSleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Ping /health until it answers or `timeoutMs` passes (SPEC §7.4 "waking server").
 * Resolves "ready" or "timeout"; never throws.
 */
export async function waitForServer(
  ping: (timeoutMs: number) => Promise<boolean>,
  options: WakeOptions
): Promise<"ready" | "timeout"> {
  const now = options.now ?? Date.now;
  const sleep = options.sleep ?? realSleep;
  const graceMs = options.graceMs ?? 1500;
  const pingTimeoutMs = options.pingTimeoutMs ?? 10_000;
  const maxDelayMs = options.maxDelayMs ?? 10_000;
  let delay = options.firstDelayMs ?? 2000;
  const start = now();
  let waking = false;
  const markWaking = (): void => {
    if (!waking) {
      waking = true;
      options.onWaking?.();
    }
  };

  for (;;) {
    const remaining = options.timeoutMs - (now() - start);
    if (remaining <= 0) return "timeout";
    const attempt = ping(Math.min(pingTimeoutMs, remaining));
    // A slow first answer is the cold-start case: say so while we wait.
    const slow = await Promise.race([attempt.then(() => false), sleep(graceMs).then(() => true)]);
    if (slow) markWaking();
    if (await attempt) return "ready";
    markWaking();
    const left = options.timeoutMs - (now() - start);
    if (left <= 0) return "timeout";
    await sleep(Math.min(delay, left));
    delay = Math.min(delay * 2, maxDelayMs);
  }
}
