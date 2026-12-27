"""
conftest.py – shared pytest fixtures.

Clears GROQ_API_KEY1..10 from os.environ for every test so that individual
tests can monkeypatch the legacy GROQ_API_KEY variable and have it picked up
by extraction._groq_keys() without interference from real keys that may be
loaded from a local .env file at import time.
"""
import pytest


@pytest.fixture(autouse=True)
def clear_groq_numbered_keys(monkeypatch):
    """Remove any real GROQ_API_KEY<N> values so tests control key selection."""
    for i in range(1, 11):
        monkeypatch.delenv(f"GROQ_API_KEY{i}", raising=False)
