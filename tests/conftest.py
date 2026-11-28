import pytest

from xscrape import config
from xscrape import operations


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No real .env, operations file, cache or XSCRAPE_* variable leaks into the tests."""
    for name in list(__import__("os").environ):
        if name.startswith(("XSCRAPE_", "X_CLI_")):
            monkeypatch.delenv(name)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache")
    # never move the real folders of x-cli
    monkeypatch.setattr(config, "OLD_CONFIG_DIR", tmp_path / "old-config")
    monkeypatch.setattr(config, "OLD_CACHE_DIR", tmp_path / "old-cache")
    monkeypatch.setattr(operations, "OPERATIONS_FILE", tmp_path / "config" / "operations.json")
    monkeypatch.chdir(tmp_path)
