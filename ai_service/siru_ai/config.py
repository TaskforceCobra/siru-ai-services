import os
from datetime import date

MOCK_API_URL = os.environ.get("MOCK_API_URL", "http://localhost:8081")
DEFAULT_TODAY = date.fromisoformat(os.environ.get("SIRU_TODAY", "2026-11-24"))


def mock_api_key() -> str:
    return os.environ["MOCK_API_KEY"]


def database_url() -> str:
    return os.environ["DATABASE_URL"]
