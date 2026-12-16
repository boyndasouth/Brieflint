"""Citation extraction (SPEC §4/§5, DECISIONS D7).

eyecite: clean_text -> get_citations -> resolve_citations, then a D7 "shape" pass that finds
volume-reporter-page case cites whose reporter series doesn't exist (eyecite drops those).

Paragraphs are cleaned one by one and joined with a blank line, so every offset maps back to a
paragraph id. Nothing here logs or stores document text.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache

from eyecite import clean_text, get_citations, resolve_citations
from eyecite.models import (
    CitationBase,
    FullCaseCitation,
    FullJournalCitation,
    FullLawCitation,
    IdCitation,
    ShortCaseCitation,
    SupraCitation,
)
from reporters_db import EDITIONS, JOURNALS, LAWS, REPORTERS, VARIATIONS_ONLY

from brieflint.models import CitationKind, Paragraph

PARAGRAPH_SEPARATOR = "\n\n"

log = logging.getLogger(__name__)


class _DropCitationText(logging.Filter):
    """eyecite's "Unknown overlap case" warning puts both citations (brief text) in its args.
    Keep the event, drop the text: we never log document text (CLAUDE.md)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if str(record.msg).startswith("Unknown overlap case"):
            record.msg = "eyecite: unknown overlap case (citation text omitted)"
            record.args = ()
        return True


logging.getLogger("eyecite.helpers").addFilter(_DropCitationText())


@dataclass(frozen=True)
class EditionRange:
    """A reporter edition's publication dates (reporters-db); end None = still publishing."""

    short_name: str
    start: datetime | None
    end: datetime | None


@dataclass
class ExtractedCitation:
    id: str
    paragraph_id: str
    # Exactly as in the paragraph's raw text (non-breaking or doubled spaces kept), so the add-in
    # can find it with Word's paragraph.search(). Use lookup_key for comparisons.
    matched_text: str
    full_text: str
    kind: CitationKind
    start: int  # offset in the joined, cleaned text (internal only)
    end: int = 0  # end of the matched span in the joined, cleaned text (internal only)
    # Start of the case name before the cite (eyecite's full span), else `start`. eyecite can
    # start it late ("Inc. v. …" for "Star Mark Mgmt., Inc. v. …"); claims.py trims the rest.
    name_start: int = -1
    resolves_to: str | None = None
    # Full case citations only:
    lookup_key: str | None = None  # normalized "925 F.3d 1339", sent to Citation Lookup
    reporter: str | None = None
    volume: str | None = None
    case_name: str | None = None
    year: int | None = None
    court: str | None = None  # eyecite court id, e.g. "ca11"
    editions: list[EditionRange] = field(default_factory=list)
    # D7: True when the reporter series is not in reporters-db at all.
    unknown_series: bool = False


# --- helpers -----------------------------------------------------------------------


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _norm_abbrev(s: str) -> str:
    """Compare reporter abbreviations ignoring whitespace and case."""
    return re.sub(r"\s+", "", s).lower()


@cache
def _known_abbreviations() -> tuple[frozenset[str], frozenset[str]]:
    """(case reporters incl. editions and variations, laws + journals incl. variations)."""
    reporters: set[str] = set(EDITIONS) | set(VARIATIONS_ONLY)
    for key, entries in REPORTERS.items():
        reporters.add(key)
        for entry in entries:
            reporters.update(entry.get("editions", {}))
            reporters.update(entry.get("variations", {}))
    other: set[str] = set()
    for db in (LAWS, JOURNALS):
        for key, entries in db.items():
            other.add(key)
            for entry in entries:
                other.update(entry.get("variations", []))
    return (
        frozenset(_norm_abbrev(r) for r in reporters),
        frozenset(_norm_abbrev(o) for o in other),
    )


def _kind(c: CitationBase) -> CitationKind | None:
    if isinstance(c, FullCaseCitation):
        return "full"
    if isinstance(c, ShortCaseCitation):
        return "short"
    if isinstance(c, IdCitation):
        return "id"
    if isinstance(c, SupraCitation):
        return "supra"
    if isinstance(c, FullLawCitation):
        return "statute"
    if isinstance(c, FullJournalCitation):
        return "other"
    # ReferenceCitation (bare case-name mentions) and UnknownCitation: not citations to check.
    return None


def _case_name(plaintiff: str | None, defendant: str | None) -> str | None:
    if plaintiff and defendant:
        return f"{_squash(plaintiff)} v. {_squash(defendant)}"
    return _squash(plaintiff or defendant or "") or None


# --- D7 shape pass ------------------------------------------------------------------

# volume, then 1-5 abbreviation words that end in a period (optionally an edition like 4th),
# then a page. Words without periods ("WL", "LEXIS", "IL App") never match.
_SHAPE = re.compile(
    r"(?<![\w.§])(?P<volume>\d{1,4})\s+"
    r"(?P<reporter>(?:[A-Z][A-Za-z']{0,9}\.\s?){1,5}(?:\d{1,2}(?:st|nd|rd|th|d)\b)?)"
    r"\s*(?P<page>\d{1,5})\b(?!\s*§)"
)
# Statutes, regulations, session laws, legislative and executive sources: never case reporters.
# D34: the Congressional Record, committee reports, documents, Attorney General and Comptroller
# General opinions, court rules and executive orders were flagged "no such reporter" before.
_NON_CASE_TOKENS = re.compile(
    r"U\.S\.C|C\.F\.R|Stat\.|Pub\.|Fed\.\s?Reg|Rev\.|L\.J\.|Code|Ann\.|Admin\.|Reg\.|Sess\.|Laws"
    r"|Cong\.|H\.R\.|S\.\s?Rep\.|Rep\.\s?No|Doc\.|Att'?y\s?Gen|Comp\.\s?Gen|Exec\.\s?Order"
    r"|Fed\.\s?R\.\s?(?:Civ|Crim|Evid|App|Bankr)",
)
_CASE_NAME_BEFORE = re.compile(r"(?:\sv\.?\s|\bIn re\b|\bEx parte\b)")
_YEAR_PAREN_AFTER = re.compile(r"^(?:,\s*[\d\-–—, n.]+)?\s*\([^()]{0,80}?\b(1[6-9]\d\d|20\d\d)\)")


def _shape_pass(
    text: str, taken: list[tuple[int, int]]
) -> list[tuple[int, int, str, str, int | None]]:
    """Find case-shaped cites with a reporter series that exists nowhere (D7).

    Returns (start, end, normalized cite, reporter, year) tuples.
    """
    reporters, non_case = _known_abbreviations()
    hits = []
    for m in _SHAPE.finditer(text):
        start, end = m.span()
        if any(s < end and start < e for s, e in taken):
            continue  # eyecite already classified this span (any citation class)
        reporter = _squash(m.group("reporter"))
        norm = _norm_abbrev(reporter)
        if norm in reporters or norm in non_case or _NON_CASE_TOKENS.search(reporter):
            continue
        before = text[max(0, start - 200) : start]
        # Only the current citation clause: cut at the last sentence/citation boundary.
        before = re.split(r";|\.\s+(?=[A-Z][a-z]+\s)", before)[-1]
        after = _YEAR_PAREN_AFTER.match(text[end : end + 120])
        if not (_CASE_NAME_BEFORE.search(" " + before) or after):
            continue  # not a case-citation shape
        year = int(after.group(1)) if after else None
        cite = f"{m.group('volume')} {reporter} {m.group('page')}"
        hits.append((start, end, cite, reporter, year))
    return hits


# D34: "cited by X, Doe v. A Corp." or "quoted in X, ...": eyecite takes "X, Doe" as the
# plaintiff. X names the citing source, not a party.
_REFERENCE_LEAD = re.compile(
    r"\b(?:cited|quoted|relied\s+(?:up)?on|discussed|followed|adopted|applied|approved)"
    r"\s+(?:by|in)\s*$",
    re.IGNORECASE,
)


def _drop_reference_lead(
    text: str, name_start: int, plaintiff: str | None
) -> tuple[str | None, int]:
    """(plaintiff, name start) without a citing source eyecite pulled into the name (D34)."""
    if not plaintiff or ", " not in plaintiff:
        return plaintiff, name_start
    if not _REFERENCE_LEAD.search(text[max(0, name_start - 40) : name_start]):
        return plaintiff, name_start
    rest = plaintiff.split(", ", 1)[1]
    at = text.find(rest, name_start)
    return rest, at if at >= 0 else name_start


_ADJACENT_NAME = re.compile(r"(?P<name>[A-Z][^;()]*?\sv\.?\s[^;()]*?)(?P<sep>,?)\s*$")
_SIGNALS = re.compile(r"^(?:See also|See, e\.g\.,|See|Cf\.|But see|Compare|E\.g\.,|Accord)\s+")
_CONTAINS_CITE = re.compile(r"\b\d+\s+[A-Z][\w.' ]{0,20}?\s+\d+\b")
# A sentence ends after a lowercase word + period ("held. Smith v. ..."), not after "Co." or "v."
_SENTENCE_END = re.compile(r"(?<=[a-z]{2}\.)\s+(?=[A-Z])")


def _adjacent_case_name(text: str, start: int, *, require_comma: bool = True) -> str | None:
    """The "X v. Y" that sits right before a cite (D10-P3), or None.

    Only the clause between the previous citation boundary (";", "(", ")") and the cite counts,
    the name must end at the cite (", " between them), and it must not contain another cite.
    """
    m = _ADJACENT_NAME.search(text[max(0, start - 250) : start])
    if not m or (require_comma and not m.group("sep")):
        return None
    name = m.group("name")
    v_at = re.search(r"\sv\.?\s", name)
    if v_at:  # drop a previous sentence that ends before the plaintiff's name
        head = _SENTENCE_END.split(name[: v_at.start()])[-1]
        name = head + name[v_at.start() :]
    name = _SIGNALS.sub("", name.strip())
    if _CONTAINS_CITE.search(name) or not re.search(r"\sv\.?\s", name):
        return None
    return _squash(name.rstrip(","))


# --- main entry point -----------------------------------------------------------------


_CLEANED_WHITESPACE = re.compile(r"[​\s]+")  # what eyecite's "all_whitespace" collapses


def _raw_spans(raw: str) -> list[tuple[int, int]]:
    """For each character of clean_text(raw, ["all_whitespace"]), its (start, end) in `raw`."""
    spans: list[tuple[int, int]] = []
    pos = 0
    for m in _CLEANED_WHITESPACE.finditer(raw):
        spans.extend((i, i + 1) for i in range(pos, m.start()))
        spans.append(m.span())  # a whitespace run became one space
        pos = m.end()
    spans.extend((i, i + 1) for i in range(pos, len(raw)))
    return spans


@dataclass
class Document:
    """The joined, cleaned text (paragraphs separated by PARAGRAPH_SEPARATOR) and its citations.

    Internal only: the text is document text, so it is never logged or stored."""

    text: str
    paragraph_starts: list[int]
    citations: list[ExtractedCitation]


def extract(paragraphs: list[Paragraph]) -> list[ExtractedCitation]:
    """Extract citations from paragraphs, in document order."""
    return extract_document(paragraphs).citations


def extract_document(paragraphs: list[Paragraph]) -> Document:
    """Extract citations and keep the joined text for quote attachment (DECISIONS D15)."""
    cleaned = [clean_text(p.text, ["all_whitespace"]) for p in paragraphs]
    # None where the cleaned text doesn't map back to the raw paragraph (e.g. eyecite's cleaner
    # changed): those cites fall back to the normalized slice, one by one, never failing the run.
    raw_spans: list[list[tuple[int, int]] | None] = []
    for p, t in zip(paragraphs, cleaned, strict=True):
        spans = _raw_spans(p.text)
        raw_spans.append(spans if len(spans) == len(t) else None)
    starts: list[int] = []
    pos = 0
    for t in cleaned:
        starts.append(pos)
        pos += len(t) + len(PARAGRAPH_SEPARATOR)
    text = PARAGRAPH_SEPARATOR.join(cleaned)

    def para_index(offset: int) -> int:
        idx = 0
        for i, s in enumerate(starts):
            if s <= offset:
                idx = i
        return idx

    def clip(a: int, b: int, pi: int) -> str:
        lo = starts[pi]
        hi = lo + len(cleaned[pi])
        return text[max(a, lo) : min(b, hi)]

    def raw_clip(a: int, b: int, pi: int) -> str:
        """The raw paragraph text behind cleaned offsets [a, b) (joined-text coordinates).

        Falls back to the normalized slice for this cite only if the mapping fails; the add-in
        then shows "Couldn't find this citation in the document" if Word's search misses it."""
        normalized = clip(a, b, pi)
        spans = raw_spans[pi]
        lo = starts[pi]
        ra, rb = max(a, lo) - lo, min(b, lo + len(cleaned[pi])) - lo
        raw = None
        if spans is not None and 0 <= ra < rb <= len(spans):
            raw = paragraphs[pi].text[spans[ra][0] : spans[rb - 1][1]]
        if raw is None or _CLEANED_WHITESPACE.sub(" ", raw) != normalized:
            log.warning(
                "matched_text: raw-slice mapping failed in paragraph %s; using normalized text",
                paragraphs[pi].id,
            )
            return normalized
        return raw

    citations = get_citations(text)
    resolutions = resolve_citations(citations)
    owner: dict[int, CitationBase] = {}  # id(citation) -> the full citation it resolves to
    for resource, cites in resolutions.items():
        full = getattr(resource, "citation", None)
        for c in cites:
            if full is not None:
                owner[id(c)] = full

    found: list[tuple[int, CitationBase | None, ExtractedCitation]] = []
    taken: list[tuple[int, int]] = []
    for c in citations:
        taken.append(c.span())
        kind = _kind(c)
        if kind is None:
            continue
        s, e = c.span()
        pi = para_index(s)
        fs, fe = c.full_span() if hasattr(c, "full_span") else (s, e)
        ex = ExtractedCitation(
            id="",
            paragraph_id=paragraphs[pi].id,
            matched_text=raw_clip(s, e, pi),
            full_text=_squash(clip(fs, fe, pi)),
            kind=kind,
            start=s,
            end=e,
            name_start=min(fs, s),
        )
        if isinstance(c, FullCaseCitation):
            meta = c.metadata
            ex.lookup_key = c.corrected_citation()
            ex.reporter = c.corrected_reporter()
            ex.volume = c.groups.get("volume")
            plaintiff, name_at = _drop_reference_lead(text, fs, meta.plaintiff)
            if name_at != fs:
                ex.full_text = _squash(clip(name_at, fe, pi))
                ex.name_start = min(name_at, s)
            ex.case_name = _case_name(plaintiff, meta.defendant)
            if not ex.case_name or " v. " not in ex.case_name:
                # D10-P3: eyecite sometimes takes a neighbour's party in string cites.
                ex.case_name = _adjacent_case_name(text, s) or ex.case_name
            # Prefer the year in the parenthetical right after this cite: in string cites eyecite
            # can attach a neighbouring cite's year (seen in LePhantomCite aux_train).
            # D10-P6: only the year in this cite's own parenthetical counts. In string cites
            # eyecite can attach a neighbouring cite's year (seen in LePhantomCite aux_train).
            paren = _YEAR_PAREN_AFTER.match(text[e : e + 120])
            ex.year = int(paren.group(1)) if paren else None
            ex.court = meta.court
            ex.editions = [
                EditionRange(ed.short_name, ed.start, ed.end) for ed in (c.all_editions or [])
            ]
        found.append((s, c, ex))

    for s, e, cite, reporter, year in _shape_pass(text, taken):
        pi = para_index(s)
        name = _adjacent_case_name(text, s, require_comma=False)
        ex = ExtractedCitation(
            id="",
            paragraph_id=paragraphs[pi].id,
            matched_text=raw_clip(s, e, pi),
            full_text=_squash(f"{name}, {cite}" if name else cite),
            kind="full",
            start=s,
            end=e,
            name_start=s,
            reporter=reporter,
            volume=cite.split(" ", 1)[0],
            case_name=name,
            year=year,
            unknown_series=True,
        )
        found.append((s, None, ex))

    found.sort(key=lambda t: t[0])
    ids: dict[int, str] = {}
    for n, (_, c, ex) in enumerate(found, start=1):
        ex.id = f"c{n}"
        if c is not None:
            ids[id(c)] = ex.id
    for _, c, ex in found:
        if c is None or ex.kind not in ("short", "id", "supra"):
            continue
        full = owner.get(id(c))
        ex.resolves_to = ids.get(id(full)) if full is not None else None
    _id_skips_reference_parentheticals(text, [ex for _, _, ex in found])
    return Document(text, starts, [ex for _, _, ex in found])


_REFERENCE_OPEN = re.compile(r"\(\s*(?:quoting|citing|cited\s+in|quoted\s+in)\b", re.IGNORECASE)


def _in_reference_parenthetical(text: str, start: int) -> bool:
    """True if `start` is inside a "(quoting ...)" / "(citing ...)" parenthetical."""
    lo = text.rfind(PARAGRAPH_SEPARATOR, 0, start)
    depth = 0
    for i in range(start - 1, max(lo, start - 2000, -1), -1):
        ch = text[i]
        if ch == ")":
            depth += 1
        elif ch == "(":
            if depth == 0:
                if _REFERENCE_OPEN.match(text, i):
                    return True
            else:
                depth -= 1
    return False


def _id_skips_reference_parentheticals(text: str, cites: list[ExtractedCitation]) -> None:
    """D17: "Id." refers to the last authority cited outside a "(quoting X)" / "(citing X)"
    parenthetical (Bluebook R. 4.1); eyecite resolves it to X. Cites are in document order."""
    last: ExtractedCitation | None = None  # last cite outside reference parentheticals
    prev_in_reference = False  # the cite just before was inside one
    for ex in cites:
        in_reference = _in_reference_parenthetical(text, ex.start)
        if ex.kind == "id" and prev_in_reference and not in_reference and last is not None:
            # Only when eyecite's antecedent is the parenthetical's cite; otherwise keep its answer.
            target = last.id if last.kind == "full" else last.resolves_to
            ex.resolves_to = target if last.kind in ("full", "short", "id", "supra") else None
        prev_in_reference = in_reference
        if not in_reference:
            last = ex


def paragraphs_from_text(text: str) -> list[Paragraph]:
    """Split plain text on blank lines into paragraphs p1..pn (CLI input)."""
    blocks = [b for b in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if b.strip()]
    return [Paragraph(id=f"p{i}", text=b) for i, b in enumerate(blocks, start=1)]
