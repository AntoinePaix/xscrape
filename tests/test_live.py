"""Live smoke tests against x.com, deselected by default: run them with `pytest -m live`.

They use your session (X_CLI_COOKIES, or the cookies of Firefox / of the browser named by `X_CLI_BROWSER`) and the
operations imported with `x-cli config import-curl`, and are skipped without them.
"""

import asyncio
import os

import pytest

from x_cli import operations
from x_cli.client import XClient
from x_cli.config import Settings
from x_cli.errors import ConfigError

pytestmark = pytest.mark.live


@pytest.fixture(autouse=True)
def isolated():
    """Override the offline isolation of conftest.py: these tests use the real settings."""


def _settings() -> Settings:
    try:
        return Settings.load(os.environ.get("X_CLI_BROWSER", "firefox"))
    except ConfigError as exc:
        pytest.skip(str(exc))


def test_live_bearer_token():
    async def go():
        async with XClient(Settings(cookies=_settings().cookies)) as client:
            return await client.ensure_bearer()

    assert asyncio.run(go()).startswith("AAAAAAAA")


def test_live_imported_operations():
    known = operations.all_operations()
    if not known:
        pytest.skip("no operation imported yet (x-cli config import-curl FILE)")

    async def go():
        async with XClient(_settings()) as client:
            return {name: await client.graphql(op, op.variables) for name, op in known.items()}

    assert all(asyncio.run(go()).values())
