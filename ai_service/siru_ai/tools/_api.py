from .. import mock_api
from . import ToolContext


async def api(ctx: ToolContext, method: str, path: str, *, params=None, json=None, write=False,
              idempotent=True) -> mock_api.ApiResult:
    """Call the mock SIRU API and record the call on the turn's trace."""
    retries = 2 if (not write or idempotent) else 0
    res = await mock_api.request(method, path, today=ctx.today, params=params, json=json,
                                 timeout_s=8.0 if write else 4.0, retries=retries)
    for c in res.calls:
        ctx.events.append({"type": "api", "method": c.method, "path": c.path, "status": c.status,
                           "ms": c.ms, "attempts": c.attempts})
    return res


async def profile(ctx: ToolContext) -> dict:
    res = await api(ctx, "GET", f"/v1/customers/{ctx.customer_id}")
    return res.data


async def member_ids_for(ctx: ToolContext, member_id: int | None) -> tuple[list[int | None], dict]:
    """Memory rows use member_id NULL for the customer themself; platform uses a 'self' member row."""
    prof = await profile(ctx)
    members = {m["id"]: m for m in prof.get("household", [])}
    self_id = next((m["id"] for m in members.values() if m["relation"] == "self"), None)
    target = member_id or self_id
    ids = [None, self_id] if target == self_id else [target]
    return ids, members.get(target, {})
