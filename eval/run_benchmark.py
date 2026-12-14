"""Run Brieflint on LePhantomCite (SPEC §9). Implemented in M5.

Resumable: per-item results are appended to JSONL, and items already done are skipped.
Data lives in eval/data/ (gitignored).
"""

import argparse
import sys
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
REPORTS_DIR = Path(__file__).parent / "reports"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--subset", type=int, default=None, help="stratified subset size")
    parser.add_argument("--resume", action="store_true", help="skip items already done")
    parser.parse_args(argv)
    print("run_benchmark is not implemented yet (milestone M5).", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
