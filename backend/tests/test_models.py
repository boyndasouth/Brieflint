import pytest
from pydantic import ValidationError

from brieflint.models import CheckRequest, CitationResult

# Example citation result object from SPEC §6, with enum values filled in.
SPEC_EXAMPLE = {
    "id": "c7",
    "paragraph_id": "p12",
    "matched_text": "925 F.3d 1339",
    "full_text": "Varghese v. China Southern Airlines Co., 925 F.3d 1339 (11th Cir. 2019)",
    "kind": "full",
    "resolves_to": "c3",
    "resolved": {"cluster_id": 0, "case_name": "", "court": "", "date_filed": "", "url": ""},
    "verdict": "problem",
    "findings": [
        {
            "check": "existence",
            "status": "fail",
            "summary": "No case at 925 F.3d 1339",
            "evidence": {"snippet": "", "source_url": "", "verified": True},
            "stage": "deterministic",
            "confidence": 0.0,
            "quote": None,
            "proposition": None,
        }
    ],
}


def test_citation_result_round_trips_spec_example():
    result = CitationResult.model_validate(SPEC_EXAMPLE)
    # D35 adds `notes` (empty unless a check couldn't run on a flagged cite).
    assert result.model_dump(exclude={"notes"}) == SPEC_EXAMPLE
    assert result.notes == []


def test_check_request_defaults():
    req = CheckRequest.model_validate({"paragraphs": [{"id": "p1", "text": "x"}]})
    assert req.options.depth == "full"
    assert req.options.privacy_mode is False
    assert req.paragraphs[0].location == "body"


def test_unknown_verdict_rejected():
    with pytest.raises(ValidationError):
        CitationResult.model_validate({**SPEC_EXAMPLE, "verdict": "supported"})
