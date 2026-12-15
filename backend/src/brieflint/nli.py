"""NLI cross-encoder for C4 (DECISIONS D24): does an opinion passage entail the claim?

Premise = the passage, hypothesis = the claim. The model loads once (`get_nli()` at startup) and
runs on CPU. torch/transformers are the optional `nli` extra: without them, or with
BRIEFLINT_NLI=off, there is no NLI stage and C4 goes straight to the LLM judge (or `unknown`
in privacy mode). Tests use a stub that implements `NLI`. Never logs text.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from functools import cache
from typing import Any, Protocol

log = logging.getLogger(__name__)

DEFAULT_MODEL = "cross-encoder/nli-deberta-v3-base"
MAX_LENGTH = 512


@dataclass(frozen=True)
class NLIScore:
    entailment: float
    neutral: float
    contradiction: float


class NLI(Protocol):
    name: str

    def scores(self, claim: str, passages: list[str]) -> list[NLIScore]: ...


class TransformersNLI:
    """A Hugging Face sequence-classification NLI model. Labels come from its config, because
    checkpoints order them differently (cross-encoder: contradiction, entailment, neutral;
    MoritzLaurer: entailment, neutral, contradiction)."""

    def __init__(self, name: str = DEFAULT_MODEL, *, threads: int | None = None) -> None:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        t0 = time.perf_counter()
        if threads:
            torch.set_num_threads(threads)
        self.name = name
        self._torch = torch
        self._tok = AutoTokenizer.from_pretrained(name)
        self._model = AutoModelForSequenceClassification.from_pretrained(name)
        self._model.eval()
        labels = {int(k): v.lower() for k, v in self._model.config.id2label.items()}
        self._index = {
            want: next(i for i, v in labels.items() if v.startswith(want[:4]))
            for want in ("entailment", "neutral", "contradiction")
        }
        self.load_seconds = time.perf_counter() - t0
        log.info("nli: loaded %s in %.1f s", name, self.load_seconds)

    def scores(self, claim: str, passages: list[str]) -> list[NLIScore]:
        if not passages:
            return []
        torch = self._torch
        enc: Any = self._tok(
            passages,
            [claim] * len(passages),
            truncation="only_first",
            max_length=MAX_LENGTH,
            padding=True,
            return_tensors="pt",
        )
        with torch.inference_mode():
            probs = torch.softmax(self._model(**enc).logits, dim=-1).tolist()
        i = self._index
        return [NLIScore(p[i["entailment"]], p[i["neutral"]], p[i["contradiction"]]) for p in probs]


@cache
def get_nli() -> NLI | None:
    """The process-wide model, loaded on first use (the API calls this at startup)."""
    if os.environ.get("BRIEFLINT_NLI", "on").strip().lower() in ("off", "0", "false"):
        return None
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
    except ImportError:
        log.warning("nli: torch/transformers not installed (extra 'nli'); NLI stage off")
        return None
    name = os.environ.get("BRIEFLINT_NLI_MODEL", "").strip() or DEFAULT_MODEL
    return TransformersNLI(name)
