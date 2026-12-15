"""Opinion passages and BM25 retrieval for C4 (DECISIONS D23).

Passages are spans of the D13-cleaned opinion text (star pages and footnote markers already
removed), so a passage's text is the opinion's own words and `evidence.py` can verify it against
that text. Paragraphs under MIN_WORDS are merged with the next one; paragraphs over MAX_WORDS
are split into windows of WINDOW words with OVERLAP words shared. Footnote bodies come out of the
cleanup as their own paragraphs, so they become their own passages.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache

import bm25s
import Stemmer

from brieflint.opinion_text import COMBINED, OpinionText

MIN_WORDS = 40
MAX_WORDS = 200
WINDOW = 150
OVERLAP = 30
TOP_K = 5


@dataclass(frozen=True)
class Passage:
    id: str  # "P1".."Pk" once retrieved; "<opinion_id>:<n>" before
    text: str
    opinion_id: int
    opinion_type: str
    opinion_author: str
    score: float = 0.0


def _words(text: str) -> list[re.Match[str]]:
    return list(re.finditer(r"\S+", text))


def _windows(text: str) -> list[str]:
    words = _words(text)
    if len(words) <= MAX_WORDS:
        return [text]
    out: list[str] = []
    step = WINDOW - OVERLAP
    for start in range(0, len(words), step):
        chunk = words[start : start + WINDOW]
        out.append(text[chunk[0].start() : chunk[-1].end()])
        if start + WINDOW >= len(words):
            break
    return out


def split_opinion(op: OpinionText) -> list[Passage]:
    """Passages of one opinion, in order. Every passage text is a substring of `op.text`."""
    paras = [p.strip() for p in op.text.split("\n") if p.strip()]
    merged: list[str] = []
    buf: list[str] = []
    for p in paras:
        buf.append(p)
        if sum(len(x.split()) for x in buf) >= MIN_WORDS:
            merged.append("\n".join(buf))
            buf = []
    if buf:
        if merged and sum(len(x.split()) for x in buf) < MIN_WORDS:
            merged[-1] = merged[-1] + "\n" + "\n".join(buf)
        else:
            merged.append("\n".join(buf))
    out: list[Passage] = []
    for m in merged:
        for w in _windows(m):
            out.append(
                Passage(f"{op.opinion_id}:{len(out)}", w, op.opinion_id, op.label, op.author)
            )
    return out


def split_case(opinions: list[OpinionText]) -> list[Passage]:
    """Passages of every opinion of a case. A "combined" opinion is skipped when the case also has
    separately typed opinions (it repeats them, D13)."""

    typed = [o for o in opinions if o.type != COMBINED]
    use = typed if typed else opinions
    return [p for o in use for p in split_opinion(o)]


@cache
def _stemmer() -> Stemmer.Stemmer:
    return Stemmer.Stemmer("english")


def _tokenize(texts: list[str]) -> bm25s.tokenization.Tokenized:
    return bm25s.tokenize(texts, stopwords="en", stemmer=_stemmer(), show_progress=False)


def retrieve(claim: str, passages: list[Passage], k: int = TOP_K) -> list[Passage]:
    """Top-k passages by BM25, relabelled P1..Pk in rank order. Fewer if the case is short."""
    if not passages or not claim.strip():
        return []
    k = min(k, len(passages))
    retriever = bm25s.BM25()
    retriever.index(_tokenize([p.text for p in passages]), show_progress=False)
    query = _query_tokens(claim, retriever)
    if not query:
        return []  # no claim word occurs in the opinion
    docs, scores = retriever.retrieve([query], k=k, show_progress=False, n_threads=1)
    out: list[Passage] = []
    hits = [(int(i), float(s)) for i, s in zip(docs[0], scores[0], strict=True) if s > 0]
    for rank, (idx, score) in enumerate(hits, start=1):
        p = passages[idx]
        out.append(
            Passage(f"P{rank}", p.text, p.opinion_id, p.opinion_type, p.opinion_author, score)
        )
    return out


def _query_tokens(claim: str, retriever: bm25s.BM25) -> list[str]:
    """The claim's stemmed tokens that occur in the indexed passages."""
    tok = bm25s.tokenize([claim], stopwords="en", stemmer=_stemmer(), show_progress=False)
    inv = {v: k for k, v in tok.vocab.items()}
    return [inv[i] for i in tok.ids[0] if inv[i] in retriever.vocab_dict]
