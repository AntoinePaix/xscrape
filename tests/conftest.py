import pytest

from x_cli import config
from x_cli import operations


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No real .env, operations file, cache or X_CLI_* variable leaks into the tests."""
    for name in list(__import__("os").environ):
        if name.startswith("X_CLI_"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(operations, "OPERATIONS_FILE", tmp_path / "config" / "operations.json")
    monkeypatch.chdir(tmp_path)
