"""Mock SIRU API: a stand-in for SIRU's commerce platform over the Part 2 tables.

It enforces what the platform owns: integer paise, idempotent writes, the prescription gate,
and pharmacist approval. The concierge can only reach commerce data through this API.
"""
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request

from .common import require_key
from .db import pool
from .routes import care, catalogue, commerce


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await pool.open(wait=True)
    yield
    await pool.close()


app = FastAPI(title="Mock SIRU API", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def timing(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Elapsed-Ms"] = f"{(time.perf_counter() - start) * 1000:.1f}"
    return response


@app.get("/health")
async def health():
    async with pool.connection() as conn:
        await conn.execute("SELECT 1")
    return {"ok": True}


for module in (catalogue, commerce, care):
    app.include_router(module.router, dependencies=[Depends(require_key)])
