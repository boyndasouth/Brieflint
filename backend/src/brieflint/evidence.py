"""Verifies that every evidence snippet appears in the fetched source text (SPEC §5).

Only this module sets `Evidence.verified = True`. M1 uses it for C1/C2, where the source is the
CourtListener record we fetched; M3/M4 use it against opinion text.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from brieflint.models import CitationResult, Evidence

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


_ELLIPSIS = re.compile(r"\.\s*\.\s*\.|…")
MIN_FRAGMENT_WORDS = 6  # D26: each piece of an elided AI quote


def quote_fragments(quote: str) -> list[str]:
    """An AI evidence quote split at its ellipses ("...", ". . .", "…"). Pieces with no letter
    or digit (a closing quotation mark and period left between two ellipses) are dropped."""
    # Sentence punctuation at a piece's ends is trimmed ("individuals." before the opinion's own
    # "..."): the trimmed piece is still verbatim opinion text, only shorter.
    return [f.strip(" .,;:") for f in _ELLIPSIS.split(quote) if re.search(r"[^\W_]", f)]


def fragments_in_order(fragments: list[str], text: str) -> bool:
    """True if every fragment occurs in `text` (normalized), each after the previous one."""
    hay = normalize(text)
    pos = 0
    for f in fragments:
        i = hay.find(normalize(f), pos)
        if i < 0:
            return False
        pos = i + len(normalize(f))
    return bool(fragments)


def make_evidence_ordered(fragments: list[str], source_text: str, source_url: str) -> Evidence:
    """D26: evidence from an AI quote with ellipses. Verified only if there are at least two
    fragments, each of MIN_FRAGMENT_WORDS words or more, and they occur in order in the source.
    The snippet shows them joined with " … "."""
    ok = (
        len(fragments) >= 2
        and all(len(f.split()) >= MIN_FRAGMENT_WORDS for f in fragments)
        and fragments_in_order(fragments, source_text)
    )
    return Evidence(snippet=ELLIPSIS_JOIN.join(fragments), source_url=source_url, verified=ok)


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


def _word_forms(w: str) -> str:
    """A regex for a word with plural, possessive, -ed and -ing endings: party, parties, party's,
    parties', attorney, attorneys, attorneys'."""
    stem, ends = (
        (w[:-1], r"(?:y|ies|ys|ied|ying)") if w.endswith("y") else (w, r"(?:s|es|ed|d|ing)?")
    )
    return re.escape(stem) + ends + r"(?:'s|')?"


def verify_absent(terms: list[str], opinion_text: str, source_url: str) -> Evidence:
    """Evidence that none of `terms` occurs in the opinion (DECISIONS D22 item 2).

    Checked again here, independently of the key-term code: each term's words, in order, with
    only non-letters, a possessive or a plural ending, or a stopword-free gap of nothing between
    them, must not occur in the normalized opinion text. The snippet names the terms searched.
    `verified` is True only if there are terms and none of them occurs.
    """
    text = normalize(opinion_text)
    found = False
    for term in terms:
        words = term.split()
        if not words:
            continue
        pattern = r"[^a-z]+(?:[a-z]+[^a-z]+){0,3}?".join(_word_forms(w) for w in words)
        if re.search(r"\b" + pattern + r"\b", text):
            found = True
            break
    snippet = "Searched the whole opinion for: " + "; ".join(terms) + ". None found."
    return Evidence(snippet=snippet, source_url=source_url, verified=bool(terms) and not found)


def strip_unverified(results: list[CitationResult]) -> int:
    """Last guard before results leave the server (M4 exit check, D25 item 5): no opinion text
    is shown unless it was string-verified. Blanks unverified snippets and any C4 passage that
    isn't backed by verified evidence. Returns how many it blanked (should always be 0)."""
    stripped = 0
    for r in results:
        for f in r.findings:
            if f.evidence is not None and not f.evidence.verified and f.evidence.snippet:
                f.evidence.snippet = ""
                stripped += 1
            p = f.proposition
            if p is not None and p.passage_text and not (f.evidence and f.evidence.verified):
                p.passage_text = ""
                stripped += 1
    return stripped
