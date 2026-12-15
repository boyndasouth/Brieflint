"""Compare NLI checkpoints on the hand-labelled pairs (DECISIONS D24). Offline after the
one-time model downloads from the HF Hub (no CourtListener or LLM calls).

For each model: load time, resident memory after load and peak during scoring, CPU time per
pair (2 threads, like the free Space's 2 vCPU), 3-way accuracy (argmax), and what the cascade
would do at the 0.8 thresholds (D22): entailment >= 0.8 passes the cite, contradiction >= 0.8
makes it a warning. A wrong pass (the label is not entailment) is the costly error.

    uv run --project backend --extra nli python eval/m4_nli_compare.py
"""

from __future__ import annotations

import argparse
import gc
import json
import threading
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import psutil

from brieflint.nli import TransformersNLI

ROOT = Path(__file__).resolve().parent.parent
PAIRS = ROOT / "eval" / "labels" / "m4_nli_pairs.jsonl"
OUT = ROOT / "eval" / "reports" / "m4_nli_compare.json"
MODELS = [
    "cross-encoder/nli-deberta-v3-xsmall",
    "cross-encoder/nli-deberta-v3-small",
    "cross-encoder/nli-deberta-v3-base",
    "MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli",
]
THRESHOLD = 0.8
THREADS = 2


class PeakRSS:
    def __init__(self) -> None:
        self.proc = psutil.Process()
        self.peak = self.proc.memory_info().rss
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(0.02):
            self.peak = max(self.peak, self.proc.memory_info().rss)

    def __enter__(self) -> PeakRSS:
        self._t.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._t.join()


def evaluate(name: str, pairs: list[dict]) -> dict:
    gc.collect()
    base = psutil.Process().memory_info().rss
    with PeakRSS() as mem:
        model = TransformersNLI(name, threads=THREADS)
        loaded = psutil.Process().memory_info().rss
        model.scores("warm up", ["warm up passage"])
        rows = []
        t0 = time.perf_counter()
        for p in pairs:
            t = time.perf_counter()
            (s,) = model.scores(p["claim"], [p["passage"]])
            dt = time.perf_counter() - t
            probs = {
                "entailment": s.entailment,
                "neutral": s.neutral,
                "contradiction": s.contradiction,
            }
            pred = max(probs, key=lambda k: probs[k])
            decision = (
                "pass"
                if s.entailment >= THRESHOLD
                else "contradicts"
                if s.contradiction >= THRESHOLD
                else "undecided"
            )
            rows.append(
                {
                    "id": p["id"],
                    "label": p["label"],
                    "partial": p["partial"],
                    "pred": pred,
                    "decision": decision,
                    "probs": {k: round(v, 3) for k, v in probs.items()},
                    "seconds": round(dt, 3),
                }
            )
        total = time.perf_counter() - t0
    n = len(rows)
    passes = [r for r in rows if r["decision"] == "pass"]
    contras = [r for r in rows if r["decision"] == "contradicts"]
    secs = sorted(r["seconds"] for r in rows)
    result = {
        "model": name,
        "load_seconds": round(model.load_seconds, 1),
        "rss_after_load_mb": round((loaded - base) / 2**20),
        "peak_rss_mb": round(mem.peak / 2**20),
        "seconds_per_pair_mean": round(total / n, 3),
        "seconds_per_pair_p95": secs[int(0.95 * (n - 1))],
        "accuracy_3way": round(sum(r["pred"] == r["label"] for r in rows) / n, 3),
        "by_label": {
            lab: f"{sum(r['pred'] == lab for r in rows if r['label'] == lab)}/{c}"
            for lab, c in Counter(r["label"] for r in rows).items()
        },
        "decided_pass": len(passes),
        "wrong_pass": [r["id"] for r in passes if r["label"] != "entailment"],
        "decided_contradicts": len(contras),
        "wrong_contradicts": [r["id"] for r in contras if r["label"] != "contradiction"],
        "undecided": n - len(passes) - len(contras),
        "rows": rows,
    }
    del model
    gc.collect()
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=MODELS)
    args = ap.parse_args()
    pairs = [json.loads(line) for line in PAIRS.read_text(encoding="utf-8").splitlines() if line]
    results = []
    for name in args.models:
        r = evaluate(name, pairs)
        results.append(r)
        print(
            f"{name}: acc={r['accuracy_3way']} {r['by_label']} pass={r['decided_pass']} "
            f"wrong_pass={r['wrong_pass']} contra={r['decided_contradicts']} "
            f"wrong_contra={r['wrong_contradicts']} undecided={r['undecided']} "
            f"load={r['load_seconds']}s rss+={r['rss_after_load_mb']}MB peak={r['peak_rss_mb']}MB "
            f"pair={r['seconds_per_pair_mean']}s p95={r['seconds_per_pair_p95']}s"
        )
    # One model per process gives clean memory numbers; results are merged by model name.
    old = json.loads(OUT.read_text(encoding="utf-8"))["results"] if OUT.exists() else []
    done = {r["model"] for r in results}
    merged = [r for r in old if r["model"] not in done] + results
    merged.sort(key=lambda r: MODELS.index(r["model"]) if r["model"] in MODELS else 99)
    OUT.write_text(
        json.dumps(
            {
                "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "pairs": len(pairs),
                "threshold": THRESHOLD,
                "threads": THREADS,
                "results": merged,
            },
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
