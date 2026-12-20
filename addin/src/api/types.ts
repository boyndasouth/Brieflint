/**
 * API contract (SPEC §6). Mirror of backend/src/brieflint/models.py: change both together.
 */

export type Location = "body" | "footnote";
export type Depth = "fast" | "full";
export type CitationKind = "full" | "short" | "id" | "supra" | "statute" | "other";
export type Verdict = "verified" | "warning" | "problem" | "unverifiable" | "not_checked";
export type CheckName = "existence" | "metadata" | "quote" | "proposition" | "pinpoint";
export type FindingStatus = "pass" | "fail" | "unknown";
export type Stage = "deterministic" | "nli" | "llm";
// DECISIONS D16: word-level diff between the brief's quote and the opinion. "gap" marks an
// ellipsis or bracketed insertion in the brief, where the opinion text in between is skipped.
export type DiffOp = "equal" | "insert" | "delete" | "replace" | "gap";
export type PropositionLabel = "supports" | "contradicts" | "not_addressed" | "";

export const MAX_REQUEST_CHARS = 200_000;

// POST /checks
export interface Paragraph {
  id: string;
  text: string;
  location?: Location; // default "body"
}

export interface CheckOptions {
  depth?: Depth; // default "full"
  privacy_mode?: boolean; // default false
}

export interface CheckRequest {
  paragraphs: Paragraph[];
  options?: CheckOptions;
}

export interface CheckAccepted {
  check_id: string;
  citation_count: number;
}

// Citation result object
export interface Evidence {
  snippet: string;
  source_url: string;
  verified: boolean;
}

/** One run of words (D16). equal: same; replace: changed; delete: only in the brief;
 * insert: only in the opinion. Each part keeps the spacing after its words. */
export interface DiffPart {
  op: DiffOp;
  brief: string;
  opinion: string;
}

/** C3 details (D16). `brief_text` is document text: shown, never logged or stored. */
export interface QuoteDetail {
  brief_text: string;
  opinion_text: string;
  opinion_type: string; // "lead", "combined", "dissent", "concurrence", ...
  opinion_author: string;
  notes: string[];
  diff: DiffPart[];
}

/** D22 item 2: a key term of the claim and how often it occurs in the whole opinion. */
export interface KeyTermHits {
  term: string;
  hits: number;
}

/** C4 details (D25). `claim` is document text: shown, never logged or stored.
 * `passage_text` is only ever verified opinion text. */
export interface PropositionDetail {
  claim: string;
  passage_text: string;
  rationale: string;
  label: PropositionLabel;
  opinion_type: string;
  opinion_author: string;
  key_terms: KeyTermHits[];
}

export interface Finding {
  check: CheckName;
  status: FindingStatus;
  summary: string;
  evidence: Evidence | null;
  stage: Stage;
  confidence: number;
  quote?: QuoteDetail | null; // C3 only (D16)
  proposition?: PropositionDetail | null; // C4 only (D25)
}

export interface ResolvedCase {
  cluster_id: number;
  case_name: string;
  court: string;
  date_filed: string;
  url: string;
}

export interface CitationResult {
  id: string;
  paragraph_id: string;
  matched_text: string;
  full_text: string;
  kind: CitationKind;
  resolves_to: string | null;
  resolved: ResolvedCase | null;
  verdict: Verdict;
  findings: Finding[];
  /** D35: checks that couldn't run on a cite whose verdict another finding set. */
  notes?: string[];
}

// SSE events (GET /checks/{id}/events, DECISIONS D38)
/** What the server is doing, so the pane can say "Waiting for another check to finish…". */
export type ProgressStage = "queued" | "looking_up" | "quotes" | "propositions";

/** `done` of `total` citations have their final result. */
export interface ProgressEvent {
  done: number;
  total: number;
  stage?: ProgressStage | null;
}

/** D39: something this check needed was rationed. No provider counters or reserve size. */
export interface BudgetEvent {
  degraded: boolean;
  /** The public CourtListener allowance for today isn't used up. */
  checking_available: boolean;
  /** AI review (the C4 judge) can still run today. */
  ai_review_available: boolean;
}

export interface CheckSummary {
  citations: number;
  verified: number;
  problems: number;
  warnings: number;
  unverifiable: number;
  not_checked: number;
  footnotes_checked: boolean;
  // D13: quotes not checked because the per-check opinion-fetch cap or the budget ran out.
  quotes_over_limit?: number;
  // D19: propositions not checked because the per-check opinion-fetch cap or the budget ran out.
  propositions_over_limit?: number;
}

export interface ErrorEvent {
  message: string;
}

export type CheckEvent =
  | { event: "citation"; data: CitationResult }
  | { event: "progress"; data: ProgressEvent }
  | { event: "budget"; data: BudgetEvent }
  | { event: "done"; data: CheckSummary }
  | { event: "error"; data: ErrorEvent };

// Client-side only (not a server response since D38): the pane's view of a check, assembled
// from the stream. `citations` are the `citation` events, `summary` the `done` payload.
export interface CheckResponse {
  check_id: string;
  citation_count: number;
  /** In the order they arrived; the list groups and sorts them. */
  citations: CitationResult[];
  /** The `done` payload; null while the check is still running. */
  summary: CheckSummary | null;
  /** The last `budget` event, if any. */
  budget: BudgetEvent | null;
  /** The last `progress` event, if any. */
  progress: ProgressEvent | null;
}

// GET /health, GET /budget
export interface Health {
  status: "ok";
  version: string;
}

/** GET /v1/budget (D39): only what a visitor needs to know. */
export interface Budget {
  degraded: boolean;
  /** A check can start today (public CourtListener allowance left). */
  checking_available: boolean;
  /** AI review (the C4 judge) can still run today. */
  ai_review_available: boolean;
  /** For the caller's own client. */
  checks_left_this_hour: number;
  /** Accepted checks today whose client IP couldn't be read (one shared bucket). */
  checks_without_client_ip_today: number;
}
