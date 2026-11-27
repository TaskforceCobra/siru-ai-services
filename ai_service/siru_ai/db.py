"""The concierge's own database (schema 'concierge'). It has no access to platform tables."""
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .config import database_url

_pool: AsyncConnectionPool | None = None


def pool() -> AsyncConnectionPool:
    global _pool
    if _pool is None:
        _pool = AsyncConnectionPool(
            database_url(), min_size=1, max_size=20, open=False,
            kwargs={"row_factory": dict_row, "options": "-c search_path=concierge -c timezone=UTC"})
    return _pool


async def open_pool():
    await pool().open(wait=True)


async def close_pool():
    if _pool is not None:
        await _pool.close()
