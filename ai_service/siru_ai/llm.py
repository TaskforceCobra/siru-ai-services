"""Claude client: streaming, prompt caching, refusal fallback (server-side), model fallback (N8), cost (N5)."""
import os
import time
from dataclasses import dataclass, field

import anthropic

MODEL = os.environ.get("SIRU_MODEL", "claude-opus-5-5")
FALLBACK_MODEL = os.environ.get("SIRU_FALLBACK_MODEL", "claude-sonnet-5-5")
CLASSIFIER_MODEL = os.environ.get("SIRU_CLASSIFIER_MODEL", "claude-haiku-5-5")
EFFORT = os.environ.get("SIRU_EFFORT", "low")          # chat: low effort keeps first-text latency down
USD_INR = float(os.environ.get("USD_INR", "88.0"))

# USD per million tokens: input, output, cache read, cache write (5-minute TTL = 1.25x input)
PRICES = {
    "claude-opus-5-5":   (4.00, 20.00, 0.20, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5":  (0.10, 0.50, 0.01, 0.125),
}
SERVER_FALLBACK_BETA = "server-side-fallback-2026-07-01"
# When history is deliberately shortened (window summarisation), drop stale thinking blocks instead of failing.
THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"

_client: anthropic.AsyncAnthropic | None = None


def client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(max_retries=2, timeout=60.0)
    return _client


@dataclass
class Usage:
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0

    @property
    def cost_usd(self) -> float:
        p_in, p_out, p_cr, p_cw = PRICES.get(self.model, PRICES[MODEL])
        return (self.input_tokens * p_in + self.output_tokens * p_out
                + self.cache_read * p_cr + self.cache_write * p_cw) / 1_000_000

    @property
    def cost_inr(self) -> float:
        return round(self.cost_usd * USD_INR, 4)

    def as_dict(self) -> dict:
        return {"model": self.model, "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cache_read_tokens": self.cache_read, "cache_write_tokens": self.cache_write,
                "cost_inr": self.cost_inr}


def usage_of(model: str, u) -> Usage:
    return Usage(model, u.input_tokens or 0, u.output_tokens or 0,
                 getattr(u, "cache_read_input_tokens", 0) or 0, getattr(u, "cache_creation_input_tokens", 0) or 0)


@dataclass
class StreamResult:
    message: object
    usage: Usage
    model: str
    fell_back: bool
    first_text_ms: float | None
    ms: float
    stop_reason: str
    events: list = field(default_factory=list)


async def stream_message(*, system: list, tools: list, messages: list, on_text, max_tokens: int = 4096,
                         effort: str = EFFORT) -> StreamResult:
    """Stream one model call. on_text(delta) is awaited for each text delta.
    Tries MODEL (with server-side refusal fallback); on an API failure before any text, retries on FALLBACK_MODEL."""
    events = []
    for attempt, model in enumerate([MODEL, FALLBACK_MODEL]):
        start = time.perf_counter()
        first = None
        got_text = False
        kwargs = dict(model=model, max_tokens=max_tokens, system=system, tools=tools, messages=messages,
                      output_config={"effort": effort})
        if model in ("claude-opus-5-5", "claude-sonnet-5-5"):
            kwargs.update(betas=[SERVER_FALLBACK_BETA, THINKING_BINDING_BETA], fallbacks="default",
                          thinking={"type": "adaptive",
                                    "block_binding": {"prefix_mismatch_behavior": "drop_block"}})
        try:
            async with client().beta.messages.stream(**kwargs) as stream:
                async for event in stream:
                    if event.type == "text":
                        if first is None:
                            first = (time.perf_counter() - start) * 1000
                        got_text = True
                        await on_text(event.text)
                msg = await stream.get_final_message()
            served = getattr(msg, "model", model) or model
            fell = attempt > 0 or any(getattr(b, "type", "") == "fallback" for b in msg.content)
            return StreamResult(msg, usage_of(model, msg.usage), served, fell, first,
                                (time.perf_counter() - start) * 1000, msg.stop_reason or "", events)
        except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError,
                anthropic.APIStatusError) as exc:
            status = getattr(exc, "status_code", None)
            events.append({"model": model, "error": type(exc).__name__, "status": status})
            retryable = status is None or status == 429 or status >= 500
            if got_text or attempt == 1 or not retryable:
                raise
    raise RuntimeError("unreachable")


async def classify(text: str) -> tuple[list[str], Usage | None]:
    """Small classifier for text the rules could not place. Returns tool groups."""
    try:
        msg = await client().messages.create(
            model=CLASSIFIER_MODEL, max_tokens=64,
            system="Classify a pharmacy app customer message into tool groups. care = symptoms, prescriptions, "
                   "refills, family members' medicines; commerce = products, cart, orders, delivery, payment; "
                   "booking = doctors and appointments; none = greeting or small talk.",
            messages=[{"role": "user", "content": text}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": {
                "type": "object", "additionalProperties": False, "required": ["groups"],
                "properties": {"groups": {"type": "array", "items": {
                    "type": "string", "enum": ["care", "commerce", "booking", "none"]}}}}}},
        )
        import json
        text_block = next(b.text for b in msg.content if b.type == "text")
        groups = [g for g in json.loads(text_block)["groups"] if g != "none"]
        return groups, usage_of(CLASSIFIER_MODEL, msg.usage)
    except Exception:  # noqa: BLE001 - classifier failure must never fail the turn
        return ["care", "commerce", "booking"], None


def dump_content(content) -> list[dict]:
    """Assistant content exactly as returned (thinking signatures included) for the append-only thread."""
    return [b.model_dump(mode="json", exclude_none=True) for b in content]
