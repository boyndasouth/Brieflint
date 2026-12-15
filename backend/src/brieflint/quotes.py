"""C3 quote fidelity (SPEC §5, DECISIONS D14).

A quote passes only if its words appear in the opinion, in order, fragment by fragment (ellipses
and longer bracketed insertions split fragments). Case, punctuation, quotation marks, footnote
markers, hyphenation and an omitted internal citation still pass, with a note. A changed, added
or removed word is a near-miss (warning, with a word diff). A quote of at least MIN_WORDS words
whose best match scores below FAIL_BELOW is "not found" (problem). Shorter quotes that don't
match exactly are `unknown`: a fuzzy score on a few words means nothing.

Matching is on normalized word tokens; every token keeps its offsets in the cleaned opinion text,
so the evidence snippet is real opinion text, which `evidence.py` then verifies.
"""

from __future__ import annotations

import bisect
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Literal

from rapidfuzz import fuzz

from brieflint.evidence import make_evidence_parts
from brieflint.models import DiffPart, Finding, QuoteDetail
from brieflint.opinion_text import OpinionText
from brieflint.outcome import CheckOutcome, Signal
from brieflint.ratelimit import BUDGET_MESSAGE

# D14 item 6: quotes shorter than this can pass (exact match) but never fail or warn.
# Measured on the recorded opinions; see DECISIONS D14 "Minimum length (measured)".
MIN_WORDS = 8
FAIL_BELOW = 80.0  # SPEC §5: best match < 80 = not found
BRACKET_GAP_MAX = 12  # opinion words a bracketed insertion may stand for
ELLIPSIS_GAP_MAX = 2000  # opinion words an ellipsis may skip
MAX_EXACT_CANDIDATES = 200

MSG_PASS = "Quote found in the opinion."
MSG_NEAR = "Quote differs from the opinion."
MSG_FAIL = "Quote not found in opinion."
MSG_FAIL_WEAK = "Quote not found in opinion. It may not be from this case."
MSG_SHORT = "Quote too short to check reliably."
MSG_AMBIGUOUS = "Couldn't tell which case this quote is from."
MSG_NO_TEXT = (
    "The opinion text isn't available on CourtListener, so this quote couldn't be checked."
)
MSG_UNVERIFIED = "Couldn't confirm the matching opinion text, so this quote couldn't be checked."
MSG_ERROR = "Couldn't get the opinion from CourtListener. Try again later."
MSG_NOT_CONFIGURED = "Opinion lookup isn't set up (no CourtListener token)."

NOTE_CASE = "Capitalization differs from the opinion."
NOTE_QUOTES = "Internal quotation marks differ from the opinion."
NOTE_FOOTNOTE = "A footnote marker in the opinion is left out."
NOTE_CITATION = "A citation inside the quoted passage is left out without an ellipsis."
NOTE_HYPHEN = "Hyphenation or spacing differs from the opinion."
NOTE_SPELLING = "Spelling differs from the opinion (for example, benefitted / benefited)."

# D18: spelling variants that pass with a note. Short and fixed on purpose: any other changed
# word is a word change (warning or problem).
_SPELLING_PAIRS = (
    ("benefited", "benefitted"),
    ("benefiting", "benefitting"),
    ("traveled", "travelled"),
    ("traveling", "travelling"),
    ("canceled", "cancelled"),
    ("canceling", "cancelling"),
    ("counseled", "counselled"),
    ("counseling", "counselling"),
    ("labeled", "labelled"),
    ("modeled", "modelled"),
    ("judgment", "judgement"),
    ("judgments", "judgements"),
    ("acknowledgment", "acknowledgement"),
    ("focused", "focussed"),
)
SPELLING_VARIANTS = frozenset(frozenset(p) for p in _SPELLING_PAIRS)


def spelling_variant(a: str, b: str) -> bool:
    """True if normalized words `a` and `b` are the same word spelled two accepted ways."""
    return frozenset((a, b)) in SPELLING_VARIANTS


Status = Literal["pass", "near", "fail", "short"]
GapKind = Literal["start", "ellipsis", "bracket"]


# --- tokens ---------------------------------------------------------------------------------

_TOKEN = re.compile(r"[^\W_]+(?:(?:['’]|-\s*)[^\W_]+)*")


@dataclass(frozen=True)
class Tok:
    norm: str
    start: int
    end: int


def _norm_token(raw: str) -> str:
    return re.sub(r"[\s'’\-]", "", unicodedata.normalize("NFKC", raw).casefold())


def tokenize(text: str) -> list[Tok]:
    """Word tokens. Apostrophes and hyphens (also across a line break) join a word: "long-shot",
    "sanc-\\ntionable" and "don't" are one token each, so hyphenation never splits a match."""
    return [Tok(_norm_token(m.group()), m.start(), m.end()) for m in _TOKEN.finditer(text)]


# --- the brief's quote ------------------------------------------------------------------------


@dataclass
class Fragment:
    text: str
    tokens: list[Tok]
    gap_before: GapKind

    @property
    def norms(self) -> list[str]:
        return [t.norm for t in self.tokens]


_SIC = re.compile(r"\s*\[sic\]", re.IGNORECASE)
_ELLIPSIS = re.compile(r"(?:\.\s?){3,}|…")
# "[T]he": one bracketed letter starting a word is a capitalization change. A bracket attached
# to the middle or end of a word ("produce[s]", "claim[]", "th[is]") is an alteration of that word
# and becomes a gap (D18). "[,]" and a standalone "[]" carry no words and are dropped.
_ONE_LETTER = re.compile(r"(?<!\w)\[([^\W\d_])\](?=\w)")
_NO_WORDS = re.compile(r"\[[^\]\w]+\]|(?<!\w)\[\](?!\w)")
_BRACKET_WORD = re.compile(r"\S*\[[^\]]*\]\S*")


def parse_quote(quote: str) -> list[Fragment]:
    """Split a quote into fragments (D14 item 2). `[T]he` -> `The`; `[sic]` and `[,]` dropped;
    any other bracketed text (with the word it's in, e.g. `produce[s]`, `claim[]`) is a gap, as
    is an ellipsis (D18)."""
    text = _NO_WORDS.sub("", _ONE_LETTER.sub(r"\1", _SIC.sub("", quote)))
    frags: list[Fragment] = []
    pending: GapKind = "start"
    for i, piece in enumerate(_ELLIPSIS.split(text)):
        if i > 0:
            pending = "ellipsis"
        for j, sub in enumerate(_BRACKET_WORD.split(piece)):
            if j > 0 and pending != "ellipsis":
                pending = "bracket"
            toks = tokenize(sub)
            if toks:
                frags.append(Fragment(sub, toks, pending if frags else "start"))
                pending = "start"
    return frags


def bracket_altered_words(quote: str) -> frozenset[str]:
    """Normalized words whose first letter the brief changed in brackets ("[T]he" -> "the")."""
    return frozenset(
        _norm_token(a + b) for a, b in re.findall(r"(?<!\w)\[([^\W\d_])\](\w+)", quote)
    )


# --- the opinion ------------------------------------------------------------------------------


@dataclass
class _Index:
    toks: list[Tok]
    norms: list[str]
    positions: dict[str, list[int]]
    joined: str  # norms joined with spaces, for rapidfuzz
    jstarts: list[int]  # start of each token in `joined`


@lru_cache(maxsize=32)
def _index(text: str) -> _Index:
    toks = tokenize(text)
    norms = [t.norm for t in toks]
    positions: dict[str, list[int]] = {}
    for i, n in enumerate(norms):
        positions.setdefault(n, []).append(i)
    jstarts, pos = [], 0
    for n in norms:
        jstarts.append(pos)
        pos += len(n) + 1
    return _Index(toks, norms, positions, " ".join(norms), jstarts)


@dataclass
class _FragMatch:
    lo: int  # opinion token span [lo, hi)
    hi: int
    score: float
    opcodes: list[tuple[str, int, int, int, int]] = field(default_factory=list)


def _exact_chain(idx: _Index, frags: list[Fragment]) -> list[_FragMatch] | None:
    """All fragments matching exactly, in order, within the allowed gaps (first found)."""

    def at(p: int, norms: list[str]) -> bool:
        return idx.norms[p : p + len(norms)] == norms

    def search(k: int, prev_hi: int) -> list[_FragMatch] | None:
        if k == len(frags):
            return []
        f = frags[k]
        n = len(f.tokens)
        lo = 0 if k == 0 else prev_hi
        hi = len(idx.norms)
        if k > 0:
            hi = prev_hi + (BRACKET_GAP_MAX if f.gap_before == "bracket" else ELLIPSIS_GAP_MAX)
        cands = idx.positions.get(f.norms[0], [])
        start = bisect.bisect_left(cands, lo)
        for p in cands[start : start + MAX_EXACT_CANDIDATES]:
            if p > hi:
                break
            if at(p, f.norms):
                rest = search(k + 1, p + n)
                if rest is not None:
                    return [_FragMatch(p, p + n, 100.0, [("equal", 0, n, p, p + n)]), *rest]
        return None

    return search(0, 0)


def _fuzzy(idx: _Index, f: Fragment, lo: int, hi: int) -> _FragMatch | None:
    """Best approximate match of one fragment in opinion tokens [lo, hi)."""
    lo, hi = max(0, lo), min(len(idx.norms), hi)
    if lo >= hi:
        return None
    lo_c = idx.jstarts[lo]
    hi_c = idx.jstarts[hi - 1] + len(idx.norms[hi - 1])
    needle = " ".join(f.norms)
    hay = idx.joined[lo_c:hi_c]
    if len(needle) >= len(hay):
        al_score, ds, de = fuzz.ratio(needle, hay), lo_c, hi_c
    else:
        al = fuzz.partial_ratio_alignment(needle, hay)
        if al is None:
            return None
        al_score, ds, de = al.score, lo_c + al.dest_start, lo_c + al.dest_end
    i = max(lo, bisect.bisect_right(idx.jstarts, ds) - 1)
    j = min(hi, max(i + 1, bisect.bisect_left(idx.jstarts, de)))
    # Refine on words: widen by the quote's length (an omitted internal citation or a footnote
    # can sit inside the passage), then trim to the matching words, keeping room for changed
    # words at the ends. Tiny stray matches far from the rest ("the", "of") are dropped.
    reach = max(3, len(f.norms))
    w_lo, w_hi = max(lo, i - reach), min(hi, j + reach)
    window = idx.norms[w_lo:w_hi]
    blocks = [
        b
        for b in SequenceMatcher(None, f.norms, window, autojunk=False).get_matching_blocks()
        if b.size
    ]
    while (
        len(blocks) > 1 and blocks[0].size <= 2 and blocks[1].b - blocks[0].b - blocks[0].size > 3
    ):
        blocks.pop(0)
    while (
        len(blocks) > 1
        and blocks[-1].size <= 2
        and blocks[-1].b - blocks[-2].b - blocks[-2].size > 3
    ):
        blocks.pop()
    if blocks:
        first, last = blocks[0], blocks[-1]
        s_lo = max(w_lo, w_lo + first.b - first.a)
        s_hi = min(w_hi, w_lo + last.b + last.size + (len(f.norms) - last.a - last.size))
    else:
        s_lo, s_hi = i, j
    span = idx.norms[s_lo:s_hi]
    ops = SequenceMatcher(None, f.norms, span, autojunk=False).get_opcodes()
    opcodes = [(tag, a1, a2, s_lo + b1, s_lo + b2) for tag, a1, a2, b1, b2 in ops]
    return _FragMatch(s_lo, s_hi, float(al_score), opcodes)


def _fuzzy_chain(idx: _Index, frags: list[Fragment]) -> tuple[list[_FragMatch], bool]:
    """Anchor on the longest fragment, then place the others around it. Returns the matches and
    whether the fragments were found out of order."""
    anchor = max(range(len(frags)), key=lambda k: len(frags[k].tokens))
    out: dict[int, _FragMatch] = {}
    a = _fuzzy(idx, frags[anchor], 0, len(idx.norms))
    if a is None:
        return [], False
    out[anchor] = a
    out_of_order = False
    hi_bound = a.lo
    for k in range(anchor - 1, -1, -1):  # backwards from the anchor
        gap = BRACKET_GAP_MAX if frags[k + 1].gap_before == "bracket" else ELLIPSIS_GAP_MAX
        n = len(frags[k].tokens)
        m = _fuzzy(idx, frags[k], hi_bound - gap - n, hi_bound)
        if m is None or m.score < FAIL_BELOW:
            m2 = _fuzzy(idx, frags[k], 0, len(idx.norms))
            if m2 is not None and (m is None or m2.score > m.score):
                out_of_order = out_of_order or m2.lo >= hi_bound
                m = m2
        if m is None:
            return [], False
        out[k] = m
        hi_bound = m.lo
    lo_bound = a.hi
    for k in range(anchor + 1, len(frags)):
        gap = BRACKET_GAP_MAX if frags[k].gap_before == "bracket" else ELLIPSIS_GAP_MAX
        n = len(frags[k].tokens)
        m = _fuzzy(idx, frags[k], lo_bound, lo_bound + gap + n)
        if m is None or m.score < FAIL_BELOW:
            m2 = _fuzzy(idx, frags[k], 0, len(idx.norms))
            if m2 is not None and (m is None or m2.score > m.score):
                out_of_order = out_of_order or m2.lo < lo_bound
                m = m2
        if m is None:
            return [], False
        out[k] = m
        lo_bound = m.hi
    return [out[k] for k in range(len(frags))], out_of_order


# --- classification ----------------------------------------------------------------------------

_CITE_LIKE = re.compile(
    r"\d+\s+[A-Z][A-Za-z.\d' ]{0,20}?\s+\d+|\sv\.\s|\bId\.|\bsupra\b|\bU\.S\.C\b|§",
)
# Quotation marks, not apostrophes: a single mark between letters ("court’s") is an apostrophe.
_QUOTE_MARKS = re.compile(r"[\"“”]|(?<!\w)['‘’]|['‘’](?!\w)")


@dataclass
class MatchResult:
    status: Status
    score: float
    n_words: int
    opinion: OpinionText
    parts: list[str]  # opinion text of each fragment's match (the evidence passages)
    notes: list[str]
    diff: list[DiffPart]
    out_of_order: bool = False


def _slice(text: str, toks: list[Tok], a: int, b: int) -> str:
    return text[toks[a].start : toks[b - 1].end] if b > a else ""


def _case_differs(
    f: Fragment, a1: int, a2: int, b1: int, idx: _Index, op: OpinionText, altered: frozenset[str]
) -> bool:
    for k in range(a2 - a1):
        bt, ot = f.tokens[a1 + k], idx.toks[b1 + k]
        if bt.norm in altered:
            continue
        b_raw, o_raw = f.text[bt.start : bt.end], op.text[ot.start : ot.end]
        if b_raw != o_raw and b_raw.casefold() == o_raw.casefold():
            return True
    return False


_TRAILING_PUNCT = re.compile(r"[^\w\s“‘]*")


def _segment(text: str, toks: list[Tok], a: int, b: int, last: int) -> str:
    """Display text for tokens [a, b): up to the next token, so punctuation and spaces between
    words are kept; the fragment's last segment keeps its closing punctuation ("(2)." / "”")."""
    if b <= a:
        return ""
    if b < last:
        return text[toks[a].start : toks[b].start]
    end = toks[b - 1].end
    end += _TRAILING_PUNCT.match(text, end).end() - end  # type: ignore[union-attr]
    return text[toks[a].start : end]


def _classify(
    frags: list[Fragment],
    matches: list[_FragMatch],
    op: OpinionText,
    idx: _Index,
    out_of_order: bool,
    altered: frozenset[str] = frozenset(),
) -> MatchResult:
    notes: set[str] = set()
    word_changes = False
    diff: list[DiffPart] = []
    parts: list[str] = []
    for k, (f, m) in enumerate(zip(frags, matches, strict=True)):
        if k > 0:
            diff.append(DiffPart(op="gap", brief=" … ", opinion=" … "))
        parts.append(_slice(op.text, idx.toks, m.lo, m.hi))
        for tag, a1, a2, b1, b2 in m.opcodes:
            brief = _segment(f.text, f.tokens, a1, a2, len(f.tokens))
            opinion = _segment(op.text, idx.toks, b1, b2, m.hi)
            if tag == "equal":
                if _case_differs(f, a1, a2, b1, idx, op, altered):
                    notes.add(NOTE_CASE)
                diff.append(DiffPart(op="equal", brief=brief, opinion=opinion))
                continue
            b_norms = [t.norm for t in f.tokens[a1:a2]]
            o_norms = idx.norms[b1:b2]
            if tag == "replace" and "".join(b_norms) == "".join(o_norms):
                notes.add(NOTE_HYPHEN)
                diff.append(DiffPart(op="equal", brief=brief, opinion=opinion))
                continue
            if (
                tag == "replace"
                and len(b_norms) == len(o_norms)
                and all(spelling_variant(b, o) for b, o in zip(b_norms, o_norms, strict=True))
            ):
                notes.add(NOTE_SPELLING)
                diff.append(DiffPart(op="equal", brief=brief, opinion=opinion))
                continue
            if tag == "insert" and all(n.isdigit() and len(n) <= 3 for n in o_norms):
                notes.add(NOTE_FOOTNOTE)
                diff.append(DiffPart(op="insert", opinion=opinion))
                continue
            if tag == "insert" and _CITE_LIKE.search(" " + opinion):
                notes.add(NOTE_CITATION)
                diff.append(DiffPart(op="insert", opinion=opinion))
                continue
            word_changes = True
            diff.append(DiffPart(op=tag, brief=brief, opinion=opinion))  # type: ignore[arg-type]
        brief_quotes = bool(_QUOTE_MARKS.search(f.text))
        opinion_quotes = bool(_QUOTE_MARKS.search(parts[-1]))
        if brief_quotes != opinion_quotes:
            notes.add(NOTE_QUOTES)
    n_words = sum(len(f.tokens) for f in frags)
    score = sum(m.score * len(f.tokens) for f, m in zip(frags, matches, strict=True)) / max(
        1, n_words
    )
    if not word_changes and not out_of_order:
        status: Status = "pass"
    elif n_words < MIN_WORDS:
        status = "short"
    elif score < FAIL_BELOW:
        status = "fail"
    else:
        status = "near"
    return MatchResult(status, score, n_words, op, parts, sorted(notes), diff, out_of_order)


def match_in_opinion(quote: str, op: OpinionText) -> MatchResult | None:
    frags = parse_quote(quote)
    if not frags:
        return None
    idx = _index(op.text)
    if not idx.norms:
        return None
    altered = bracket_altered_words(quote)
    exact = _exact_chain(idx, frags)
    if exact is not None:
        return _classify(frags, exact, op, idx, False, altered)
    fuzzy, out_of_order = _fuzzy_chain(idx, frags)
    if not fuzzy:
        return None
    return _classify(frags, fuzzy, op, idx, out_of_order, altered)


def best_match(quote: str, opinions: list[OpinionText]) -> MatchResult | None:
    """D13 item 8: the first opinion (in matching order) where the quote passes; otherwise the
    best-scoring match, preferring majority opinions on ties."""
    results = [r for r in (match_in_opinion(quote, o) for o in opinions) if r is not None]
    for r in results:
        if r.status == "pass":
            return r
    if not results:
        return None
    return max(results, key=lambda r: (r.score, r.opinion.role == "majority"))


# --- findings --------------------------------------------------------------------------------


def _outcome(signal: Signal, status: str, summary: str, **kw: object) -> CheckOutcome:
    return CheckOutcome(signal, Finding(check="quote", status=status, summary=summary, **kw))


def _minority_message(op: OpinionText, title: str) -> str:
    who = f" ({title} {op.author})" if op.author else ""
    part = "the dissent" if op.role == "dissent" else "a concurrence"
    return f"This language is from {part}{who}, not the majority opinion."


def check_quote(
    quote: str,
    opinions: list[OpinionText],
    source_url: str,
    *,
    judge_title: str = "Judge",
    strong: bool = True,
) -> CheckOutcome:
    """C3 for one quote against a case's opinions (already loaded, in matching order).

    `strong` is the ownership strength (D17 item 7): a quote whose owning cite is uncertain is
    at most a warning when it isn't found."""
    detail = QuoteDetail(brief_text=quote)
    r = best_match(quote, opinions)
    if r is None:  # nothing to show as evidence: never a problem without it
        return _outcome("quote_unverified", "unknown", MSG_UNVERIFIED, quote=detail)
    evidence = make_evidence_parts(r.parts, r.opinion.text, source_url)
    detail = QuoteDetail(
        brief_text=quote,
        opinion_text=evidence.snippet,
        opinion_type=r.opinion.label,
        opinion_author=r.opinion.author,
        notes=r.notes if r.status == "pass" else [],  # pass notes only (D14 item 3)
        diff=r.diff,
    )
    if r.status == "short":
        return _outcome("quote_too_short", "unknown", MSG_SHORT, quote=detail)
    if not evidence.verified:
        return _outcome("quote_unverified", "unknown", MSG_UNVERIFIED, quote=detail)
    kw = {"evidence": evidence, "quote": detail, "confidence": round(r.score / 100, 2)}
    if r.status == "pass":
        if r.opinion.role != "majority":
            msg = _minority_message(r.opinion, judge_title)
            return _outcome("quote_minority_opinion", "fail", msg, **kw)
        return _outcome("quote_ok", "pass", MSG_PASS, **kw)
    if r.status == "near":
        return _outcome("quote_near_miss", "fail", MSG_NEAR, **kw)
    if not strong:
        return _outcome("quote_not_found_weak", "fail", MSG_FAIL_WEAK, **kw)
    return _outcome("quote_not_found", "fail", MSG_FAIL, **kw)


def not_checked(signal: Signal, quote: str) -> CheckOutcome:
    """C3 that couldn't run: ambiguous owner, no opinion text, budget/cap, error."""
    summary = {
        "quote_owner_ambiguous": MSG_AMBIGUOUS,
        "quote_no_text": MSG_NO_TEXT,
        "quote_over_limit": BUDGET_MESSAGE,
        "quote_fetch_error": MSG_ERROR,
        "quote_not_configured": MSG_NOT_CONFIGURED,
    }[signal]
    return _outcome(signal, "unknown", summary, quote=QuoteDetail(brief_text=quote))
