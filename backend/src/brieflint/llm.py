"""LLM judge for C4 (SPEC §5 "LLM judge contract", DECISIONS D25).

- Input: the claim, the citation, and the retrieved passages P1..Pk. Never the document.
- Groq first (LiteLLM, temperature 0, JSON schema enforced). Gemini only if GEMINI_FALLBACK=true:
  its free tier may use prompts to improve Google's products, and claims are client text.
- Any provider failure (429, 503, timeout, bad JSON) gives a `JudgeResult` with `label=None`: C4
  is then `unknown`. One failure never fails the check.
- Checked here, before anything is shown (each downgrade is counted): `passage_id` must be one of
  the passages sent, and `evidence_quote` must occur word for word (evidence.normalize) in that
  passage. Otherwise the label is dropped (`downgrade` says why).
- Never logs claim, passage or response text: counts, providers, timings and labels only.

Privacy mode never reaches this module (proposition.py stops after NLI); `assert_allowed` makes a
call in privacy mode an error, not a silent leak.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from brieflint.evidence import (
    MIN_FRAGMENT_WORDS,
    fragments_in_order,
    normalize,
    quote_fragments,
)
from brieflint.passages import Passage

log = logging.getLogger(__name__)

Label = Literal["supports", "contradicts", "not_addressed"]
LABELS: tuple[Label, ...] = ("supports", "contradicts", "not_addressed")
Downgrade = Literal["bad_passage_id", "evidence_unverified", "bad_output", "provider_error"]

DEFAULT_GROQ_MODEL = "groq/openai/gpt-oss-120b"
DEFAULT_GEMINI_MODEL = "gemini/gemini-3.5-flash-lite"
TIMEOUT_S = 45.0
NO_PASSAGE = "none"

# Bumped when SYSTEM changes; recorded test responses carry the version they were made with.
PROMPT_VERSION = "v2"  # v2: D26 (one continuous span, no ellipses)
SYSTEM = (
    "You check whether a court opinion supports a statement a brief cites it for. You get the "
    "statement and numbered passages from the opinion. Use only those passages.\n"
    "- supports: a passage states or clearly implies the statement.\n"
    "- contradicts: a passage says the opposite, or rejects or limits the statement in a way "
    "that makes it wrong.\n"
    "- not_addressed: no passage speaks to the statement.\n"
    "For supports and contradicts, passage_id is the passage and evidence_quote is a sentence or "
    "phrase copied exactly, character for character, from that passage (at most 60 words): one "
    "continuous span, with no ellipses and nothing left out. For "
    'not_addressed, passage_id is "none" and evidence_quote is empty. rationale: one or two '
    "plain sentences for a lawyer, no jargon."
)


class PrivacyViolation(RuntimeError):
    """An LLM call was attempted in privacy mode."""


def assert_allowed(privacy_mode: bool) -> None:
    if privacy_mode:
        raise PrivacyViolation("LLM call attempted in privacy mode")


@dataclass
class JudgeResult:
    label: Label | None  # None: unknown (provider failed, or the answer was downgraded)
    passage: Passage | None = None
    evidence_quote: str = ""
    rationale: str = ""
    provider: str = ""  # "groq" | "gemini" | ""
    downgrade: Downgrade | None = None
    raw_label: str = ""  # what the model said, before any downgrade (eval only)
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0


@dataclass
class JudgeStats:
    calls: dict[str, int] = field(default_factory=dict)  # provider -> calls
    failures: dict[str, int] = field(default_factory=dict)  # provider -> failed calls
    downgrades: dict[str, int] = field(default_factory=dict)  # reason -> count
    tokens_in: int = 0
    tokens_out: int = 0

    def add(self, r: JudgeResult) -> None:
        self.tokens_in += r.tokens_in
        self.tokens_out += r.tokens_out
        if r.downgrade:
            self.downgrades[r.downgrade] = self.downgrades.get(r.downgrade, 0) + 1


# A completion function: (model, messages, response_format) -> the provider's response dict.
Complete = Callable[[str, list[dict[str, str]], dict[str, Any]], Awaitable[dict[str, Any]]]


def _schema(ids: list[str]) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "proposition_judgment",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "label": {"type": "string", "enum": list(LABELS)},
                    "passage_id": {"type": "string", "enum": [*ids, NO_PASSAGE]},
                    "evidence_quote": {"type": "string"},
                    "rationale": {"type": "string"},
                },
                "required": ["label", "passage_id", "evidence_quote", "rationale"],
                "additionalProperties": False,
            },
        },
    }


def messages(claim: str, citation: str, passages: list[Passage]) -> list[dict[str, str]]:
    body = "\n\n".join(f"[{p.id}]\n{p.text}" for p in passages)
    user = f"Statement: {claim}\nCited case: {citation}\n\nPassages from the opinion:\n\n{body}"
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


LITELLM_LOGGERS = ("LiteLLM", "LiteLLM Router", "LiteLLM Proxy", "litellm")


def quiet_llm_logging() -> None:
    """LiteLLM can log or print prompts and provider replies (debug output, "Give Feedback"
    banners on errors). Claims are document text, so keep it to warnings, without its extras."""
    for name in LITELLM_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        import litellm
    except ImportError:
        return
    litellm.suppress_debug_info = True
    litellm.turn_off_message_logging = True


async def _litellm_complete(
    model: str, msgs: list[dict[str, str]], response_format: dict[str, Any]
) -> dict[str, Any]:
    import litellm

    quiet_llm_logging()
    resp = await litellm.acompletion(
        model=model,
        messages=msgs,
        temperature=0,
        response_format=response_format,
        timeout=TIMEOUT_S,
        num_retries=0,
    )
    out = resp.model_dump()
    out["_ratelimit"] = ratelimit_headers(resp)  # D39: Groq's requests-left-today header
    return out


def ratelimit_headers(resp: Any) -> dict[str, str]:
    """x-ratelimit-* headers LiteLLM kept from the provider (keys may carry "llm_provider-")."""
    hidden = getattr(resp, "_hidden_params", None) or {}
    out = {}
    for k, v in (hidden.get("additional_headers") or {}).items():
        key = str(k).lower().removeprefix("llm_provider-")
        if key.startswith("x-ratelimit-"):
            out[key] = str(v)
    return out


def gemini_fallback_enabled() -> bool:
    return os.environ.get("GEMINI_FALLBACK", "false").strip().lower() in ("1", "true", "yes", "on")


def providers() -> list[tuple[str, str]]:
    """(provider, LiteLLM model) in the order they are tried. Empty if no key is set."""
    out: list[tuple[str, str]] = []
    if os.environ.get("GROQ_API_KEY", "").strip():
        out.append(("groq", os.environ.get("GROQ_MODEL", "").strip() or DEFAULT_GROQ_MODEL))
    if gemini_fallback_enabled() and os.environ.get("GEMINI_API_KEY", "").strip():
        out.append(("gemini", os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL))
    return out


def _parse(resp: dict[str, Any]) -> tuple[dict[str, Any], int, int]:
    content = resp["choices"][0]["message"]["content"]
    data = json.loads(content) if isinstance(content, str) else content
    if not isinstance(data, dict):
        raise ValueError("not an object")
    usage = resp.get("usage") or {}
    return data, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)


def check_answer(data: dict[str, Any], passages: list[Passage]) -> JudgeResult:
    """Validate the model's answer against the passages it was given (D25 item 3)."""
    label = data.get("label")
    pid = str(data.get("passage_id") or "")
    quote = str(data.get("evidence_quote") or "")
    rationale = str(data.get("rationale") or "")
    if label not in LABELS:
        return JudgeResult(None, downgrade="bad_output", raw_label=str(label))
    by_id = {p.id: p for p in passages}
    if label == "not_addressed":
        if pid not in (*by_id, NO_PASSAGE, ""):
            return JudgeResult(None, downgrade="bad_passage_id", raw_label=label)
        return JudgeResult("not_addressed", rationale=rationale, raw_label=label)
    passage = by_id.get(pid)
    if passage is None:
        return JudgeResult(None, downgrade="bad_passage_id", raw_label=label)
    fragments = quote_fragments(quote)
    if len(fragments) > 1:
        # D26: an elided quote counts only if every piece is long enough and all of them occur,
        # in order, in the SAME passage.
        if any(len(f.split()) < MIN_FRAGMENT_WORDS for f in fragments):
            return JudgeResult(None, passage=passage, downgrade="ellipsis_short", raw_label=label)
        if not fragments_in_order(fragments, passage.text):
            return JudgeResult(
                None, passage=passage, downgrade="evidence_unverified", raw_label=label
            )
        return JudgeResult(label, passage, quote, rationale, raw_label=label)
    if fragments:  # a leading or trailing ellipsis only: the rest is one continuous span
        quote = fragments[0]
    if not quote.strip() or normalize(quote) not in normalize(passage.text):
        return JudgeResult(None, passage=passage, downgrade="evidence_unverified", raw_label=label)
    return JudgeResult(label, passage, quote, rationale, raw_label=label)


async def judge(
    claim: str,
    citation: str,
    passages: list[Passage],
    *,
    privacy_mode: bool,
    stats: JudgeStats | None = None,
    complete: Complete | None = None,
) -> JudgeResult:
    """Ask the judge. Returns label=None (unknown) on any failure or downgrade."""
    assert_allowed(privacy_mode)
    complete = complete or _litellm_complete
    msgs = messages(claim, citation, passages)
    fmt = _schema([p.id for p in passages])
    result = JudgeResult(None, downgrade="provider_error")
    for provider, model in providers():
        if stats is not None:
            stats.calls[provider] = stats.calls.get(provider, 0) + 1
        t0 = time.perf_counter()
        try:
            data, tin, tout = _parse(await complete(model, msgs, fmt))
        except Exception as e:  # any provider failure means "try the next one"
            if stats is not None:
                stats.failures[provider] = stats.failures.get(provider, 0) + 1
            log.warning("llm: %s failed (%s)", provider, type(e).__name__)
            continue
        result = check_answer(data, passages)
        result.provider, result.tokens_in, result.tokens_out = provider, tin, tout
        result.seconds = time.perf_counter() - t0
        log.info(
            "llm: %s label=%s downgrade=%s tokens=%d/%d %.1fs",
            provider,
            result.label,
            result.downgrade,
            tin,
            tout,
            result.seconds,
        )
        break
    if stats is not None:
        stats.add(result)
    return result
