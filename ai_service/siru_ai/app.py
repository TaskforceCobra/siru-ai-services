"""siru-ai-service HTTP app. The streaming turn endpoint is added in the next step."""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .db import close_pool, open_pool, pool
from .tools import REGISTRY


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await open_pool()
    yield
    await close_pool()


app = FastAPI(title="siru-ai-service", version="0.1.0", lifespan=lifespan)


@app.get("/health")
async def health():
    async with pool().connection() as conn:
        await conn.execute("SELECT 1")
    return {"ok": True, "tools": sorted(REGISTRY)}
