"""What each case cite is cited for: the claim C4 checks (DECISIONS D20) and its signal (D21).

Works on the joined, cleaned document text from `extract.extract_document`. Claim text is
document text: it is returned in the response only, never logged or stored.

Rules (D20):
1. An explanatory parenthetical ("(holding that …)", "(“…”)") is the claim, lead-in verb removed.
   Strong.
2. A citation sentence (only signals, case names and cites) supports the sentence before it.
   Strong if it holds one case cite; a string cite (several) is weak for each.
3. A cite at the end of a sentence supports the text before it in that sentence (signal, case
   name and earlier cites removed). Strong if it is the only case cite in the sentence. Over
   MAX_CLAIM_WORDS words, only the last clause is kept, and ownership is weak.
4. Id. / short / supra: the same rules on their own sentence; weak if the full cite is in another
   paragraph (D17). An Id. that refers back to a record cite ("App. 6. … See id.", D17 item 1)
   cites the record, not a case: no claim, no C4 (skip "record").
5. A citation sentence whose last cite is followed by more text before the next sentence break
   ("See Reed, … (observing …) The district court erred …. Johnson, …") ends there: that text,
   not an earlier sentence, is what the next citation sentence supports.
D27: a parenthetical is a claim only if it states a proposition: a quotation, a lead verb in
PROPOSITION_VERBS (with or without "that"), or any "-ing that" lead-in. Any other lead verb names
a topic or a disposition ("contrasting the two …", "affirming summary judgment …"): no claim,
and C4 reads "Couldn't tell what statement this citation supports." Unless a proposition verb
follows later ("(reversing X and holding that Y)"): then Y is the claim. D27 amendment: a
DISPOSITION_VERBS lead verb followed by a REASON_CONNECTORS word ("(denying certification where
…)") is a claim, the whole parenthetical with its verb.
D28: a docket number ("(91-1003)", "No. 91-1003") is part of a case name, and text before a cite
that is a signal plus a case name eyecite cut short ("See United States v. Jerome Susskind
(91-1003) James Rumler …") is a citation sentence, with the leading signal.
Signals (D21): plain (none, e.g., See, See also, Accord), weak (Cf., See generally, Compare) cap
C4 at a warning, contrary (But see, But cf., Contra) means C4 doesn't run. In a string cite a
signal carries over to the following cites until another signal replaces it (Bluebook R. 1.2).
A cite inside "(quoting X)" / "(citing X)" has no claim.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from brieflint.extract import PARAGRAPH_SEPARATOR, ExtractedCitation, _in_reference_parenthetical
from brieflint.quote_spans import (
    _BOUNDARY,
    _REFERENCE_PAREN,
    _id_of_record,
    _sentence_start,
    parentheticals,
)

MAX_CLAIM_WORDS = 50
MIN_CLAIM_WORDS = 3

SignalClass = Literal["plain", "weak", "contrary"]
Where = Literal["parenthetical", "previous_sentence", "sentence", "clause"]
Skip = Literal["reference", "contrary", "no_claim", "record"]

_SIGNAL_WORDS = (
    r"see,?\s+e\.g\.,?|see\s+also|see\s+generally|see|cf\.|but\s+see|but\s+cf\.|contra(?!\s+costa)"
    r"|compare|accord|e\.g\.,?"
)
_SIGNAL_AT_END = re.compile(r"(?:^|(?<=[\s;,(]))(?P<s>" + _SIGNAL_WORDS + r")\s*,?\s*$", re.I)
_SIGNAL_AT_START = re.compile(r"^\s*(?P<s>" + _SIGNAL_WORDS + r")\s*,?\s*", re.I)
_SIGNAL_HERE = re.compile(r"(?:" + _SIGNAL_WORDS + r")\s*,?\s+", re.I)  # for match(pos=…)
_EXPLANATORY = re.compile(r"^\(\s*(?:(?P<verb>[a-z]+ing)\b(?P<that>\s+that\b)?\s*|(?=[“\"]))")
# D27: lead verbs that state what the case says (a proposition) ...
PROPOSITION_VERBS = frozenset(
    {
        "holding", "finding", "stating", "noting", "explaining", "concluding", "recognizing",
        "observing", "ruling", "reasoning", "emphasizing", "acknowledging", "determining",
        "establishing", "indicating", "suggesting", "clarifying", "reiterating", "confirming",
        "announcing", "declaring", "instructing", "opining", "deciding", "stressing",
        "underscoring", "articulating", "explicating",
    }
)  # fmt: skip
_LATER_PROPOSITION = re.compile(
    r"[,;]?\s+(?:and|but|while)\s+(?P<verb>[a-z]+ing)\b(?:\s+that\b)?\s*"
)
# ... and lead verbs that name a topic or what the court did. Unlisted verbs count as these; the
# list documents the ones seen in aux_train and the usual ones (tests keep the two disjoint).
TOPIC_VERBS = frozenset(
    {
        "contrasting", "affirming", "reversing", "discussing", "applying", "vacating",
        "rejecting", "denying", "granting", "upholding", "remanding", "striking",
        "distinguishing", "defining", "refusing", "declining", "admitting", "assessing",
        "inquiring", "expressing", "advising", "providing", "taking", "collecting", "comparing",
        "addressing", "considering", "analyzing", "describing", "construing", "interpreting",
        "reviewing", "dismissing", "enforcing", "allowing", "permitting", "awarding",
        "sustaining", "overruling", "certifying", "examining", "evaluating", "requiring",
        "standing", "preterminating", "invalidating", "adopting", "ordering", "affording",
        "answering", "reassigning", "using", "overturning", "skipping", "reaffirming", "making",
        "criticizing", "endorsing", "asking", "excluding", "approving", "reinstating",
        "modifying", "setting",
    }
)  # fmt: skip
# D27 amendment: a disposition verb (what the court did) is a claim when a reason or condition
# follows: "(denying certification where there was no evidence …)". The claim is the whole
# parenthetical, verb included. Pure topic verbs (contrasting, discussing, …) stay no claim.
DISPOSITION_VERBS = frozenset(
    {
        "affirming", "reversing", "denying", "granting", "vacating", "rejecting", "upholding",
        "dismissing", "refusing", "declining", "remanding", "striking", "sustaining",
        "overruling", "overturning", "invalidating", "reinstating", "modifying", "setting",
        "enforcing", "awarding", "excluding", "ordering",
    }
)  # fmt: skip
REASON_CONNECTORS = (
    "where", "because", "when", "since", "on the ground that", "on the grounds that",
    "finding", "holding", "concluding",
)  # fmt: skip
_REASON = re.compile(
    r"\b(?:" + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in REASON_CONNECTORS) + r")\b"
)
# A word that can be part of a case name eyecite cut short ("Star Mark Mgmt.,", "Cooter &"),
# including a docket number in it ("Susskind (91-1003)", "No. 91-1003", D28).
_NAME_TOKEN = re.compile(r"^(?:[A-Z][\w.'’&-]*,?|&|of|the|and|ex|rel\.|v\.|\(\d+-\d+\),?)$")
_DOCKET = re.compile(r"^\d+-\d+,?$")  # a name word only after "No." / "Nos." (not "374-75")
# D28: a lead that starts with a signal and names a case ("See United States v. Jerome Susskind
# (91-1003) James Rumler …") is a citation sentence whose case name eyecite cut short.
_SIGNAL_LED_NAME = re.compile(r"^\s*(?:" + _SIGNAL_WORDS + r")\s*,?\s+\S.*\sv\.\s", re.I | re.S)
_TRAILING_JUNK = re.compile(r"[\s,;:(]+$")
_TRAILING_LINK = re.compile(r"\s+(?:in|by|under|from|with|per)$", re.I)
# Text after a cite that starts a new sentence (rule 5): closing marks, an optional footnote
# number, then a capital or an opening quote. Not ", rev'd …", "aff'd sub nom." or "(…)".
_NEW_SENTENCE = re.compile(r"[\s.)\]”\"’]*\s(?:\d{1,3}\s+)?(?=[A-Z“\"])")


@dataclass(frozen=True)
class Claim:
    cite_id: str
    text: str  # "" when skipped
    strong: bool
    signal: SignalClass
    signal_text: str  # as written, e.g. "See also" ("" if none)
    where: Where | None
    skip: Skip | None = None


def signal_class(signal: str) -> SignalClass:
    s = re.sub(r"[\s,]+", " ", signal.lower()).strip()
    if s.startswith(("but see", "but cf", "contra")):
        return "contrary"
    if s.startswith(("cf", "see generally", "compare")):
        return "weak"
    return "plain"


def _name_start(text: str, c: ExtractedCitation) -> int:
    """Where the case name starts. eyecite counts "Compare"/"Contra" as part of the plaintiff's
    name, so a signal at the start of its name span is skipped."""
    ns = c.name_start if 0 <= c.name_start <= c.start else c.start
    m = _SIGNAL_HERE.match(text, ns, c.start)
    return m.end() if m and m.end() < c.start else ns


def _sentence_of(text: str, c: ExtractedCitation) -> int:
    """Start of the sentence a cite is in. One past the name start, so a sentence break right
    before the name is seen (the boundary pattern looks ahead at the next character)."""
    return _sentence_start(text, min(len(text), _name_start(text, c) + 1))


_CASE_KINDS = ("full", "short", "id", "supra")


def _cite_end(text: str, c: ExtractedCitation) -> int:
    """End of the cite with its pin cite and parentheticals."""
    groups = parentheticals(text, c)
    return groups[-1][1] if groups else c.end


def _trim_name_tail(s: str) -> str:
    """Drop case-name words eyecite left before its name start, stopping at a signal."""
    words = s.rstrip().split(" ")
    while words:
        if _DOCKET.match(words[-1]) and len(words) > 1 and words[-2] in ("No.", "Nos."):
            words.pop()
        elif not _NAME_TOKEN.match(words[-1]) or _SIGNAL_AT_START.match(words[-1]):
            break
        words.pop()
    return " ".join(words)


def _strip_signal(s: str) -> tuple[str, str]:
    """(text without a trailing signal, the signal)."""
    m = _SIGNAL_AT_END.search(s)
    if not m:
        return s, ""
    return s[: m.start()], m.group("s").strip().rstrip(",")


def _clean(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    s = _TRAILING_JUNK.sub("", s)
    return _TRAILING_LINK.sub("", s).strip()


def _sentence_end(text: str, start: int) -> int:
    para_end = text.find(PARAGRAPH_SEPARATOR, start)
    para_end = len(text) if para_end < 0 else para_end
    m = _BOUNDARY.search(text, start, para_end)
    return m.start() + 1 if m else para_end


def _explanatory(text: str, c: ExtractedCitation) -> tuple[str, bool] | None:
    """(text, states a proposition) of the cite's explanatory parenthetical (D20 rule 1, D27)."""
    for a, b in parentheticals(text, c):
        chunk = text[a:b]
        if _REFERENCE_PAREN.match(chunk):
            continue
        m = _EXPLANATORY.match(chunk)
        if m:
            verb = m.group("verb")
            states = verb is None or verb in PROPOSITION_VERBS or m.group("that") is not None
            if not states:
                # "(reversing X and holding that Y)": the proposition is Y.
                later = _LATER_PROPOSITION.search(chunk, m.end())
                if later and later.group("verb") in PROPOSITION_VERBS:
                    return chunk[later.end() : -1].strip(), True
                # D27 amendment: a disposition with its reason is the claim, verb included.
                if verb in DISPOSITION_VERBS and _REASON.search(chunk, m.end()):
                    return chunk[1:-1].strip(), True
            return chunk[m.end() : -1].strip(), states
    return None


def _last_clause(s: str) -> str:
    parts = re.split(r"[;:]\s+|,\s+(?=(?:and|but|because|so|which|while)\b)", s)
    return parts[-1].strip()


def extract_claims(text: str, cites: list[ExtractedCitation]) -> dict[str, Claim]:
    """A Claim for every case cite (full, short, Id., supra), keyed by citation id."""
    by_id = {c.id: c for c in cites}
    case = [c for c in sorted(cites, key=lambda c: c.start) if c.kind in _CASE_KINDS]
    out: dict[str, Claim] = {}
    reference = {c.id for c in case if _in_reference_parenthetical(text, c.start)}
    by_start = sorted(cites, key=lambda c: c.start)
    record = {c.id for c in case if c.id not in reference and _id_of_record(text, c.id, by_start)}
    main = [c for c in case if c.id not in reference and c.id not in record]
    # Group the cites by sentence.
    sentences: dict[int, list[ExtractedCitation]] = {}
    prev: ExtractedCitation | None = None
    key = 0
    for c in main:
        # A cite after ";" continues the previous one's string cite, even if an abbreviation in a
        # case name ("Atl.", "Cent.") looked like a sentence break.
        chained = prev is not None and re.match(r"\s*;", text[_cite_end(text, prev) : c.start])
        if not chained:
            key = _sentence_of(text, c)
        sentences.setdefault(key, []).append(c)
        prev = c

    for c in case:
        if c.id in reference:
            out[c.id] = Claim(c.id, "", False, "plain", "", None, "reference")
        elif c.id in record:
            out[c.id] = Claim(c.id, "", False, "plain", "", None, "record")

    for s_start, group in sentences.items():
        # Each cite's own signal (text between the previous cite's end and its name), carried
        # forward through the string cite.
        pos = s_start
        carried = ""
        signals: list[str] = []
        leads: list[str] = []
        for c in group:
            segment = text[pos : _name_start(text, c)]
            trimmed = _trim_name_tail(segment)
            if _SIGNAL_LED_NAME.match(trimmed):
                # D28: a signal and a case name eyecite cut short; no claim text in it.
                lead, own = "", _SIGNAL_AT_START.match(trimmed).group("s").strip().rstrip(",")
            else:
                lead, own = _strip_signal(trimmed)
            if own:
                carried = own
            signals.append(carried)
            leads.append(lead)
            pos = _cite_end(text, c)
        first_lead = _clean(leads[0])
        citation_sentence = not re.sub(r"[\s;,.]+", "", first_lead)
        n_case = len(group)
        for i, c in enumerate(group):
            sig = signals[i]
            cls = signal_class(sig) if sig else "plain"
            far = c.kind in ("id", "short", "supra") and (
                (full := by_id.get(c.resolves_to or "")) is None
                or full.paragraph_id != c.paragraph_id
            )
            if cls == "contrary":
                out[c.id] = Claim(c.id, "", False, cls, sig, None, "contrary")
                continue
            paren = _explanatory(text, c)
            if paren and not paren[1]:  # D27: a topic, not a proposition
                out[c.id] = Claim(c.id, "", False, cls, sig, "parenthetical", "no_claim")
                continue
            if paren and len(paren[0].split()) >= MIN_CLAIM_WORDS:
                out[c.id] = Claim(c.id, paren[0], not far, cls, sig, "parenthetical")
                continue
            if citation_sentence:
                claim, where = _previous_sentence(text, s_start, cites), "previous_sentence"
                strong = n_case == 1
            else:
                claim = _clean(leads[0])
                where = "sentence"
                strong = n_case == 1
                if len(claim.split()) > MAX_CLAIM_WORDS:
                    claim, where, strong = _clean(_last_clause(claim)), "clause", False
            if len(claim.split()) < MIN_CLAIM_WORDS:
                out[c.id] = Claim(c.id, "", False, cls, sig, None, "no_claim")
                continue
            out[c.id] = Claim(c.id, claim, strong and not far, cls, sig, where)
    return out


def _previous_sentence(text: str, s_start: int, cites: list[ExtractedCitation]) -> str:
    """The sentence before a citation sentence, skipping earlier citation sentences.

    Cites inside it (e.g. a cite at its end) are removed with their parentheticals."""
    end = s_start
    for _ in range(4):
        if end <= 0:
            return ""
        prev_start = _sentence_start(text, max(0, end - 1))
        if prev_start == end:
            # Paragraph start: the sentence before is the last one of the previous paragraph.
            if text[max(0, end - len(PARAGRAPH_SEPARATOR)) : end] != PARAGRAPH_SEPARATOR:
                return ""
            end -= len(PARAGRAPH_SEPARATOR)
            prev_start = _sentence_start(text, max(0, end - 1))
        sentence = text[prev_start:end]
        # Only case cites end the claim; a statute cite inside the sentence stays as text.
        inside = [c for c in cites if c.kind in _CASE_KINDS and prev_start <= c.start < end]
        lead = (
            _strip_signal(_trim_name_tail(text[prev_start : _name_start(text, inside[0])]))[0]
            if (inside)
            else sentence
        )
        if inside and (not re.sub(r"[\s;,.]+", "", lead) or _SIGNAL_LED_NAME.match(lead)):
            # A citation sentence too. Text after its last cite (rule 5) is the claim; else keep
            # going back.
            raw = text[_cite_end(text, inside[-1]) : end]
            start = _NEW_SENTENCE.match(raw)
            tail = _clean(raw[start.end() :]) if start else ""
            if len(re.findall(r"[^\W\d_]{2,}", tail)) >= MIN_CLAIM_WORDS:
                return tail
            end = prev_start
            continue
        if inside:
            return _clean(lead)
        return _clean(sentence)
    return ""
