/* global Office, Word */
import {
  createTrackingGuard,
  type TrackingHost,
  type TrackingMode,
  type TrackingProblem,
  type WithTrackingSuspended,
} from "../logic/tracking";

/** Document.changeTrackingMode: WordApi 1.4, read/write (D41). */
export function canControlTracking(): boolean {
  try {
    return Office.context.requirements.isSetSupported("WordApi", "1.4");
  } catch {
    return false;
  }
}

const wordHost: TrackingHost = {
  read: () =>
    Word.run(async (context) => {
      const doc = context.document;
      doc.load("changeTrackingMode");
      await context.sync();
      return doc.changeTrackingMode as TrackingMode;
    }),
  write: (mode) =>
    Word.run(async (context) => {
      context.document.changeTrackingMode = mode as Word.ChangeTrackingMode;
      await context.sync();
    }),
};

const listeners = new Set<(problem: TrackingProblem) => void>();

/** The pane listens for tracking problems to tell the user (D41). Returns an unsubscribe. */
export function onTrackingProblem(listener: (problem: TrackingProblem) => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

let guard: WithTrackingSuspended | null = null;

/** Run one Brieflint write batch with Track Changes off, restoring the user's mode after it. */
export const withTrackingSuspended: WithTrackingSuspended = (batch) => {
  guard ??= createTrackingGuard(canControlTracking() ? wordHost : null, (problem) =>
    listeners.forEach((l) => l(problem))
  );
  return guard(batch);
};
