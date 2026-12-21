/**
 * Track Changes guard for Brieflint's writes (D41, Accepted 2026-12-20).
 *
 * Every write batch (one mark batch, one Clear, one comment add or remove) runs with change
 * tracking off and the user's mode put back right after the batch, so a closed pane or a crash
 * between batches never leaves tracking off.
 *
 * - Batches never overlap: they run one after another through one queue, so a second batch can't
 *   capture "Off" (set by the first) as the user's mode.
 * - The mode captured at the start of a batch is restored in `finally`, after errors too.
 * - If the user changed the mode during the batch (it is no longer "Off"), their change stands.
 * - With co-authors on the web the mode is document-wide, so the off-window briefly affects
 *   others too; batches are kept short.
 */

export type TrackingMode = "Off" | "TrackAll" | "TrackMineOnly";

export interface TrackingHost {
  read(): Promise<TrackingMode>;
  write(mode: TrackingMode): Promise<void>;
}

/** "suspend_failed": tracking couldn't be turned off, so the batch ran with it on.
 *  "restore_failed": tracking couldn't be turned back on. */
export type TrackingProblem = "suspend_failed" | "restore_failed";

export type WithTrackingSuspended = <T>(batch: () => Promise<T>) => Promise<T>;

export function createTrackingGuard(
  host: TrackingHost | null,
  onProblem: (problem: TrackingProblem) => void
): WithTrackingSuspended {
  let tail: Promise<unknown> = Promise.resolve();

  const runOne = async <T>(batch: () => Promise<T>): Promise<T> => {
    if (!host) return batch();
    let captured: TrackingMode | null = null;
    try {
      const mode = await host.read();
      if (mode !== "Off") {
        captured = mode;
        await host.write("Off");
      }
    } catch {
      // Couldn't read or switch (e.g. protected document): write anyway, and say so.
      // If the read worked but the switch didn't, tracking is still on: nothing to restore.
      onProblem("suspend_failed");
      captured = null;
    }
    try {
      return await batch();
    } finally {
      if (captured !== null) {
        try {
          // Only undo our own "Off": a mode the user picked meanwhile stays.
          if ((await host.read()) === "Off") await host.write(captured);
        } catch {
          onProblem("restore_failed");
        }
      }
    }
  };

  return <T>(batch: () => Promise<T>): Promise<T> => {
    const result = tail.then(
      () => runOne(batch),
      () => runOne(batch)
    );
    tail = result.catch(() => undefined);
    return result;
  };
}
