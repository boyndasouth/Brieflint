"""FastAPI app (SPEC §6). M0: only GET /health is implemented."""

from fastapi import FastAPI

from brieflint import __version__
from brieflint.models import Health

app = FastAPI(title="Brieflint", version=__version__)


@app.get("/health")
async def health() -> Health:
    return Health(version=__version__)
