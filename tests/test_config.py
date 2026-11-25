"""The session: X_CLI_COOKIES first, else the cookies of a browser (auto: Chrome, then Firefox)."""

import logging

import pytest

from x_cli import config
from x_cli.config import Settings
from x_cli.errors import ConfigError

LOGGED_IN = {"auth_token": "a1", "ct0": "c0"}


@pytest.fixture
def browsers(monkeypatch):
    """Replace the real cookie reading: ``browsers[name]`` is the cookies of a browser, or the error it raises."""
    answers: dict = {}
    asked: list[str] = []

    def browser_cookies(name):
        asked.append(name)
        answer = answers.get(name, ConfigError(f"Could not read cookies from {name}: not installed"))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(config, "browser_cookies", browser_cookies)
    answers["asked"] = asked
    return answers


def test_chrome_first(browsers):
    browsers["chrome"] = LOGGED_IN
    browsers["firefox"] = {"auth_token": "other", "ct0": "other"}
    assert Settings.load().cookies == LOGGED_IN
    assert browsers["asked"] == ["chrome"]  # Firefox is not even read


@pytest.mark.parametrize(
    "chrome",
    [
        ConfigError("Could not read cookies from chrome: keyring locked"),
        {"guest_id": "g"},  # Chrome without an x.com session
    ],
)
def test_firefox_when_chrome_fails(browsers, chrome, caplog):
    browsers["chrome"] = chrome
    browsers["firefox"] = LOGGED_IN
    with caplog.at_level(logging.INFO, logger="x_cli"):
        assert Settings.load("auto").cookies == LOGGED_IN
    assert browsers["asked"] == ["chrome", "firefox"]
    assert "using the x.com session of firefox" in caplog.text


def test_no_session_anywhere(browsers):
    browsers["firefox"] = {"lang": "en"}
    with pytest.raises(ConfigError) as error:
        Settings.load()
    message = str(error.value)
    assert "not installed" in message and "firefox is not logged in to x.com" in message
    assert "--browser" in message and "import-curl" in message


def test_a_named_browser_is_the_only_one_read(browsers):
    browsers["chrome"] = LOGGED_IN
    browsers["firefox"] = {"lang": "en"}
    with pytest.raises(ConfigError, match=r"No x\.com session in firefox"):
        Settings.load("firefox")
    assert browsers["asked"] == ["firefox"]


def test_x_cli_cookies_win_over_the_browsers(browsers, monkeypatch):
    monkeypatch.setenv("X_CLI_COOKIES", "auth_token=e1; ct0=e0")
    assert Settings.load().cookies == {"auth_token": "e1", "ct0": "e0"}
    assert browsers["asked"] == []
