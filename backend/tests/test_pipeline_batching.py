"""Lookups are batched across documents and never repeated for cached cites."""

from urllib.parse import parse_qs

import httpx
import respx

from brieflint.cache import SQLiteCache
from brieflint.courtlistener import DEFAULT_BASE_URL, CourtListener
from brieflint.models import Paragraph
from brieflint.pipeline import run_checks
from brieflint.ratelimit import Budget, LimitConfig

URL = f"{DEFAULT_BASE_URL}/citation-lookup/"


def echo(request: httpx.Request) -> httpx.Response:
    text = parse_qs(request.content.decode())["text"][0]
    rows, pos = [], 0
    for cite in text.split("; "):
        rows.append({"citation": cite, "start_index": pos, "status": 404, "clusters": []})
        pos += len(cite) + 2
    return httpx.Response(200, json=rows)


def docs(n_docs: int, cites_per_doc: int, overlap: int) -> list[list[Paragraph]]:
    out = []
    for d in range(n_docs):
        vols = [d * (cites_per_doc - overlap) + i + 1 for i in range(cites_per_doc)]
        text = " ".join(f"A{v} v. B{v}, {v} F.3d {v} (2d Cir. 2001)." for v in vols)
        out.append([Paragraph(id="p1", text=text)])
    return out


def client(t: list[float]) -> CourtListener:
    async def sleep(s: float) -> None:
        t[0] += s

    budget = Budget(LimitConfig(), clock=lambda: t[0], sleep=sleep)
    return CourtListener("tok", budget, client=httpx.AsyncClient(), sleep=sleep)


@respx.mock
async def test_multi_document_run_batches_lookups():
    route = respx.post(URL).mock(side_effect=echo)
    cache = SQLiteCache()
    documents = docs(n_docs=50, cites_per_doc=3, overlap=1)  # 101 unique cites
    runs = await run_checks(documents, cl=client([0.0]), cache=cache)
    assert len(runs) == 50
    assert route.call_count == 2  # ceil(101 / 60), not one request per document
    sent = [parse_qs(c.request.content.decode())["text"][0].split("; ") for c in route.calls]
    assert sum(len(s) for s in sent) == 101
    assert len({k for s in sent for k in s}) == 101  # each unique cite sent once

    # Second run over the same documents: everything comes from the cache.
    runs = await run_checks(documents, cl=client([0.0]), cache=cache)
    assert route.call_count == 2
    assert all(r.lookups_requested == 0 for r in runs)
