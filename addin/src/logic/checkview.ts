import type {
  BudgetEvent,
  CheckAccepted,
  CheckEvent,
  CheckResponse,
  ProgressEvent,
} from "../api/types";

/** A check as the pane sees it while it streams in (DECISIONS D38). */
export function startView(accepted: CheckAccepted): CheckResponse {
  return {
    check_id: accepted.check_id,
    citation_count: accepted.citation_count,
    citations: [],
    summary: null,
    budget: null,
    progress: null,
  };
}

/** Apply one event. Never mutates; a repeated citation (after a reconnect) replaces the old. */
export function applyEvent(view: CheckResponse, ev: CheckEvent): CheckResponse {
  switch (ev.event) {
    case "citation": {
      const others = view.citations.filter((c) => c.id !== ev.data.id);
      return { ...view, citations: [...others, ev.data] };
    }
    case "progress":
      return { ...view, progress: ev.data };
    case "budget":
      return { ...view, budget: ev.data };
    case "done":
      return { ...view, summary: ev.data };
    case "error":
      return view; // the client turns it into an error the pane shows
  }
}

/** Plain-English line for the spinner while a check runs. */
export function stageLabel(progress: ProgressEvent | null): string {
  if (!progress) return "Checking citations…";
  const count = progress.total > 0 ? ` (${progress.done} of ${progress.total} citations done)` : "";
  switch (progress.stage) {
    case "queued":
      return "Waiting for another check to finish…";
    case "looking_up":
      return "Looking up citations…";
    case "quotes":
      return `Checking quotations against the opinions…${count}`;
    case "propositions":
      return `Checking what each case says…${count}`;
    default:
      return `Checking citations…${count}`;
  }
}

/** The warning to show after a check that hit a limit, or null. */
export function budgetNotice(budget: BudgetEvent | null): string | null {
  if (!budget || !budget.degraded) return null;
  if (!budget.checking_available) {
    return "The daily checking limit was reached during this check, so some quotations or propositions couldn't be checked. Try again later.";
  }
  if (!budget.ai_review_available) {
    return "AI review isn't available right now (daily limit). Propositions were checked by automated comparison only.";
  }
  return "Some citations couldn't be fully checked because of a checking limit. Try again later.";
}

/** Whether a check read the footnotes (D40). */
export type FootnoteStatus = "read" | "unsupported" | "failed";

/** What to tell the user when footnotes weren't checked; they're never skipped silently. */
export function footnoteNotice(status: FootnoteStatus | null): string | null {
  if (status === "unsupported") {
    return "Footnotes not checked (this version of Word can't read them). Check citations in footnotes by hand.";
  }
  if (status === "failed") {
    return "Footnotes not checked (Word couldn't read them this time). Try again, or check citations in footnotes by hand.";
  }
  return null;
}

/** Shown without WordApi 1.4, where Brieflint can't read or switch Track Changes (D41). */
export const TRACKING_UNAVAILABLE =
  "If Track Changes is on, Brieflint's marks will appear as revisions. Use Clear highlights before accepting or rejecting changes.";

/** What to say when the Track Changes guard couldn't do its job (D41). */
export function trackingNotice(problem: "suspend_failed" | "restore_failed"): string {
  if (problem === "restore_failed") {
    return "Brieflint couldn't turn Track Changes back on. Turn it on again in Review → Track Changes.";
  }
  return "Track Changes is on: Brieflint's marks appeared as revisions. Use Clear highlights before accepting or rejecting changes.";
}
