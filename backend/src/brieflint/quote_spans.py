"""Find quoted language in a brief and decide which citation it belongs to (DECISIONS D15).

Works on the joined, cleaned document text from `extract.extract_document`, so it sees across
paragraphs. Never logs or stores document text.

Ownership, in order:
1. A quote inside a citation's explanatory parenthetical belongs to that citation. A quote inside
   a "(quoting X)" / "(citing X)" parenthetical belongs to nobody, and X never owns a quote.
2. Otherwise the first citation after the quote owns it if it is in the same sentence, or if it
   starts the next sentence (a citation sentence: only a case name between the sentence break and
   the cite). A paragraph break counts as a sentence break, so a quoted paragraph followed by a
   citation paragraph works too.
3. Otherwise the last citation before the quote in the same sentence ("In Smith, 1 F.3d 1, the
   court held that "..."").
4. If the owning citation carries a See / Cf. / But see / Compare signal, the owner is ambiguous:
   C3 says so instead of guessing.

D17 additions:
5. Record sources. A quote whose lead-in names a lower court or the record ("the district court
   found", "the PSR noted", "the jury", "the ALJ", "the court below") or that is followed directly
   by a record cite ("(App. at 12)", "A12.", "JA 5", "R. 3", "ECF No. 4", "Tr. 7") belongs to no
   case. "The Court held" and "the Supreme Court" are not record sources.
6. Two quotes in a row. If a quote ends a sentence and another quote follows before the next
   citation, that citation doesn't own the first quote (rule 2 is skipped for it).
7. Strength. Ownership is strong when the quote is in the cite's own parenthetical, or the cite
   directly follows the quote in the same sentence or citation sentence with no other quote in
   between. Anything else (a cite before the quote, a cite after another quote) is weak: a failed
   match on weak ownership is at most a warning (pipeline also marks Id./short/supra cites whose
   full cite is in another paragraph as weak).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from brieflint.extract import PARAGRAPH_SEPARATOR, ExtractedCitation

MIN_QUOTE_WORDS_TO_CONSIDER = 2  # one quoted word is a term or a name ("NSI"), not a quotation

Where = Literal["parenthetical", "sentence", "next_sentence", "before", "record"]


@dataclass(frozen=True)
class Quote:
    start: int  # content span in the joined text, without the quotation marks
    end: int
    text: str
    owner: str | None  # citation id, or None if no citation owns it
    ambiguous: bool = False  # owner found but carries a signal (D15 item 5)
    where: Where | None = None
    strong: bool = False  # D17 item 7: only strong ownership can make a cite a problem


_WORD = re.compile(r"[^\W_]+")
_OPEN = {"“", '"'}
_CLOSE = {"”", '"'}

# Lowercase words allowed in a case name ("Estate of X v. Y", "United States ex rel. Z").
_NAME_CONNECTORS = frozenset(
    {
        "v",
        "vs",
        "of",
        "the",
        "and",
        "for",
        "in",
        "re",
        "ex",
        "rel",
        "on",
        "to",
        "de",
        "la",
        "del",
        "du",
        "da",
        "von",
        "van",
        "a",
        "an",
        "at",
        "by",
        "d/b/a",
        "o/b/o",
        "parte",
    }
)
_SIGNAL = re.compile(
    r"(?:^|[\s,;(])(?P<signal>see(?:\s+also|\s+generally)?|cf\.|but\s+see|but\s+cf\.|compare)"
    r"(?:,)?\s+(?P<rest>[^;\"“”]*)$",
    re.IGNORECASE,
)
# A sentence ends after a lowercase word (2+ letters) or a closing quote/paren, before a capital.
# "v.", "Co.", "Inc.", "Cir." and reporter abbreviations don't end sentences; "rel." and "al."
# are lowercase abbreviations that also don't.
_BOUNDARY = re.compile(
    r"(?:(?<=[a-z]{2})(?<!\brel)(?<!\bal)(?<!\bseq)(?<!\bcf)|(?<=[)\]\d])|(?<=\bId))"
    r"[.?!][\"”’)\]]*\s+"
    r"(?=[A-Z“\"])"
)
_PIN = re.compile(r"\s*,?\s*(?:at\s+)?\*?\d[\d\-–—,&n.* ]*?(?=\s*\(|[;.]|\s*$)")
# D17 item 5: lower-court and record sources only. Never "the Court" or "the Supreme Court".
_RECORD_SOURCE = re.compile(
    r"\b(?:district|trial|bankruptcy|magistrate)\s+(?:court|judge)\b"
    r"|\bmagistrate\b|\bcourt\s+below\b|\bthe\s+jury\b|\bPSR\b"
    r"|\bpre-?sentence\s+(?:investigation\s+)?report\b|\bALJ\b|\badministrative\s+law\s+judge\b",
    re.IGNORECASE,
)
_RECORD_CITE_BODY = (
    r"(?:(?:(?:Br\.\s*)?App(?:\.|['’]x)|J\.?\s?A\.?|R\.|Tr\.|Dkt\.?|ECF\s+No\.?)\s*(?:at\s*)?\d"
    r"|A-?\d+\b)"
)
_RECORD_CITE = re.compile(r"[\s,.;:”\"’)]*\(?\s*" + _RECORD_CITE_BODY)
# A record cite anywhere in a stretch of text ("Br. App’x 23."), for "Id." after it.
_RECORD_CITE_IN = re.compile(r"(?:(?<=\s)|(?<=\()|^)" + _RECORD_CITE_BODY)
_REFERENCE_PAREN = re.compile(r"^\(\s*(?:quoting|citing|cited\s+in|quoted\s+in)\b", re.IGNORECASE)


def _word_count(s: str) -> int:
    """Whitespace-separated words that contain a letter or digit ("cello.com" is one)."""
    return sum(1 for w in s.split() if _WORD.search(w))


def find_quotes(text: str) -> list[tuple[int, int]]:
    """(start, end) of each double-quoted span's content, within one paragraph each."""
    spans: list[tuple[int, int]] = []
    pos = 0
    for para in text.split(PARAGRAPH_SEPARATOR):
        open_at: int | None = None
        for i, ch in enumerate(para):
            if open_at is None:
                if ch in _OPEN:
                    open_at = i + 1
            elif ch in _CLOSE:
                spans.append((pos + open_at, pos + i))
                open_at = None
        pos += len(para) + len(PARAGRAPH_SEPARATOR)
    return spans


def _balanced_paren(text: str, start: int) -> int | None:
    """End (exclusive) of the parenthetical opening at `start`, or None if unbalanced."""
    depth = 0
    for i in range(start, min(len(text), start + 2000)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        elif text[i : i + 2] == PARAGRAPH_SEPARATOR:
            return None
    return None


def parentheticals(text: str, cite: ExtractedCitation) -> list[tuple[int, int]]:
    """The parentheticals right after a citation (after any pin cite): court/year, then
    explanatory ones, e.g. `, 398 (1990) (emphasis added) (quoting X)`."""
    pos = cite.end
    m = _PIN.match(text, pos)
    if m:
        pos = m.end()
    groups: list[tuple[int, int]] = []
    while True:
        ws = re.match(r"\s*", text[pos:])
        nxt = pos + (ws.end() if ws else 0)
        if nxt >= len(text) or text[nxt] != "(":
            break
        end = _balanced_paren(text, nxt)
        if end is None:
            break
        groups.append((nxt, end))
        pos = end
    return groups


def _name_like(s: str) -> bool:
    """Only a case name (and the comma before the cite) between here and the cite."""
    s = s.strip()
    if not s:
        return True
    if len(s) > 200 or any(ch in s for ch in '"“”;') or PARAGRAPH_SEPARATOR in s:
        return False
    for word in s.rstrip(",").split():
        bare = word.strip(".,()'’")
        if bare and bare[0].islower() and bare.lower() not in _NAME_CONNECTORS:
            return False
    return True


def _has_signal(lead: str) -> bool:
    m = _SIGNAL.search(lead)
    return bool(m and _name_like(m.group("rest")))


def _boundaries(gap: str, *, quote_terminal: bool) -> list[int]:
    """Sentence-break positions in the text between a quote and a citation, merged."""
    found = [m.end() for m in _BOUNDARY.finditer(gap)]
    found += [m.end() for m in re.finditer(re.escape(PARAGRAPH_SEPARATOR) + r"\s*", gap)]
    lead = re.match(r"\s*", gap)
    if quote_terminal and lead is not None and (lead.end() > 0 or not gap):
        found.append(lead.end())
    elif re.match(r"[.?!]\s+", gap):  # period after the closing quote mark
        found.append(re.match(r"[.?!]\s+", gap).end())  # type: ignore[union-attr]
    merged: list[int] = []
    for b in sorted(set(found)):
        if merged and not gap[merged[-1] : b].strip():
            merged[-1] = b
        else:
            merged.append(b)
    return merged


def _sentence_start(text: str, at: int) -> int:
    """Start of the sentence containing position `at` (paragraph start at the latest)."""
    para_start = text.rfind(PARAGRAPH_SEPARATOR, 0, at)
    para_start = 0 if para_start < 0 else para_start + len(PARAGRAPH_SEPARATOR)
    start = para_start
    for m in _BOUNDARY.finditer(text, para_start, at):
        start = m.end()
    return start


def attach_quotes(text: str, cites: list[ExtractedCitation]) -> list[Quote]:
    """Every quotation of two or more words, with its owning citation (or None)."""
    by_start = sorted(cites, key=lambda c: c.start)
    owned_paren: dict[tuple[int, int], str] = {}  # parenthetical span -> owner id
    reference_parens: list[tuple[int, int]] = []
    for c in by_start:
        for a, b in parentheticals(text, c):
            if _REFERENCE_PAREN.match(text[a:b]):
                reference_parens.append((a, b))
            elif (a, b) not in owned_paren:
                owned_paren[(a, b)] = c.id

    def inside(spans: list[tuple[int, int]], s: int, e: int) -> tuple[int, int] | None:
        return next(((a, b) for a, b in spans if a <= s and e <= b), None)

    # "(quoting X)": X is a reference, never the source of a quote.
    eligible = [c for c in by_start if inside(reference_parens, c.start, c.end) is None]

    spans = find_quotes(text)
    quotes: list[Quote] = []
    for s, e in spans:
        content = text[s:e]
        if _word_count(content) < MIN_QUOTE_WORDS_TO_CONSIDER:
            continue
        if inside(reference_parens, s, e) is not None:
            quotes.append(Quote(s, e, content, None))
            continue
        paren = inside(list(owned_paren), s, e)
        if paren is not None:
            quotes.append(
                Quote(s, e, content, owned_paren[paren], where="parenthetical", strong=True)
            )
            continue
        if _from_record(text, s, e, eligible):
            quotes.append(Quote(s, e, content, None, where="record"))
            continue
        q = _owner_by_sentence(text, s, e, content, eligible, spans)
        if q.owner is not None and _id_of_record(text, q.owner, by_start):
            q = Quote(s, e, content, None, where="record")
        quotes.append(q)
    return quotes


def _id_of_record(text: str, owner_id: str, cites: list[ExtractedCitation]) -> bool:
    """D17 item 1: an "Id." right after a record cite ("Br. App’x 23. … Id.") refers to the
    record, whatever case eyecite picked (it doesn't see record cites)."""
    idx = next((i for i, c in enumerate(cites) if c.id == owner_id), None)
    if idx is None or cites[idx].kind != "id":
        return False
    prev_end = cites[idx - 1].end if idx > 0 else 0
    return bool(_RECORD_CITE_IN.search(text, prev_end, cites[idx].start))


def _lead_in(text: str, s: int, cites: list[ExtractedCitation]) -> str:
    """The text introducing a quote: from the sentence start, or from the last citation before
    the quote in that sentence, up to the opening quotation mark."""
    start = _sentence_start(text, s)
    for c in cites:
        if start <= c.start and c.end <= s:
            start = max(start, c.end)
    return text[start:s]


def _from_record(text: str, s: int, e: int, cites: list[ExtractedCitation]) -> bool:
    """D17 item 5: the quote comes from a lower court or the record, not from a case."""
    if _RECORD_CITE.match(text, e + 1):
        return True
    return bool(_RECORD_SOURCE.search(_lead_in(text, s, cites)))


def _owner_by_sentence(
    text: str,
    s: int,
    e: int,
    content: str,
    cites: list[ExtractedCitation],
    spans: list[tuple[int, int]],
) -> Quote:
    after_mark = e + 1  # past the closing quotation mark
    terminal = content.rstrip().endswith((".", "?", "!"))
    nxt = next((c for c in cites if c.start >= after_mark), None)
    if nxt is not None:
        # D17 item 6: another quote between this one and the cite.
        between = next((a for a, _ in spans if after_mark < a < nxt.start), None)
        blocked = False
        if between is not None:
            gap1 = text[after_mark : between - 1]
            blocked = terminal or bool(_boundaries(gap1, quote_terminal=False))
        if not blocked:
            gap = text[after_mark : nxt.start]
            breaks = _boundaries(gap, quote_terminal=terminal)
            strong = between is None
            if not breaks:
                return Quote(s, e, content, nxt.id, _has_signal(gap), "sentence", strong)
            if len(breaks) == 1:
                lead = gap[breaks[0] :]
                if _has_signal(lead):
                    return Quote(s, e, content, nxt.id, True, "next_sentence", strong)
                if _name_like(lead):
                    return Quote(s, e, content, nxt.id, False, "next_sentence", strong)
    # Rule 3: the last citation before the quote in the same sentence (weak, D17 item 7).
    sentence_start = _sentence_start(text, s)
    before = [c for c in cites if sentence_start <= c.start and c.end <= s]
    if before:
        c = before[-1]
        lead = text[sentence_start : c.start]
        return Quote(s, e, content, c.id, _has_signal(lead), "before")
    return Quote(s, e, content, None)
