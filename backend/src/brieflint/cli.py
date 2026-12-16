"""`brieflint check file.txt`: check the citations in a plain-text brief (SPEC §12 M1).

Paragraphs are separated by blank lines (ids p1, p2, ...). Prints a table and a summary line, or
with --json the SPEC §6 citation result objects plus the summary. Exit code: 0 = no problems,
1 = at least one problem, 2 = usage or input error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from pathlib import Path

from brieflint import __version__
from brieflint.cache import open_cache
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.evidence import strip_unverified
from brieflint.extract import paragraphs_from_text
from brieflint.models import CitationResult, Depth, Finding
from brieflint.nli import get_nli
from brieflint.pipeline import CheckRun, run_check
from brieflint.ratelimit import Budget, LimitConfig
from brieflint.verdict import summarize

PROPOSITIONS_UNAVAILABLE = (
    "Note: propositions weren't checked: this machine has neither the comparison model "
    "(uv sync --extra nli) nor an AI review key (GROQ_API_KEY), or privacy mode is on without "
    "the comparison model."
)

DISCLAIMER = (
    "Not legal advice. Brieflint is not a citator: it does not tell you whether a case is "
    "still good law."
)
_VERDICT_LABEL = {
    "problem": "PROBLEM",
    "warning": "warning",
    "verified": "verified",
    "unverifiable": "unverifiable",
    "not_checked": "not checked",
}
_ORDER = {"problem": 0, "warning": 1, "unverifiable": 2, "verified": 3, "not_checked": 4}


def load_env() -> None:
    from dotenv import load_dotenv

    here = Path(__file__).resolve()
    for env in (here.parents[3] / ".env", here.parents[2] / ".env", Path.cwd() / ".env"):
        load_dotenv(env, override=False)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="brieflint",
        description="Check legal citations in a brief. " + DISCLAIMER,
    )
    parser.add_argument("--version", action="version", version=f"brieflint {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser(
        "check",
        help="Check the citations in a plain-text file.",
        description="Exit code 0 = no problems, 1 = problems found, 2 = error.",
    )
    check.add_argument("path", type=Path)
    check.add_argument("--json", action="store_true", help="print result objects as JSON")
    check.add_argument("--depth", choices=["fast", "full"], default="full")
    check.add_argument("--privacy-mode", action="store_true")
    check.add_argument("--no-cache", action="store_true", help="don't read or write the cache")
    check.add_argument("--offline", action="store_true", help="don't contact CourtListener")
    return parser


def _reason(r: CitationResult) -> str:
    if r.verdict == "not_checked":
        return "Statutes, rules and secondary sources aren't checked."
    for status in ("fail", "unknown", "pass"):
        for f in r.findings:
            # A quote note that didn't change the verdict ("too short", unclear owner) isn't the
            # reason for it; quote unknowns are the reason only when the cite is unverifiable.
            if (
                status == "unknown"
                and f.check in ("quote", "proposition")
                and r.verdict not in ("unverifiable", "warning")
            ):
                continue
            if f.status == status:
                prefix = f"Refers to {r.resolves_to}. " if r.resolves_to else ""
                return prefix + f.summary
    return ""


DIFF_LEGEND = "Diff: [-words-] only in the brief, {+words+} only in the opinion."


def _mark(text: str, left: str, right: str) -> str:
    """Wrap the words, keep the spacing after them outside the marks."""
    core = text.rstrip()
    return f"{left}{core}{right}{text[len(core) :]}" if core else ""


def _diff_text(f: Finding) -> str:
    out = []
    for d in f.quote.diff if f.quote else []:
        if d.op == "equal":
            out.append(d.brief)
        elif d.op == "gap":
            out.append(" … ")
        elif d.op == "insert":
            out.append(_mark(d.opinion, "{+", "+}"))
        elif d.op == "delete":
            out.append(_mark(d.brief, "[-", "-]"))
        else:
            out.append(_mark(d.brief, "[-", "-]") + _mark(d.opinion, "{+", "+}"))
    return re.sub(r"\s+", " ", "".join(out)).strip()


def quote_details(r: CitationResult, indent: str = "      ") -> list[str]:
    """The C3 diff block printed under a cite whose quote failed or warned (M3 exit check)."""
    lines: list[str] = []
    for f in r.findings:
        if f.check != "quote" or f.status != "fail" or f.quote is None:
            continue
        lines.append(f'{indent}  Brief:   "{f.quote.brief_text}"')
        if f.quote.opinion_text:
            kind = f.quote.opinion_type
            label = "Opinion" if kind in ("", "lead", "combined", "unanimous") else kind.title()
            lines.append(f'{indent}  {label + ":":<9}"{f.quote.opinion_text}"')
        if any(d.op not in ("equal", "gap") for d in f.quote.diff):
            lines.append(f"{indent}  Changes: {_diff_text(f)}")
        if f.evidence and f.evidence.source_url:
            lines.append(f"{indent}  Link:    {f.evidence.source_url}")
    return lines


STAGE_LABEL = {
    "deterministic": "Exact text",
    "nli": "Automated comparison",
    "llm": "AI review",
}


def proposition_details(r: CitationResult, indent: str = "      ") -> list[str]:
    """The C4 block under a cite whose proposition check failed or warned (D25 item 6). Shows
    only verified opinion text."""
    lines: list[str] = []
    if r.verdict not in ("problem", "warning"):
        return lines
    for f in r.findings:
        p = f.proposition
        if f.check != "proposition" or p is None or not p.label or f.status == "pass":
            continue
        lines.append(f'{indent}  Claim:   "{p.claim}"')
        verified = f.evidence is not None and f.evidence.verified
        if verified and p.passage_text:
            lines.append(f'{indent}  Opinion: "{f.evidence.snippet}"')
        if p.key_terms:
            terms = ", ".join(f"{t.term} ({t.hits})" for t in p.key_terms)
            lines.append(f"{indent}  Searched the opinion for: {terms}")
        if p.rationale:
            lines.append(f"{indent}  Why:     {p.rationale}")
        lines.append(f"{indent}  Decided by: {STAGE_LABEL[f.stage]}")
        if f.evidence and f.evidence.source_url:
            lines.append(f"{indent}  Link:    {f.evidence.source_url}")
    return lines


def render_table(results: list[CitationResult]) -> str:
    rows = sorted(results, key=lambda r: (_ORDER[r.verdict], int(r.id[1:])))
    cite_w = min(34, max([len("Citation")] + [len(r.matched_text) for r in rows]))
    lines = [f"{'ID':<5} {'Para':<5} {'Citation':<{cite_w}} {'Kind':<8} {'Verdict':<13} Reason"]
    lines.append("-" * len(lines[0]))
    for r in rows:
        cite = r.matched_text if len(r.matched_text) <= cite_w else r.matched_text[: cite_w - 1]
        lines.append(
            f"{r.id:<5} {r.paragraph_id:<5} {cite:<{cite_w}} {r.kind:<8} "
            f"{_VERDICT_LABEL[r.verdict]:<13} {_reason(r)}"
        )
        lines.extend(f"      Note: {n}" for n in r.notes)
        lines.extend(quote_details(r))
        lines.extend(proposition_details(r))
    if any(quote_details(r) for r in rows):
        lines += ["", DIFF_LEGEND]
    return "\n".join(lines)


def summary_line(
    results: list[CitationResult], *, quotes_over_limit: int = 0, propositions_over_limit: int = 0
) -> str:
    s = summarize(
        results,
        quotes_over_limit=quotes_over_limit,
        propositions_over_limit=propositions_over_limit,
    )
    line = (
        f"{s.citations} citations · {s.verified} verified · {s.problems} problems · "
        f"{s.warnings} warnings · {s.unverifiable} unverifiable · {s.not_checked} not checked"
    )
    if s.quotes_over_limit:
        line += f" · {s.quotes_over_limit} quotes not checked (checking limit)"
    if s.propositions_over_limit:
        line += f" · {s.propositions_over_limit} propositions not checked (checking limit)"
    return line


async def _check(
    text: str, *, offline: bool, use_cache: bool, depth: Depth, privacy_mode: bool = False
) -> CheckRun:
    token = "" if offline else os.environ.get("COURTLISTENER_TOKEN", "").strip()
    cache = open_cache(enabled=use_cache)
    cl = None
    if token:
        base_url = os.environ.get("COURTLISTENER_BASE_URL", "").strip() or DEFAULT_BASE_URL
        cl = CourtListener(token, Budget(LimitConfig.from_env()), base_url=base_url)
    try:
        return await run_check(
            paragraphs_from_text(text),
            cl=cl,
            cache=cache,
            depth=depth,
            privacy_mode=privacy_mode,
            nli=get_nli() if depth == "full" else None,
        )
    finally:
        await cache.close()
        if cl is not None:
            print(cl.stats_line(), file=sys.stderr)
            await cl.aclose()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "check":
        return 2
    if hasattr(sys.stdout, "reconfigure") and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # pipes on Windows
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        text = args.path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"Can't read {args.path}: {exc}", file=sys.stderr)
        return 2
    load_env()
    run = asyncio.run(
        _check(
            text,
            offline=args.offline,
            use_cache=not args.no_cache,
            depth=args.depth,
            privacy_mode=args.privacy_mode,
        )
    )
    results = run.results
    strip_unverified(results)
    if run.propositions_unavailable:
        print(PROPOSITIONS_UNAVAILABLE, file=sys.stderr)
    if args.json:
        payload = {
            "citations": [r.model_dump() for r in results],
            "summary": summarize(
                results,
                quotes_over_limit=run.quotes_over_limit,
                propositions_over_limit=run.propositions_over_limit,
            ).model_dump(),
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(render_table(results))
        print()
        print(
            summary_line(
                results,
                quotes_over_limit=run.quotes_over_limit,
                propositions_over_limit=run.propositions_over_limit,
            )
        )
        if run.budget_degraded:
            print("Checking limit reached for some citations. Try again later.")
        print(DISCLAIMER)
    return 1 if any(r.verdict == "problem" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
