"""C2 metadata (SPEC §5): compare the brief's case name, year and court to the resolved cluster.

Name: token-set similarity (rapidfuzz) after normalizing "v.", corporate suffixes and common
abbreviations. < 0.5 -> likely a different case at a real cite; 0.5-0.8 -> partial match.
Court is compared only when the CourtListener record carries a court id.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from brieflint.evidence import make_evidence, record_text
from brieflint.existence import cluster_url
from brieflint.extract import ExtractedCitation
from brieflint.models import Finding
from brieflint.outcome import CheckOutcome, Signal

NAME_MISMATCH_BELOW = 0.5
NAME_OK_FROM = 0.8

_DROP = frozenset(
    {
        *("v", "vs", "versus", "the", "of", "a", "an", "and", "et", "al"),
        *("inc", "incorporated", "co", "corp", "corporation", "company", "ltd", "limited"),
        *("llc", "lp", "llp", "plc", "pc", "pa"),
        *("in", "re", "ex", "parte", "rel", "matter", "estate"),
    }
)
_EXPAND = {
    "us": "united states",
    "usa": "united states",
    "intl": "international",
    "natl": "national",
    "assn": "association",
    "assoc": "association",
    "dept": "department",
    "dist": "district",
    "govt": "government",
    "atl": "atlantic",
    "amer": "american",
    "am": "american",
    "n": "north",
    "s": "south",
    "e": "east",
    "w": "west",
    "cent": "central",
    "univ": "university",
    "sch": "school",
    "bd": "board",
    "commn": "commission",
    "comm": "commission",
    "fed": "federal",
    "ins": "insurance",
    "mut": "mutual",
    "mfg": "manufacturing",
    "bros": "brothers",
    "airlines": "air lines",
}


def normalize_name(name: str) -> str:
    s = name.lower().replace("&", " and ")
    s = re.sub(r"u\.\s?s\.(?:\s?a\.)?", " us ", s)
    s = re.sub(r"[’'`]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    words: list[str] = []
    for w in s.split():
        words.extend(_EXPAND.get(w, w).split())
    return " ".join(w for w in words if w not in _DROP)


def name_similarity(brief_name: str, record_names: list[str]) -> float:
    a = normalize_name(brief_name)
    scores = [fuzz.token_set_ratio(a, normalize_name(n)) / 100 for n in record_names if n]
    return max(scores, default=0.0)


def _court_id(cluster: dict) -> str | None:
    if isinstance(cluster.get("court_id"), str):
        return cluster["court_id"]
    court = cluster.get("court")
    if isinstance(court, str):
        m = re.search(r"/courts/([^/]+)/?$", court)
        return m.group(1) if m else court
    return None


def _finding(signal: Signal, status: str, summary: str, **kw: object) -> CheckOutcome:
    return CheckOutcome(signal, Finding(check="metadata", status=status, summary=summary, **kw))


def check(c: ExtractedCitation, cluster: dict) -> list[CheckOutcome]:
    out: list[CheckOutcome] = []
    record_name = cluster.get("case_name") or ""
    names = [n for n in (record_name, cluster.get("case_name_full") or "") if n]
    url = cluster_url(cluster)
    source = record_text(cluster)

    if not c.case_name or not names:
        out.append(_finding("name_unknown", "unknown", "No case name to compare."))
    else:
        sim = name_similarity(c.case_name, names)
        evidence = make_evidence(record_name, source, url)
        if sim < NAME_MISMATCH_BELOW:
            out.append(
                _finding(
                    "name_mismatch",
                    "fail",
                    f"The case at this citation is {record_name}, not {c.case_name}.",
                    evidence=evidence,
                    confidence=round(1 - sim, 2),
                )
            )
        elif sim < NAME_OK_FROM:
            out.append(
                _finding(
                    "name_partial",
                    "fail",
                    f"Case name only partly matches the case at this citation ({record_name}).",
                    evidence=evidence,
                    confidence=round(sim, 2),
                )
            )
        else:
            out.append(
                _finding(
                    "name_ok",
                    "pass" if evidence.verified else "unknown",
                    "Case name matches.",
                    evidence=evidence,
                    confidence=round(sim, 2),
                )
            )

    date_filed = str(cluster.get("date_filed") or "")
    if c.year is not None and re.match(r"\d{4}", date_filed):
        record_year = int(date_filed[:4])
        evidence = make_evidence(date_filed, source, url)
        if record_year == c.year:
            out.append(
                _finding(
                    "year_ok",
                    "pass" if evidence.verified else "unknown",
                    "Year matches.",
                    evidence=evidence,
                )
            )
        else:
            out.append(
                _finding(
                    "year_mismatch",
                    "fail",
                    f"Cited as {c.year}, but the case was decided in {record_year}.",
                    evidence=evidence,
                )
            )

    record_court = _court_id(cluster)
    if c.court and record_court:
        if record_court == c.court:
            out.append(_finding("court_ok", "pass", "Court matches."))
        else:
            out.append(
                _finding(
                    "court_mismatch",
                    "fail",
                    "The court in the citation doesn't match the court that decided the case.",
                )
            )
    return out


def resolve_ambiguous(c: ExtractedCitation, clusters: list[dict]) -> tuple[dict | None, list]:
    """D9: Citation Lookup returned several cases (300). Match the brief's name against each.

    Exactly one candidate >= NAME_OK_FROM -> resolve to it (and run C2 on it).
    Every candidate < NAME_MISMATCH_BELOW -> problem: no case by this name at this citation.
    Otherwise (several match, a partial match, or no name in the brief) -> stays ambiguous.
    """
    if not c.case_name:
        return None, []
    sims = [
        name_similarity(
            c.case_name, [n for n in (k.get("case_name"), k.get("case_name_full")) if n]
        )
        for k in clusters
    ]
    matches = [k for k, sim in zip(clusters, sims, strict=True) if sim >= NAME_OK_FROM]
    if len(matches) == 1:
        return matches[0], check(c, matches[0])
    if all(sim < NAME_MISMATCH_BELOW for sim in sims):
        names = list(
            dict.fromkeys(k.get("case_name") or "" for k in clusters if k.get("case_name"))
        )
        evidence = make_evidence(names[0], record_text(clusters), "") if names else None
        return None, [
            _finding(
                "name_mismatch",
                "fail",
                "No case by this name at this citation. CourtListener lists: "
                + "; ".join(names)
                + ".",
                evidence=evidence,
                confidence=round(1 - max(sims), 2),
            )
        ]
    return None, []
