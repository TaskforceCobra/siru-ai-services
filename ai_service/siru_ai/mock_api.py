"""HTTP client for the mock SIRU API (the core plane).

N7: every call has its own timeout; reads and idempotent writes are retried on timeouts and 5xx.
Platform 4xx errors are returned as data ({"error": code, ...}) so the agent can explain them.
"""
import asyncio
import time
from dataclasses import dataclass, field
from datetime import date

import httpx

from .config import MOCK_API_URL, mock_api_key

_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(base_url=MOCK_API_URL, headers={"X-Internal-Key": mock_api_key()})
    return _client


@dataclass
class CallRecord:
    method: str
    path: str
    status: int
    ms: float
    attempts: int


@dataclass
class ApiResult:
    status: int
    data: dict
    calls: list[CallRecord] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


async def request(method: str, path: str, *, today: date, params: dict | None = None, json: dict | None = None,
                  timeout_s: float = 4.0, retries: int = 2) -> ApiResult:
    """`retries` must be 0 for any write that is not idempotent."""
    params = {k: v for k, v in (params or {}).items() if v is not None}
    attempt, last_exc = 0, None
    start = time.perf_counter()
    while attempt <= retries:
        attempt += 1
        try:
            r = await client().request(method, path, params=params, json=json, timeout=timeout_s,
                                       headers={"X-Siru-Today": today.isoformat()})
            if r.status_code >= 500 and attempt <= retries:
                await asyncio.sleep(0.2 * attempt)
                continue
            body = r.json()
            if r.status_code >= 400:
                detail = body.get("detail", body)
                body = {"error": detail.get("code", "error"), **detail} if isinstance(detail, dict) else {"error": str(detail)}
            rec = CallRecord(method, path, r.status_code, round((time.perf_counter() - start) * 1000, 1), attempt)
            return ApiResult(r.status_code, body, [rec])
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt <= retries:
                await asyncio.sleep(0.2 * attempt)
    rec = CallRecord(method, path, 599, round((time.perf_counter() - start) * 1000, 1), attempt)
    return ApiResult(599, {"error": "platform_unavailable", "message": type(last_exc).__name__}, [rec])
