"""Opinion text from CourtListener /opinions/ rows (DECISIONS D13).

- Pick the text field in the order the v4 docs recommend (html_with_citations first).
- Strip markup, star-page markers (`<span class="star-pagination">*373</span>`,
  `<page-number>*106</page-number>`) and footnote markers (`<footnotemark>`, `<sup>`,
  `<a class="footnote">`). Footnote bodies are kept: briefs quote footnotes too.
- Order a case's opinions for quote matching: separately typed majority opinions, then
  concurrences and dissents, then a "combined" opinion (which can contain all of them).

The cleaned text is the source text that `evidence.py` verifies snippets against. Opinion text is
public court data, so it may be cached.
"""

from __future__ import annotations

import html
import logging
import os
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Literal

from brieflint.cache import Cache
from brieflint.courtlistener import TEXT_FIELDS, CourtListener, CourtListenerError
from brieflint.ratelimit import BudgetExhausted

log = logging.getLogger(__name__)

# D13: at most this many opinion requests per check (CL_MAX_OPINION_FETCHES_PER_CHECK).
DEFAULT_MAX_FETCHES_PER_CHECK = 10

# CourtListener's opinion `type` choices (OPTIONS /opinions/, 2026-12-15). "015unamimous" is
# CourtListener's own spelling.
COMBINED = "010combined"
TYPED_MAJORITY = (
    "015unamimous",
    "020lead",
    "025plurality",
    "050addendum",
    "060remittitur",
    "070rehearing",
    "080onthemerits",
    "090onmotiontostrike",
    "100trialcourt",
)
CONCURRENCE = ("030concurrence", "035concurrenceinpart")
DISSENT = ("040dissent",)

TYPE_LABEL = {
    "010combined": "combined",
    "015unamimous": "unanimous",
    "020lead": "lead",
    "025plurality": "plurality",
    "030concurrence": "concurrence",
    "035concurrenceinpart": "concurrence",
    "040dissent": "dissent",
    "050addendum": "addendum",
    "060remittitur": "remittitur",
    "070rehearing": "rehearing",
    "080onthemerits": "on the merits",
    "090onmotiontostrike": "on motion to strike",
    "100trialcourt": "trial court",
}

_BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "br",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "center",
        "li",
        "tr",
        "footnote",
        "opinion",
        "author",
        "pre",
        "section",
        "table",
    }
)
_STAR_PLAIN = re.compile(r"(?<!\S)\[?\*+\d{1,5}\]?(?!\S)")


@dataclass(frozen=True)
class OpinionText:
    opinion_id: int
    cluster_id: int
    type: str  # CourtListener code, e.g. "020lead"
    author: str
    source_field: str
    text: str  # cleaned text: the source evidence is verified against

    @property
    def role(self) -> str:
        """ "majority", "concurrence" or "dissent"."""
        if self.type in CONCURRENCE:
            return "concurrence"
        if self.type in DISSENT:
            return "dissent"
        return "majority"

    @property
    def label(self) -> str:
        return TYPE_LABEL.get(self.type, "opinion")


class _TextExtractor(HTMLParser):
    """Collects text, dropping star-page and footnote markers (and their contents)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_tag: str | None = None
        self._skip_depth = 0

    @staticmethod
    def _is_marker(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        if tag in ("page-number", "footnotemark", "sup"):
            return True
        classes = " ".join(v or "" for k, v in attrs if k == "class").split()
        if tag == "span" and "star-pagination" in classes:
            return True
        # Footnote references and back-links (<a class="footnote" href="#fn1">1</a>).
        return tag == "a" and "footnote" in classes

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_depth += 1
            return
        if self._is_marker(tag, attrs):
            self._skip_tag, self._skip_depth = tag, 1
            return
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip_tag is None and tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_depth -= 1
                if self._skip_depth == 0:
                    self._skip_tag = None
            return
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_tag is None:
            self.parts.append(re.sub(r"\s+", " ", data))


def _fix_c1(text: str) -> str:
    """C1 control characters are Windows-1252 bytes decoded as Latin-1 (e.g. \x97 for an em
    dash, seen in Cooter & Gell's lawbox text). One character in, one character out."""

    def repl(m: re.Match[str]) -> str:
        try:
            return bytes([ord(m.group())]).decode("cp1252")
        except UnicodeDecodeError:
            return " "

    return re.sub(r"[\x80-\x9f]", repl, text)


def _tidy(text: str) -> str:
    text = _fix_c1(text)
    text = re.sub(r"[ \t\r\f\v ]+", " ", text)
    text = re.sub(r" ?\n[\n ]*", "\n", text)
    return text.strip()


def clean_markup(raw: str) -> str:
    parser = _TextExtractor()
    parser.feed(raw)
    parser.close()
    return _tidy("".join(parser.parts))


def clean_plain(raw: str) -> str:
    text = _STAR_PLAIN.sub(" ", _fix_c1(html.unescape(raw)))
    text = re.sub(r"[ \t\r\f\v ]+", " ", text)
    return text.strip()


def choose_text(row: dict[str, Any]) -> tuple[str, str] | None:
    """(field, raw text) of the first non-empty text field, in D13 order."""
    for name in TEXT_FIELDS:
        value = row.get(name)
        if isinstance(value, str) and value.strip():
            return name, value
    return None


def slim_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """What we cache per opinion: identity, type, author and the one text field we use."""
    chosen = choose_text(row)
    if chosen is None:
        return None
    field, raw = chosen
    return {
        "id": row.get("id"),
        "type": row.get("type") or "",
        "author_str": row.get("author_str") or "",
        "per_curiam": bool(row.get("per_curiam")),
        "field": field,
        "raw": raw,
    }


def from_slim(cluster_id: int, row: dict[str, Any]) -> OpinionText | None:
    raw, field = row.get("raw") or "", row.get("field") or ""
    text = clean_plain(raw) if field == "plain_text" else clean_markup(raw)
    if not text:
        return None
    author = row.get("author_str") or ("Per curiam" if row.get("per_curiam") else "")
    return OpinionText(
        opinion_id=int(row.get("id") or 0),
        cluster_id=cluster_id,
        type=row.get("type") or "",
        author=author,
        source_field=field,
        text=text,
    )


def ordered(opinions: list[OpinionText]) -> list[OpinionText]:
    """Matching order (D13): typed majority, then concurrences/dissents, then combined.

    A "combined" opinion is searched first only when the case has no separately typed majority
    opinion; otherwise it duplicates the separate ones and would hide which one matched.
    """
    typed = [o for o in opinions if o.type in TYPED_MAJORITY]
    minority = [o for o in opinions if o.role != "majority"]
    combined = [o for o in opinions if o.type not in TYPED_MAJORITY and o.role == "majority"]
    if typed:
        return typed + minority + combined
    return combined + minority


# --- loading (cache -> one request per case, D13) -------------------------------------------

LoadStatus = Literal["ok", "no_text", "budget", "cap", "error", "not_configured"]


@dataclass
class OpinionLoad:
    status: LoadStatus
    opinions: list[OpinionText] = field(default_factory=list)  # in matching order
    from_cache: bool = False


@dataclass
class LoadStats:
    requests: int = 0  # GET /opinions/ calls made for this check
    cache_hits: int = 0
    over_cap: int = 0  # cases not fetched because the per-check cap was reached


def max_fetches_from_env() -> int:
    raw = os.environ.get("CL_MAX_OPINION_FETCHES_PER_CHECK", "").strip()
    return int(raw) if raw else DEFAULT_MAX_FETCHES_PER_CHECK


def _build(cluster_id: int, slim: list[dict[str, Any]]) -> list[OpinionText]:
    built = [from_slim(cluster_id, r) for r in slim]
    return ordered([o for o in built if o is not None])


async def load_opinions(
    cluster_ids: list[int],
    *,
    cl: CourtListener | None,
    cache: Cache,
    max_fetches: int,
) -> tuple[dict[int, OpinionLoad], LoadStats]:
    """Opinion text for each case, in the given (document) order.

    Cached cases cost nothing. Each uncached case costs one request, until `max_fetches` is
    reached ("cap") or the CourtListener budget runs out ("budget"); the rest are not fetched.
    """
    unique = list(dict.fromkeys(cluster_ids))
    stats = LoadStats()
    cached = await cache.get_opinions(unique)
    out: dict[int, OpinionLoad] = {}
    budget_gone = False
    for cid in unique:
        if cid in cached:
            stats.cache_hits += 1
            opinions = _build(cid, cached[cid])
            out[cid] = OpinionLoad("ok" if opinions else "no_text", opinions, from_cache=True)
            continue
        if cl is None:
            out[cid] = OpinionLoad("not_configured")
            continue
        if budget_gone:
            out[cid] = OpinionLoad("budget")
            continue
        if stats.requests >= max_fetches:
            stats.over_cap += 1
            out[cid] = OpinionLoad("cap")
            continue
        stats.requests += 1
        try:
            rows = await cl.fetch_opinions(cid)
        except BudgetExhausted:  # refused before sending: not a request
            stats.requests -= 1
            budget_gone = True
            out[cid] = OpinionLoad("budget")
            continue
        except CourtListenerError:
            out[cid] = OpinionLoad("error")
            continue
        slim = [s for s in (slim_row(r) for r in rows) if s is not None]
        await cache.put_opinions(cid, slim)
        opinions = _build(cid, slim)
        out[cid] = OpinionLoad("ok" if opinions else "no_text", opinions)
    log.info(
        "opinions: %d cases, %d requests, %d cache hits, %d over cap",
        len(unique),
        stats.requests,
        stats.cache_hits,
        stats.over_cap,
    )
    return out, stats
