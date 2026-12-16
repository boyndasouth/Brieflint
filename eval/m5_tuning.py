"""M5 threshold calls on the tuning split (aux_train, DECISIONS D29). Offline, 0 requests.

Reads eval/data/m5/tune_records.jsonl (from `run_benchmark.py tune`) and works out, for each
candidate rule, what changes against the current rules, using verdict.decide on the recorded
outcomes (the only verdict code):
  (a) a strong-ownership quote near-miss becomes a problem. Variants: exactly one word
      swapped (a1); only swapped words, any number (a2); any word change (a3).
  (b) D22 "not addressed" becomes a problem with 1 key term (0 hits, absence verified), not 2.
  (c) wider D27 lists: claims gained per variant, by label. Catches and false alarms for (c)
      need the judge on the new claims (live Groq, asked for separately).
The D29 decision rule is applied and printed with the clean-cite denominators.
Writes eval/reports/m5_tuning.json (counts, row numbers and cites only; no text).

    uv run --project backend python eval/m5_tuning.py
"""

from __future__ import annotations

import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from brieflint import claims as claims_mod
from brieflint.claims import extract_claims
from brieflint.extract import extract_document

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m5_common as m5

RECORDS = m5.WORK / "tune_records.jsonl"
REPORT = m5.REPORTS / "m5_tuning.json"
FLAG = m5.FLAG
MISQUOTE, MISATTR = "misquote", "content_misrepresentation"


label_of = m5.label_of


def checked(rec: dict, verdict: str) -> bool:
    return m5.is_checked(rec, verdict)


def apply(recs: list[dict], change: Any) -> list[tuple[dict, str, str]]:
    """(record, verdict before, verdict after) for every record `change` touches."""
    out = []
    for r in recs:
        new = change(r)
        if new is None:
            continue
        before, after = r["verdict"], m5.redecide(r, new)
        if before != after:
            out.append((r, before, after))
    return out


def quote_change(pred: Any) -> Any:
    def change(r: dict) -> list[dict] | None:
        qs = iter(r["quotes"])
        new, hit = [], False
        for o in r["outcomes"]:
            if o["signal"].startswith("quote_"):
                q = next(qs)
                if q["signal"] == "quote_near_miss" and q["strong"] and pred(q):
                    o = {**o, "signal": "quote_not_found"}
                    hit = True
            new.append(o)
        return new if hit else None

    return change


A_VARIANTS = {
    "a1_one_word_swapped": lambda q: (
        q["subst_ops"] == 1 and q["subst_1to1"] == 1 and q["ins"] == 0 and q["dele"] == 0
    ),
    "a2_only_swaps": lambda q: q["subst_ops"] >= 1 and q["ins"] == 0 and q["dele"] == 0,
    "a3_any_word_change": lambda q: True,
}


def b_change(r: dict) -> list[dict] | None:
    c4, k = r["c4"], r["claim"]
    if not c4 or not k or c4["signal"] != "prop_not_addressed" or c4["stage"] != "llm":
        return None
    if not (k["strong"] and k["signal"] == "plain"):
        return None
    terms = c4["terms"]
    if len(terms) != 1 or terms[0]["hits"] != 0 or not c4["absent_verified"]:
        return None
    return [
        {**o, "signal": "prop_not_addressed_confirmed", "status": "fail", "ev": True}
        if o["signal"] == "prop_not_addressed"
        else o
        for o in r["outcomes"]
    ]


def summarize(name: str, recs: list[dict], changes: list[tuple[dict, str, str]]) -> dict:
    clean = [r for r in recs if label_of(r) == "clean"]
    clean_checked = [r for r in clean if checked(r, r["verdict"])]
    added: Counter = Counter()
    rows: list[dict] = []
    for r, b, a in changes:
        lab = label_of(r)
        if lab in m5.CATEGORIES:
            if a == "problem" and b != "problem":
                added[f"problem_catch:{lab}"] += 1
            if a in FLAG and b not in FLAG:
                added[f"catch:{lab}"] += 1
        elif lab == "clean":
            if a == "problem" and b != "problem":
                added["clean_problem"] += 1
            if a == "warning" and b != "warning":
                added["clean_warning"] += 1
        rows.append({"line": r["line"], "cite": r["cite"], "label": lab, "before": b, "after": a})
    problem_catches = sum(v for k, v in added.items() if k.startswith("problem_catch:"))
    passes = problem_catches >= 2 and added["clean_problem"] == 0 and added["clean_warning"] <= 1
    return {
        "variant": name,
        "added_problem_catches": problem_catches,
        "added_clean_problems": added["clean_problem"],
        "added_clean_warnings": added["clean_warning"],
        "by_label": dict(sorted(added.items())),
        "clean_cites": len(clean),
        "clean_cites_checked": len(clean_checked),
        "clean_problems_now": sum(1 for r in clean if r["verdict"] == "problem"),
        "clean_warnings_now": sum(1 for r in clean_checked if r["verdict"] == "warning"),
        "passes_D29_rule": passes,
        "changes": rows,
    }


def context(recs: list[dict]) -> dict:
    def cat(lab: str) -> dict:
        rs = [r for r in recs if label_of(r) == lab]
        return {
            "cites": len(rs),
            "checked": sum(1 for r in rs if checked(r, r["verdict"])),
            "verdicts": dict(Counter(r["verdict"] for r in rs).most_common()),
        }

    quotes = [(label_of(r), q) for r in recs for q in r["quotes"]]
    c3 = Counter((lab if lab in (MISQUOTE, "clean") else "other", q["signal"]) for lab, q in quotes)
    near = [
        {
            "label": lab,
            "strong": q["strong"],
            "subst_ops": q["subst_ops"],
            "subst_1to1": q["subst_1to1"],
            "ins": q["ins"],
            "dele": q["dele"],
            "words": q["words"],
            "score": q["score"],
        }
        for lab, q in quotes
        if q["signal"] == "quote_near_miss" and lab in (MISQUOTE, "clean")
    ]
    c4 = Counter(
        (label_of(r) if label_of(r) in (MISATTR, "clean") else "other", r["c4"]["signal"])
        for r in recs
        if r["c4"]
    )
    one_term = [
        {
            "line": r["line"],
            "cite": r["cite"],
            "label": label_of(r),
            "strong_plain": bool(r["claim"]["strong"] and r["claim"]["signal"] == "plain"),
            "terms": r["c4"]["terms"],
            "absent_verified": r["c4"]["absent_verified"],
        }
        for r in recs
        if r["c4"] and r["c4"]["signal"] == "prop_not_addressed" and r["claim"]
    ]
    return {
        "by_label": {lab: cat(lab) for lab in (*m5.CATEGORIES, "clean", "optional")},
        "c3_signals": {f"{a}|{b}": n for (a, b), n in sorted(c3.items())},
        "near_misses": near,
        "c4_signals": {f"{a}|{b}": n for (a, b), n in sorted(c4.items())},
        "not_addressed_warnings": one_term,
    }


# --- (c): claims gained by wider D27 lists ---------------------------------------------------

C_VARIANTS: dict[str, dict[str, Any]] = {
    "c1_more_connectors": {
        "connectors": ("absent", "as", "even though", "notwithstanding", "based on", "in light of")
    },
    "c2_more_disposition_verbs": {
        "verbs": ("permitting", "allowing", "distinguishing", "construing")
    },
    "c3_rule_verbs": {"proposition_verbs": ("requiring", "rejecting")},
}


def _patched(variant: dict[str, Any]) -> dict[str, Any]:
    saved = {
        k: getattr(claims_mod, k)
        for k in ("REASON_CONNECTORS", "_REASON", "DISPOSITION_VERBS", "PROPOSITION_VERBS")
    }
    conns = saved["REASON_CONNECTORS"] + tuple(variant.get("connectors", ()))
    claims_mod.REASON_CONNECTORS = conns
    claims_mod._REASON = re.compile(
        r"\b(?:" + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in conns) + r")\b"
    )
    claims_mod.DISPOSITION_VERBS = saved["DISPOSITION_VERBS"] | set(variant.get("verbs", ()))
    claims_mod.PROPOSITION_VERBS = saved["PROPOSITION_VERBS"] | set(
        variant.get("proposition_verbs", ())
    )
    return saved


def claims_gained(rows: list[dict], ids: list[int]) -> dict:
    docs = [extract_document(d) for d in m5.documents(rows)]
    base = [extract_claims(d.text, d.citations) for d in docs]
    out = {}
    for name, variant in C_VARIANTS.items():
        saved = _patched(variant)
        try:
            gained: Counter = Counter()
            where: list[dict] = []
            for line, row, d, b in zip(ids, rows, docs, base, strict=True):
                types = m5.row_types(row)
                new = extract_claims(d.text, d.citations)
                for c in d.citations:
                    old_k, new_k = b.get(c.id), new.get(c.id)
                    if not old_k or not new_k:
                        continue
                    if old_k.skip == "no_claim" and not new_k.skip and new_k.text:
                        labs = types.get(m5.core(c.matched_text), [])
                        lab = next((x for x in labs if x in m5.CATEGORIES), "")
                        lab = lab or ("other_label" if labs else "clean")
                        gained[lab] += 1
                        where.append({"line": line, "cite": c.matched_text, "label": lab})
                    elif old_k.text != new_k.text and not old_k.skip:
                        gained["changed_existing"] += 1
        finally:
            for k, v in saved.items():
                setattr(claims_mod, k, v)
        out[name] = {"claims_gained": dict(gained), "new_claims": where}
    return out


async def b_candidates(rows: list[dict], ids: list[int], recs: list[dict]) -> dict:
    """(b) without the judge: claims that COULD flip to problem under 1 key term. A flip also
    needs the judge to say "not addressed", so this is an upper bound on what (b) can change."""
    from brieflint.cache import open_cache
    from brieflint.proposition import key_term_hits, key_terms

    by_key = {(r["line"], r["id"]): r for r in recs}
    out: Counter = Counter()
    cites: list[dict] = []
    cache = open_cache()
    memo: dict[int, str] = {}
    try:
        for line, row in zip(ids, rows, strict=True):
            doc = extract_document(m5.documents([row])[0])
            ks = extract_claims(doc.text, doc.citations)
            for c in doc.citations:
                k, r = ks.get(c.id), by_key.get((line, c.id))
                if k is None or r is None or k.skip or not k.text or not r["c4"]:
                    continue
                if not (k.strong and k.signal == "plain"):
                    continue
                lab = label_of(r)
                terms = key_terms(k.text)
                out[f"{lab}|terms={min(len(terms), 2)}"] += 1
                if len(terms) != 1:
                    continue
                cid = next((o for o in [r.get("cluster_id")] if o), None)
                if cid is None:
                    continue
                text = await m5._opinion_text(cache, cid, memo)
                hits = key_term_hits(terms, text)
                if hits[0].hits == 0:
                    cites.append(
                        {
                            "line": line,
                            "cite": c.matched_text,
                            "label": lab,
                            "judge_now": r["c4"]["label"] or r["c4"]["signal"],
                        }
                    )
    finally:
        await cache.close()
    flips = Counter(x["label"] for x in cites)
    return {
        "strong_plain_claims_by_terms": dict(sorted(out.items())),
        "could_flip": dict(flips),
        "cites": cites,
    }


def main() -> int:
    logging.getLogger("eyecite.helpers").setLevel(logging.ERROR)
    lines = RECORDS.read_text(encoding="utf-8").splitlines()
    head = json.loads(lines[0])
    recs = [json.loads(x) for x in lines[1:] if x.strip()]
    recs = [r for r in recs if r["kind"] not in ("statute", "other")]
    a = [summarize(n, recs, apply(recs, quote_change(p))) for n, p in A_VARIANTS.items()]
    b = summarize("b1_one_key_term", recs, apply(recs, b_change))
    ids = json.loads(m5.TUNING_ROWS.read_text(encoding="utf-8"))["rows"]
    aux = m5.load_rows("aux_train")
    c = claims_gained([aux[i] for i in ids], ids)
    import asyncio

    from dotenv import load_dotenv

    load_dotenv(m5.ROOT / ".env", override=False)
    b["candidates_without_judge"] = asyncio.run(b_candidates([aux[i] for i in ids], ids, recs))
    report = {
        "split": "aux_train (tuning, D29)",
        "rows": len(ids),
        "meta": head["meta"],
        "not_extracted": Counter(
            x for m in head["not_extracted"] for x in m["labels"] if x in m5.CATEGORIES
        ),
        "context": context(recs),
        "a_quote_swap": a,
        "b_key_terms": b,
        "c_d27_lists": c,
    }
    REPORT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for v in (*a, b):
        print(
            f"{v['variant']}: +{v['added_problem_catches']} problem catches "
            f"{ {k: n for k, n in v['by_label'].items() if 'catch' in k} }, "
            f"+{v['added_clean_problems']} clean problems, +{v['added_clean_warnings']} clean "
            f"warnings (clean cites {v['clean_cites']}, checked {v['clean_cites_checked']}) -> "
            f"{'PASSES' if v['passes_D29_rule'] else 'does not pass'}"
        )
    print(f"b candidates (upper bound, no judge): {b['candidates_without_judge']['could_flip']}")
    for name, v in c.items():
        print(f"{name}: claims gained {v['claims_gained']}")
    print(f"-> {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
