"""Smoke tests of the command-line interface (same tests in every repo with a CLI)."""

import json
import logging
import re

import pytest
from typer.testing import CliRunner

from x_cli import __version__
from x_cli import cli
from x_cli import operations
from x_cli.cli import app
from x_cli.operations import Operation

runner = CliRunner()

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


def plain_output(result) -> str:
    """Output without colour codes: Typer forces coloured help when GITHUB_ACTIONS is set."""
    return ANSI_ESCAPE.sub("", result.output)


@pytest.fixture(autouse=True)
def restore_logging():
    """The commands configure logging; undo it so later tests see a silent library again."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], logging.getLogger("x_cli").level
    yield
    root.handlers[:] = handlers
    logging.getLogger("x_cli").setLevel(level)


@pytest.fixture
def session(monkeypatch):
    """A session in the environment, and GraphQL calls answered without the network."""
    monkeypatch.setenv("X_CLI_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("X_CLI_BEARER", "B1")
    operations.save(Operation("SearchTimeline", "Q1", variables={"rawQuery": "default"}))
    calls = []

    async def graphql(self, operation, variables, referer="https://x.com"):
        calls.append((operation.name, variables))
        return {"echo": variables}

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    return calls


def test_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert plain_output(result).strip() == f"x-cli {__version__}"


def test_help_lists_commands():
    result = runner.invoke(app, ["-h"])
    assert result.exit_code == 0
    for command in ("raw", "config"):
        assert command in plain_output(result)


@pytest.mark.parametrize("command", [["raw"]])
def test_command_help(command):
    result = runner.invoke(app, [*command, "--help"])
    assert result.exit_code == 0
    for option in ("--proxy", "--proxy-file", "--impersonate", "--timeout", "--retries", "--verbose", "--quiet"):
        assert option in plain_output(result)


def test_raw_uses_the_imported_variables(session, tmp_path):
    result = runner.invoke(app, ["raw", "SearchTimeline", "-o", "out.json"])
    assert result.exit_code == 0, plain_output(result)
    assert session == [("SearchTimeline", {"rawQuery": "default"})]
    assert json.loads((tmp_path / "out.json").read_text()) == {"echo": {"rawQuery": "default"}}

    result = runner.invoke(app, ["raw", "SearchTimeline", "-V", '{"rawQuery": "python"}'])
    assert result.exit_code == 0
    assert json.loads(plain_output(result)) == {"echo": {"rawQuery": "python"}}


def test_raw_usage_errors(session):
    result = runner.invoke(app, ["raw", "SearchTimeline", "-V", "{not json"])
    assert result.exit_code == 2 and "not valid JSON" in plain_output(result)
    result = runner.invoke(app, ["raw", "Nope"])
    assert result.exit_code == 2 and "Unknown GraphQL operation" in plain_output(result)
    result = runner.invoke(app, ["raw", "SearchTimeline", "-x", "ftp://host:21"])
    assert result.exit_code == 2 and "Invalid proxy scheme" in plain_output(result)


def test_missing_session_is_a_clean_error(monkeypatch):
    operations.save(Operation("SearchTimeline", "Q1"))
    monkeypatch.setenv("X_CLI_COOKIES", "lang=en")
    result = runner.invoke(app, ["raw", "SearchTimeline"])
    assert result.exit_code == 1
    assert "missing cookie(s): auth_token, ct0" in plain_output(result)


def test_import_curl_then_show(tmp_path):
    (tmp_path / "req.curl").write_text(
        "curl 'https://x.com/i/api/graphql/Q9/UserTweets?variables=%7B%22userId%22%3A%2212%22%7D&features=%7B%7D' "
        "-H 'authorization: Bearer B9' -b 'auth_token=a1; ct0=c0'",
    )
    result = runner.invoke(app, ["config", "import-curl", "req.curl"])
    assert result.exit_code == 0, plain_output(result)
    assert 'X_CLI_BEARER="B9"' in (tmp_path / ".env").read_text()
    assert operations.get("UserTweets").variables == {"userId": "12"}
    assert "a1" not in plain_output(result)  # cookie names only, never values

    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert "UserTweets" in plain_output(result) and "Q9" in plain_output(result)
    assert "a1" not in plain_output(result)
