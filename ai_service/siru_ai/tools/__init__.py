"""Tool registry. Tools are grouped (care / commerce / booking / memory) so each group can later
become its own agent (F5). Each tool declares its plane, the tables it touches, and whether it
needs an explicit user tap in this turn (C5)."""
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Awaitable, Callable


@dataclass
class Tap:
    """A button press from the UI. Only taps can trigger order, payment and booking writes."""
    action: str            # e.g. 'place_order', 'start_payment', 'book_appointment'
    card_id: str           # the card the button belonged to; drives the idempotency key
    payload: dict = field(default_factory=dict)


@dataclass
class ToolContext:
    customer_id: str
    today: date
    language: str = "en"
    thread_id: str | None = None
    turn_id: str | None = None
    tap: Tap | None = None
    events: list = field(default_factory=list)   # trace events the tool emits (api calls, memory ops)


@dataclass
class ToolResult:
    data: dict
    card: dict | None = None          # optional UI card the tool produces
    endpoint: str | None = None       # for the trace and the validation report


Handler = Callable[[ToolContext, dict], Awaitable[ToolResult]]


@dataclass
class Tool:
    name: str
    group: str                         # care | commerce | booking | memory
    plane: str                         # 'core' (mock SIRU API) or 'ai' (this service)
    description: str
    input_schema: dict
    handler: Handler
    tables: list[str]
    requires_tap: bool = False         # never exposed to the model; only the tap router calls it

    def model_spec(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


REGISTRY: dict[str, Tool] = {}


def tool(name: str, group: str, plane: str, description: str, schema: dict, tables: list[str],
         requires_tap: bool = False):
    def deco(fn: Handler) -> Handler:
        REGISTRY[name] = Tool(name, group, plane, description,
                              {"type": "object", "additionalProperties": False, **schema},
                              fn, tables, requires_tap)
        return fn
    return deco


def model_tools(groups: list[str] | None = None) -> list[dict]:
    """Tools the model may call. Tap-only tools are excluded, so the model cannot place an order."""
    return [t.model_spec() for t in REGISTRY.values()
            if not t.requires_tap and (groups is None or t.group in groups)]


async def run_tool(name: str, ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    t = REGISTRY.get(name)
    if t is None:
        return ToolResult({"error": "unknown_tool", "message": name})
    if t.requires_tap and (ctx.tap is None or ctx.tap.action != name):
        # C5 hard line: no order, payment or booking without an explicit tap in this turn.
        return ToolResult({"error": "tap_required", "message": f"{name} runs only on an explicit user tap"})
    return await t.handler(ctx, args)


def load_all():
    from . import booking, care, commerce, memory  # noqa: F401  (registers tools)


load_all()
