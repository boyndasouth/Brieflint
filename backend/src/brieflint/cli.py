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
import sys
from pathlib import Path

from brieflint import __version__
from brieflint.cache import open_cache
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.extract import paragraphs_from_text
from brieflint.models import CitationResult
from brieflint.pipeline import CheckRun, run_check
from brieflint.ratelimit import Budget, LimitConfig
from brieflint.verdict import summarize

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
            if f.status == status:
                prefix = f"Refers to {r.resolves_to}. " if r.resolves_to else ""
                return prefix + f.summary
    return ""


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
    return "\n".join(lines)


def summary_line(results: list[CitationResult]) -> str:
    s = summarize(results)
    return (
        f"{s.citations} citations · {s.verified} verified · {s.problems} problems · "
        f"{s.warnings} warnings · {s.unverifiable} unverifiable · {s.not_checked} not checked"
    )


async def _check(text: str, *, offline: bool, use_cache: bool) -> CheckRun:
    token = "" if offline else os.environ.get("COURTLISTENER_TOKEN", "").strip()
    cache = open_cache(enabled=use_cache)
    cl = None
    if token:
        base_url = os.environ.get("COURTLISTENER_BASE_URL", "").strip() or DEFAULT_BASE_URL
        cl = CourtListener(token, Budget(LimitConfig.from_env()), base_url=base_url)
    try:
        return await run_check(paragraphs_from_text(text), cl=cl, cache=cache)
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
    if args.depth == "full":
        print("Note: quote and proposition checks arrive in later versions.", file=sys.stderr)
    run = asyncio.run(_check(text, offline=args.offline, use_cache=not args.no_cache))
    results = run.results
    if args.json:
        payload = {
            "citations": [r.model_dump() for r in results],
            "summary": summarize(results).model_dump(),
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(render_table(results))
        print()
        print(summary_line(results))
        if run.budget_degraded:
            print("Checking limit reached for some citations. Try again later.")
        print(DISCLAIMER)
    return 1 if any(r.verdict == "problem" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
