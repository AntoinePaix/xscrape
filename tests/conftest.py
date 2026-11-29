import pytest

from xscrape import config
from xscrape import operations


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No real .env, operations file, cache or XSCRAPE_* variable leaks into the tests."""
    for name in list(__import__("os").environ):
        if name.startswith("XSCRAPE_"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(operations, "OPERATIONS_FILE", tmp_path / "config" / "operations.json")
    monkeypatch.chdir(tmp_path)
