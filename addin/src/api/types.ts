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

export interface Finding {
  check: CheckName;
  status: FindingStatus;
  summary: string;
  evidence: Evidence | null;
  stage: Stage;
  confidence: number;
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
}

// SSE events (GET /checks/{id}/events)
export interface ProgressEvent {
  done: number;
  total: number;
}

export interface BudgetEvent {
  courtlistener_remaining: number | null;
  degraded: boolean;
}

export interface CheckSummary {
  citations: number;
  verified: number;
  problems: number;
  warnings: number;
  unverifiable: number;
  not_checked: number;
  footnotes_checked: boolean;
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

// POST /v1/checks, non-streaming (DECISIONS D12, until SSE in M6). `citations` are exactly the
// objects the M6 `citation` events will carry and `summary` the `done` payload.
export interface CheckResponse {
  check_id: string;
  citation_count: number;
  citations: CitationResult[];
  summary: CheckSummary;
  budget_degraded: boolean;
}

// GET /health, GET /budget
export interface Health {
  status: "ok";
  version: string;
}

export interface Budget {
  courtlistener_remaining: number | null;
  degraded: boolean;
}
