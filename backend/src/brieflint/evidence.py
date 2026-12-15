"""Verifies that every evidence snippet appears in the fetched source text (SPEC §5).

Only this module sets `Evidence.verified = True`. M1 uses it for C1/C2, where the source is the
CourtListener record we fetched; M3/M4 use it against opinion text.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from brieflint.models import Evidence

_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
_DASHES = re.compile(r"[‐-―−]")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES)
    text = _DASHES.sub("-", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def make_evidence(snippet: str, source_text: str, source_url: str) -> Evidence:
    """Build Evidence; `verified` is True only if the snippet occurs in the source text."""
    ok = bool(snippet.strip()) and normalize(snippet) in normalize(source_text)
    return Evidence(snippet=snippet, source_url=source_url, verified=ok)


ELLIPSIS_JOIN = " … "


def make_evidence_parts(parts: list[str], source_text: str, source_url: str) -> Evidence:
    """Evidence made of several passages (a quote split by ellipses, D14). The snippet shows them
    joined with " … "; `verified` is True only if EVERY passage occurs in the source text."""
    source = normalize(source_text)
    ok = bool(parts) and all(p.strip() and normalize(p) in source for p in parts)
    return Evidence(snippet=ELLIPSIS_JOIN.join(parts), source_url=source_url, verified=ok)


def record_text(record: Any) -> str:
    """Source text of a fetched JSON record: its string and number values, one per line.

    Not json.dumps: JSON escaping (\\u0092, \\") makes names with those characters fail
    verification against their own record.
    """
    parts: list[str] = []

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, (str, int, float)) and not isinstance(v, bool):
            parts.append(str(v))

    walk(record)
    return "\n".join(parts)
