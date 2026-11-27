import os

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

# Connection string comes only from the environment (set in docker-compose from .env).
pool = AsyncConnectionPool(
    os.environ["DATABASE_URL"],
    min_size=1,
    max_size=10,
    open=False,
    kwargs={"row_factory": dict_row, "options": "-c search_path=platform -c timezone=UTC"},
)
