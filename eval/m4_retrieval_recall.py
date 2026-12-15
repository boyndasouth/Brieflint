"""Recall@k of C4 passage retrieval on the hand-labelled fixture claims (DECISIONS D23).

Offline: reads the recorded opinions in backend/tests/recorded/opinions/. A claim is a hit at k
if one of its top-k passages contains one of its hand-marked anchors (after evidence.normalize).

    uv run --project backend python eval/m4_retrieval_recall.py
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from brieflint.evidence import normalize
from brieflint.opinion_text import _build, slim_row
from brieflint.passages import TOP_K, retrieve, split_case

ROOT = Path(__file__).resolve().parent.parent
GOLD = ROOT / "eval" / "labels" / "m4_retrieval_gold.json"
RECORDED = ROOT / "backend" / "tests" / "recorded" / "opinions"
OUT = ROOT / "eval" / "reports" / "m4_retrieval_recall.json"


def load_case(cluster_id: int) -> list:
    d = json.loads((RECORDED / f"{cluster_id}.json").read_text(encoding="utf-8"))
    rows = [s for s in (slim_row(r) for r in d["json"]["results"]) if s]
    return _build(cluster_id, rows)


def main() -> None:
    items = json.loads(GOLD.read_text(encoding="utf-8"))["items"]
    rows = []
    for it in items:
        passages = split_case(load_case(it["cluster"]))
        anchors = [normalize(a) for a in it["anchors"]]
        joined = normalize("\n".join(p.text for p in passages))
        missing = [a for a in anchors if a not in joined]
        if len(missing) == len(anchors):
            raise SystemExit(f"{it['case']}: no anchor occurs in any passage (label error)")
        top = retrieve(it["claim"], passages, k=TOP_K)
        rank = next(
            (i for i, p in enumerate(top, 1) if any(a in normalize(p.text) for a in anchors)),
            None,
        )
        rows.append(
            {
                "fixture": it["fixture"],
                "case": it["case"],
                "rank": rank,
                "passages_in_case": len(passages),
            }
        )
        print(f"{it['fixture']:16} {it['case']:24} rank={rank} of {len(passages)} passages")
    n = len(rows)
    recall = {
        f"recall@{k}": sum(1 for r in rows if r["rank"] and r["rank"] <= k) / n for k in (1, 3, 5)
    }
    print({k: f"{v:.0%}" for k, v in recall.items()}, f"n={n}")
    OUT.write_text(
        json.dumps(
            {
                "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "k": TOP_K,
                "n": n,
                **recall,
                "items": rows,
            },
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
