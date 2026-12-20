"""Build the M5 results tables from eval/reports/ (SPEC §9, DECISIONS D29-D32).

Never invents numbers: every cell comes from the committed held-out records in eval/reports/ or
from eval/paper_baselines.json (the paper's published numbers, with table and page). It reads no
cache, calls no network and loads no model, so CI can run it.

    uv run --project backend python eval/report.py           # write tables + README block
    uv run --project backend python eval/report.py --check   # exit 1 if they would change
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m5_common as m5

RECORDS = m5.REPORTS / "m5_heldout_records.jsonl"
PRIVACY = m5.REPORTS / "m5_heldout_privacy.json"
RUN_SUMMARY = m5.REPORTS / "m5_heldout_run.json"
PREFETCH = m5.REPORTS / "m5_prefetch.json"
BASELINES = m5.ROOT / "eval" / "paper_baselines.json"
REVIEW = m5.REPORTS / "m5_review.json"  # D33 review of clean-cite problems (no text)
OUT = m5.REPORTS / "m5_results.md"
README = m5.ROOT / "README.md"
START, END = "<!-- m5-results:start -->", "<!-- m5-results:end -->"
NAMES = {
    "non_existent_citation": "Non-existent citation",
    "case_name_mismatch": "Case name mismatch",
    "misquote": "Verbatim misquote",
    "content_misrepresentation": "Content misrepresentation",
    "wrong_pincite": "Incorrect pincite",
}
CHECK_NAMES = {
    "existence": "C1 existence",
    "metadata": "C2 metadata",
    "quote": "C3 quote",
    "proposition": "C4 proposition",
    "pinpoint": "C5 pinpoint (not built)",
}
ORDER = (
    "non_existent_citation",
    "case_name_mismatch",
    "misquote",
    "content_misrepresentation",
    "wrong_pincite",
)


def pct(k: int, n: int) -> str:
    if n == 0:
        return "–"
    ci = m5.wilson(k, n)
    assert ci is not None
    return f"{100 * k / n:.1f}% ({100 * ci[0]:.1f}–{100 * ci[1]:.1f})"


def frac(k: int, n: int) -> str:
    return f"{k}/{n}"


def load_rows() -> list[dict]:
    if not RECORDS.exists():
        return []
    lines = RECORDS.read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines if x.strip()]


def case_records(rows: list[dict]) -> list[dict]:
    return [r for row in rows for r in row["records"] if r["kind"] not in ("statute", "other")]


def units(rows: list[dict], verdict_of: dict | None = None) -> dict[str, list[dict]]:
    """Labelled citation instances per category: one per (row, cite), from every extracted
    occurrence (caught if any occurrence is flagged and checked), plus labelled cites eyecite
    didn't extract. verdict_of maps (line, id) -> (verdict, outcomes) for an ablation level."""
    out: dict[str, list[dict]] = {c: [] for c in m5.CATEGORIES}
    for row in rows:
        groups: dict[tuple[str, str], list[dict]] = {}
        for r in row["records"]:
            for cat in m5.categories_of(r):
                groups.setdefault((cat, m5.core(r["cite"])), []).append(r)
        for (cat, cite), recs in sorted(groups.items()):
            vs = []
            for r in recs:
                v, outs = verdict_of[(row["line"], r["id"])] if verdict_of else (r["verdict"], None)
                vs.append((r, v, outs))
            chk = [(r, v, o) for r, v, o in vs if m5.is_checked(r, v, o)]
            caught = any(v in m5.FLAG for _, v, _ in chk)
            first = recs[0]
            out[cat].append(
                {
                    "line": row["line"],
                    "cite": cite,
                    "checked": bool(chk),
                    "caught": caught,
                    "reason": "" if chk else m5.unchecked_reason(first, vs[0][2]),
                    "intended_flagged": any(m5.intended_flagged(r, cat) for r in recs),
                    "intended_ran": any(m5.intended_ran(r, cat) for r in recs),
                }
            )
        for miss in row.get("not_extracted", []):
            for cat in (x for x in miss["labels"] if x in m5.CATEGORIES):
                if m5.OPTIONAL in miss["labels"]:
                    continue
                out[cat].append(
                    {
                        "line": row["line"],
                        "cite": miss["cite"],
                        "checked": False,
                        "caught": False,
                        "reason": "not extracted",
                        "intended_flagged": False,
                        "intended_ran": False,
                    }
                )
    return out


def recall_table(u: dict[str, list[dict]]) -> list[str]:
    lines = [
        "| Category | Meant to be caught by | Labelled cites | Checked (coverage) | "
        "Recall on checked cites (95% CI) | Caught by intended check | Caught by another "
        "check | Missed, intended check ran | Missed, intended check didn't run | "
        "End-to-end recall, per citation (95% CI) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for cat in ORDER:
        xs = u[cat]
        n, chk = len(xs), [x for x in xs if x["checked"]]
        caught = [x for x in chk if x["caught"]]
        by_int = sum(1 for x in caught if x["intended_flagged"])
        missed = [x for x in chk if not x["caught"]]
        scope = "" if m5.IN_SCOPE[cat] else " (out of scope)"
        lines.append(
            f"| {NAMES[cat]}{scope} | {CHECK_NAMES[m5.INTENDED[cat]]} | {n} | "
            f"{frac(len(chk), n)} | {pct(len(caught), len(chk))} | {by_int} | "
            f"{len(caught) - by_int} | {sum(1 for x in missed if x['intended_ran'])} | "
            f"{sum(1 for x in missed if not x['intended_ran'])} | {pct(len(caught), n)} |"
        )
    return lines


def coverage_table(u: dict[str, list[dict]]) -> list[str]:
    reasons = sorted({x["reason"] for xs in u.values() for x in xs if not x["checked"]})
    if not reasons:
        return ["Every labelled cite was checked."]
    lines = [
        "| Not checked because | " + " | ".join(NAMES[c] for c in ORDER) + " |",
        "|---|" + "---|" * len(ORDER),
    ]
    for reason in reasons:
        cells = [
            str(sum(1 for x in u[c] if not x["checked"] and x["reason"] == reason)) for c in ORDER
        ]
        lines.append(f"| {reason} | " + " | ".join(cells) + " |")
    return lines


def clean_stats(recs: list[dict], excluded: set[tuple[int, str]]) -> dict:
    clean = [r for r in recs if m5.label_of(r) == "clean" and (r["line"], r["id"]) not in excluded]
    chk = [r for r in clean if m5.is_checked(r)]
    return {
        "clean": len(clean),
        "checked": len(chk),
        "problem": sum(1 for r in chk if r["verdict"] == "problem"),
        "warning": sum(1 for r in chk if r["verdict"] == "warning"),
        "ambiguous_warnings": sum(
            1 for r in clean if r["verdict"] == "warning" and not m5.is_checked(r)
        ),
        "unchecked": dict(
            sorted(Counter(m5.unchecked_reason(r) for r in clean if not m5.is_checked(r)).items())
        ),
    }


# Plain names for the reasons behind a warning (D32 item 3 breakdown, report only).
WARNING_CAUSES = {
    "ambiguous": "C1: several cases at this cite (cite not checked, outside the rate)",
    "not_found_uncovered": "C1: not found, in a reporter CourtListener covers poorly",
    "name_partial": "C2: case name only partly matches",
    "name_unknown": "C2: case name couldn't be compared",
    "year_mismatch": "C2: year differs",
    "quote_near_miss": "C3: quote close but not exact",
    "quote_not_found_weak": "C3: quote not found (weak)",
    "quote_owner_ambiguous": "C3: quote's owner unclear",
    "prop_not_addressed": "C4: the opinion doesn't address the statement",
    "prop_contradicted_weak": "C4: weak contradiction",
}


def warning_breakdown(recs: list[dict]) -> list[str]:
    """Clean-cite warnings grouped by what raised them, with two (row, cite) examples each."""
    groups: dict[str, list[dict]] = {}
    for r in recs:
        if m5.label_of(r) != "clean" or r["verdict"] != "warning":
            continue
        fails = {o["signal"] for o in r["outcomes"] if o["status"] == "fail"}
        sigs = fails or {o["signal"] for o in r["outcomes"] if o["status"] == "unknown"}
        named = sorted(WARNING_CAUSES.get(x, x) for x in sigs if x in WARNING_CAUSES) or ["other"]
        groups.setdefault(" + ".join(named), []).append(r)
    checked = sum(1 for g in groups.values() for r in g if m5.is_checked(r))
    lines = [
        f"{sum(map(len, groups.values()))} warnings on clean cites, {checked} of them on checked "
        "cites (the warning rate's numerator).",
        "",
        "| Cause (check: reason) | Count | Examples (row, cite) |",
        "|---|---|---|",
    ]
    for name, g in sorted(groups.items(), key=lambda x: (-len(x[1]), x[0])):
        ex = "; ".join(f"{r['line']} `{r['cite']}`" for r in g[:2])
        lines.append(f"| {name} | {len(g)} | {ex} |")
    return lines


def review_section(frozen: dict, review: dict) -> list[str]:
    """D33 review of clean-cite problems: classes, label errors by tag, known bugs, limits."""
    out = []
    if review:
        cls = Counter(i["cls"] for i in review["items"])
        out += [
            "#### Review of clean-cite problems (D33)",
            "",
            f"{len(review['items'])} clean-cite problems reviewed ({review['skipped']}): "
            + ", ".join(f"{cls[k]} {k}" for k in review["classes"])
            + f". {review['live_requests']} CourtListener request was used for the review.",
            "",
            *[f"- **{k}**: {v}." for k, v in review["classes"].items()],
            "",
        ]
    errs = frozen.get("suspected_label_errors", [])
    if errs:
        tags = Counter(e.get("tag", "") for e in errs)
        out += [
            "Suspected label errors, excluded from the secondary rate only (rule frozen in D33): "
            + ", ".join(f"{n} {t}" for t, n in tags.items())
            + ".",
            "",
        ]
        for tag in tags:
            out += [f"*{tag}*", ""]
            out += [
                f"- row {e['line']}, `{e['cite']}`: {e['finding']} ({e['evidence']})"
                for e in errs
                if e.get("tag", "") == tag
            ]
            out.append("")
    if review:
        others = [i for i in review["items"] if i["cls"] != "LABEL_ERROR"]
        out += ["Other reviewed problems (they stay false alarms in both rates):", ""]
        out += [
            f"- row {i['line']}, `{i['cite']}`: {i['cls']}"
            + (f" ({i['bug']})" if i.get("bug") else "")
            + f": {i['note']}"
            for i in others
        ]
        out += ["", "#### Known post-freeze bugs (not fixed in this run)", ""]
        out += [f"- {k}: {v}" for k, v in review["known_bugs"].items()]
        out += ["", "#### Known limitations", ""]
        out += [f"- {x}" for x in review["known_limitations"]]
        out.append("")
    return out


def excerpt_accuracy(rows: list[dict], plan: dict) -> tuple[str, str, int]:
    stratum_of = {i: s for s, ids in plan["rows_by_stratum"].items() for i in ids}
    sizes = plan["stratum_sizes"]
    per: dict[str, list[bool]] = {}
    for row in rows:
        labelled = any(m5.categories_of(r) for r in row["records"]) or any(
            m5.OPTIONAL not in m["labels"] and any(x in m5.CATEGORIES for x in m["labels"])
            for m in row.get("not_extracted", [])
        )
        flagged = any(r["verdict"] in m5.FLAG for r in row["records"])
        per.setdefault(stratum_of[row["line"]], []).append(labelled == flagged)
    n = sum(len(v) for v in per.values())
    k = sum(sum(v) for v in per.values())
    total = sum(sizes[s] for s in per)
    weighted = sum(sizes[s] / total * (sum(v) / len(v)) for s, v in per.items())
    return pct(k, n), f"{100 * weighted:.1f}%", n


def quantile(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    if len(xs) == 1:
        return xs[0]
    return statistics.quantiles(xs, n=100, method="inclusive")[int(q * 100) - 1]


def ablations(rows: list[dict], privacy: dict) -> list[str]:
    levels: list[tuple[str, dict]] = []
    recs = {(row["line"], r["id"]): r for row in rows for r in row["records"]}

    def level(fn: object) -> dict:
        return {
            k: (m5.redecide(r, fn(r)), fn(r))  # type: ignore[operator]
            for k, r in recs.items()
        }

    levels.append(("1. Existence (≈ CourtListener alone)", level(m5.level1_outcomes)))
    levels.append(
        ("2. + metadata", level(lambda r: m5.outcomes_upto(r, {"existence", "metadata"})))
    )
    levels.append(
        (
            "3. + quote fidelity",
            level(lambda r: m5.outcomes_upto(r, {"existence", "metadata", "quote"})),
        )
    )
    if privacy:
        lv4 = {}
        for k, r in recs.items():
            outs = privacy.get(f"{k[0]}:{k[1]}")
            lv4[k] = (m5.redecide(r, outs), outs) if outs is not None else ("unverifiable", [])
        levels.append(("4. + NLI (privacy mode)", lv4))
    levels.append(
        ("5. + LLM judge (full)", {k: (r["verdict"], r["outcomes"]) for k, r in recs.items()})
    )
    head = (
        "| Level | "
        + " | ".join(NAMES[c] for c in ORDER)
        + " | Clean cites: problem | Clean cites: warning |"
    )
    lines = [head, "|---|" + "---|" * (len(ORDER) + 2)]
    for name, vmap in levels:
        u = units(rows, vmap)
        cells = []
        for cat in ORDER:
            xs = u[cat]
            cells.append(frac(sum(1 for x in xs if x["caught"]), len(xs)))
        clean = [
            (r, *vmap[k])
            for k, r in recs.items()
            if m5.label_of(r) == "clean" and r["kind"] not in ("statute", "other")
        ]
        chk = [(r, v) for r, v, o in clean if m5.is_checked(r, v, o)]
        p = sum(1 for _, v in chk if v == "problem")
        w = sum(1 for _, v in chk if v == "warning")
        lines.append(
            f"| {name} | " + " | ".join(cells) + f" | {pct(p, len(chk))} | {pct(w, len(chk))} |"
        )
    return lines


def baselines_table(u: dict[str, list[dict]], base: dict) -> list[str]:
    cols = base["recall_by_type"]["columns"]
    lines = [
        "| Category | **Brieflint, per citation**, end-to-end | "
        + " | ".join(f"{c}, **per segment**" for c in cols)
        + " |",
        "|---|---|" + "---|" * len(cols),
    ]
    for cat in ORDER:
        xs = u[cat]
        ours = pct(sum(1 for x in xs if x["caught"]), len(xs))
        theirs = base["recall_by_type"]["rows"].get(cat, [""] * len(cols))
        lines.append(f"| {NAMES[cat]} | {ours} | " + " | ".join(theirs) + " |")
    return lines


def render() -> str:
    base = json.loads(BASELINES.read_text(encoding="utf-8"))
    rows = load_rows()
    out = ["## Benchmark results (LePhantomCite, held-out `eval` split)", ""]
    if not rows:
        out += [
            "The held-out run hasn't happened yet (DECISIONS D29–D30). This section is",
            "generated by `eval/report.py` from `eval/reports/`; it fills in after the run.",
            "",
        ]
        return "\n".join(out) + "\n"
    plan = json.loads(m5.HELDOUT_ROWS.read_text(encoding="utf-8"))
    run = json.loads(RUN_SUMMARY.read_text(encoding="utf-8")) if RUN_SUMMARY.exists() else {}
    privacy = json.loads(PRIVACY.read_text(encoding="utf-8")) if PRIVACY.exists() else {}
    frozen = json.loads(m5.FROZEN.read_text(encoding="utf-8")) if m5.FROZEN.exists() else {}
    prefetch = json.loads(PREFETCH.read_text(encoding="utf-8")) if PREFETCH.exists() else []
    recs = case_records(rows)
    u = units(rows)
    n_rows, n_plan = len(rows), len(plan["order"])
    out += [
        f"Stratified subset of the paper's test split: {n_rows} of {n_plan} planned excerpts "
        f"(seed {plan['seed']}, DECISIONS D30), {len(recs)} case citations. Rules frozen at "
        f"`{frozen.get('rules_tree', '?')[:12]}` (D33); judge `{frozen.get('groq_model', '?')}`, "
        f"temperature {frozen.get('temperature', '?')}, prompt `{frozen.get('prompt_hash', '?')}`. "
        "A cite counts as caught when its verdict is `problem` or `warning`. Rates show a Wilson "
        "95% interval.",
        "",
        "### Recall by hallucination category",
        "",
        *recall_table(u),
        "",
        "Unit: the citation. The paper's unit is the hallucinated segment (paper p. 8), so its "
        "numbers are not the same measurement.",
        "",
        "#### Labelled cites that couldn't be checked (not counted as misses or passes)",
        "",
        *coverage_table(u),
        "",
    ]
    excluded = {(e["line"], e["id"]) for e in frozen.get("suspected_label_errors", [])}
    review = json.loads(REVIEW.read_text(encoding="utf-8")) if REVIEW.exists() else {}
    head = clean_stats(recs, set())
    sec = clean_stats(recs, excluded)
    out += [
        "### False alarms on clean citations",
        "",
        "| | Clean cites | Checked | Problem rate (95% CI) | Warning rate (95% CI) |",
        "|---|---|---|---|---|",
        f"| **Headline** (only `optional` spans excluded) | {head['clean']} | {head['checked']} | "
        f"{pct(head['problem'], head['checked'])} | {pct(head['warning'], head['checked'])} |",
        f"| Secondary: excluding suspected label errors | {sec['clean']} | {sec['checked']} | "
        f"{pct(sec['problem'], sec['checked'])} | {pct(sec['warning'], sec['checked'])} |",
        "",
        f"Clean cites not checked: {head['unchecked'] or 'none'}. Of those, "
        f'{head["ambiguous_warnings"]} show an "ambiguous citation" warning in the product.',
        "",
    ]
    out += review_section(frozen, review)
    out += ["#### Warnings on clean cites, by cause", "", *warning_breakdown(recs), ""]
    acc, weighted, n_ex = excerpt_accuracy(rows, plan)
    stages: Counter = Counter()
    downgrades: Counter = Counter()
    calls = tin = tout = requests = 0
    for row in rows:
        stages.update(row["stages"])
        downgrades.update(row["llm_downgrades"])
        calls += sum(row["llm_calls"].values())
        tin += row["tokens_in"]
        tout += row["tokens_out"]
        requests += row["requests"]
    requests += sum(p["requests"] for p in prefetch)
    decided = Counter(m5.deciding_stage(r) for r in recs if r["verdict"] in (*m5.FLAG, "verified"))
    secs = [row["seconds"] for row in rows]
    per_cite = [
        row["seconds"] / max(1, len(row["records"])) for row in rows for _ in row["records"]
    ]
    n_c4 = sum(stages.values())
    n_dec = sum(decided.values())
    out += [
        "### Excerpts, cascade and cost",
        "",
        "| Metric | Value |",
        "|---|---|",
        "| Excerpt-level accuracy (any hallucination flagged / none), subset | "
        f"{acc} (n = {n_ex}) |",
        f"| Excerpt-level accuracy, re-weighted to the split's group sizes | {weighted} |",
        "| C4 decided by: deterministic / NLI / LLM | "
        + " / ".join(
            f"{100 * stages[s] / max(1, n_c4):.0f}%" for s in ("deterministic", "nli", "llm")
        )
        + f" (n = {n_c4}) |",
        "| Verdict set by a finding from: deterministic / NLI / LLM | "
        + " / ".join(
            f"{100 * decided[s] / max(1, n_dec):.0f}%" for s in ("deterministic", "nli", "llm")
        )
        + f" (n = {n_dec}) |",
        f"| Judge answers downgraded by evidence checks | "
        f"{sum(downgrades.values())} of {calls} calls {dict(sorted(downgrades.items())) or ''} |",
        f"| Latency per excerpt, p50 / p95 | {quantile(secs, 0.5):.1f} s / "
        f"{quantile(secs, 0.95):.1f} s |",
        f"| Latency per citation, p50 / p95 | {quantile(per_cite, 0.5):.2f} s / "
        f"{quantile(per_cite, 0.95):.2f} s |",
        f"| CourtListener requests per 100 citations | {100 * requests / max(1, len(recs)):.1f} |",
        f"| LLM tokens per 100 citations (in / out) | {100 * tin / max(1, len(recs)):.0f} / "
        f"{100 * tout / max(1, len(recs)):.0f} |",
        f"| Rows discarded and retried (budget or provider limits) | "
        f"{run.get('discards', 0)} discards over {run.get('rows_retried', 0)} rows |",
        "",
        "Latency leaves out waiting on the CourtListener limiter and the spacing between judge "
        "calls, and was measured on a laptop (D32 item 8). The run sent lookups row by row "
        "(D36), so rows with uncached cites include their lookup request.",
        "",
        "### Ablations (labelled cites caught, end to end; clean-cite rates on checked cites)",
        "",
        *ablations(rows, privacy),
        "",
        "### Paper baselines (recall by type)",
        "",
        f"From {base['source']}, {base['recall_by_type']['table']}, agentic setting. Their unit "
        "is the hallucinated segment and their run covers the full 390-excerpt test split; ours "
        "is the citation on the stratified subset. The paper doesn't say what its ± values are. "
        "It reports no false-positive rate on clean citations in general, so that cell is blank.",
        "",
        *baselines_table(u, base),
        "",
    ]
    return "\n".join(out) + "\n"


def splice(readme: str, block: str) -> str:
    if START not in readme or END not in readme:
        raise SystemExit(f"README.md needs the markers {START} and {END}.")
    a, rest = readme.split(START, 1)
    _, b = rest.split(END, 1)
    return f"{a}{START}\n{block}{END}{b}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="exit 1 if the outputs would change")
    args = ap.parse_args()
    block = render()
    readme = README.read_text(encoding="utf-8")
    new_readme = splice(readme, block)
    if args.check:
        stale = [
            p.name
            for p, t in ((OUT, block), (README, new_readme))
            if not p.exists() or p.read_text(encoding="utf-8") != t
        ]
        if stale:
            print(f"Out of date: {', '.join(stale)}. Run: python eval/report.py", file=sys.stderr)
            return 1
        print("Results tables are up to date.")
        return 0
    OUT.write_text(block, encoding="utf-8", newline="\n")
    README.write_text(new_readme, encoding="utf-8", newline="\n")
    print(f"-> {OUT}\n-> {README}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
