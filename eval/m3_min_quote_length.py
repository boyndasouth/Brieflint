"""DECISIONS D14 item 6: measure how short quotes score against UNRELATED opinions (offline).

Takes random n-word phrases from one recorded opinion and matches them (the C3 matcher, best of
the case's opinions) against every OTHER recorded case. A fuzzy score on a short phrase is
meaningless if unrelated text often reaches the 80 cut-off; MIN_WORDS is the smallest n where it
(almost) never does. Writes eval/reports/m3_min_quote_length.json. No API calls.

    uv run --project backend python eval/m3_min_quote_length.py
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from brieflint.opinion_text import from_slim, ordered, slim_row
from brieflint.quotes import FAIL_BELOW, best_match, tokenize

ROOT = Path(__file__).resolve().parents[1]
RECORDED = ROOT / "backend" / "tests" / "recorded" / "opinions"
OUT = ROOT / "eval" / "reports" / "m3_min_quote_length.json"
SAMPLES_PER_N = 120
LENGTHS = [3, 4, 5, 6, 7, 8, 10, 12]
SEED = 3


def main() -> None:
    cases = {}
    for path in sorted(RECORDED.glob("*.json")):
        d = json.loads(path.read_text(encoding="utf-8"))
        cid = d["cluster_id"]
        ops = [from_slim(cid, slim_row(r)) for r in d["json"]["results"]]
        cases[cid] = ordered([o for o in ops if o is not None])
    rng = random.Random(SEED)
    rows = []
    for n in LENGTHS:
        scores, exact = [], 0
        for _ in range(SAMPLES_PER_N):
            src = rng.choice(list(cases))
            text = cases[src][0].text
            toks = tokenize(text)
            i = rng.randrange(0, len(toks) - n)
            phrase = text[toks[i].start : toks[i + n - 1].end]
            target = rng.choice([c for c in cases if c != src])
            r = best_match(phrase, cases[target])
            score = r.score if r else 0.0
            if r is not None and r.status == "pass":
                exact += 1
            scores.append(score)
        scores.sort()
        rows.append(
            {
                "words": n,
                "samples": len(scores),
                "share_scoring_80_or_more": round(
                    sum(s >= FAIL_BELOW for s in scores) / len(scores), 3
                ),
                "share_exact_match": round(exact / len(scores), 3),
                "p50": round(scores[len(scores) // 2], 1),
                "p95": round(scores[int(len(scores) * 0.95)], 1),
                "max": round(scores[-1], 1),
            }
        )
        print(rows[-1])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps(
            {
                "what": "C3 scores of random n-word phrases against unrelated recorded opinions",
                "cases": sorted(cases),
                "seed": SEED,
                "rows": rows,
            },
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
