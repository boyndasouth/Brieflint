"""`brieflint` command-line entry point. M0: argument parsing only."""

import argparse
import sys
from pathlib import Path

from brieflint import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="brieflint",
        description="Check legal citations in a brief. Not legal advice; not a citator.",
    )
    parser.add_argument("--version", action="version", version=f"brieflint {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="Check the citations in a plain-text file.")
    check.add_argument("path", type=Path)
    check.add_argument("--depth", choices=["fast", "full"], default="full")
    check.add_argument("--privacy-mode", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "check":
        print("brieflint check is not implemented yet (milestone M1).", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
