"""Stage the Hugging Face Space repo from an explicit allow-list (DECISIONS D43).

Copies only the files the image needs: never a copy of backend/. Then re-checks the staged tree
and fails if anything outside the allow-list is there (.env files, tests, eval data, fixtures,
recordings). Only git-tracked files under src/ are taken, so stray local files can't slip in.

    python backend/scripts/stage_space.py <out_dir>
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

# Staged path -> path under backend/.
FIXED = {
    "Dockerfile": "Dockerfile",
    ".dockerignore": ".dockerignore",
    "pyproject.toml": "pyproject.toml",
    "uv.lock": "uv.lock",
    "README.md": "space/README.md",
}
SOURCE = re.compile(r"^src/brieflint/[A-Za-z0-9_]+(/[A-Za-z0-9_]+)*\.py$")


def allowed(rel: str) -> bool:
    return rel in FIXED or bool(SOURCE.match(rel))


def tracked_sources() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--", "src"],
        cwd=BACKEND,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [line for line in out.splitlines() if line]


def offending(root: Path) -> list[str]:
    """Staged files outside the allow-list (relative, '/'-separated)."""
    bad = []
    for path in sorted(root.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(root).as_posix()
        if rel.startswith(".git/"):
            continue
        if not allowed(rel):
            bad.append(rel)
    return bad


def stage(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    if any(p for p in out.iterdir() if p.name != ".git"):
        raise SystemExit(f"{out} is not empty")
    for dest, src in FIXED.items():
        shutil.copyfile(BACKEND / src, out / dest)
    for rel in tracked_sources():
        if not SOURCE.match(rel):
            raise SystemExit(f"not in the allow-list, not staged: {rel}")
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(BACKEND / rel, out / rel)
    bad = offending(out)
    if bad:
        raise SystemExit("outside the allow-list: " + ", ".join(bad))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    stage(Path(sys.argv[1]))
    print("staged", sum(1 for p in Path(sys.argv[1]).rglob("*") if p.is_file()), "files")
