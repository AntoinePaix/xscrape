"""The session: XSCRAPE_COOKIES first, else the cookies of a browser (auto: the most used browsers first)."""

import logging

import pytest

from xscrape import config
from xscrape.config import BROWSERS
from xscrape.config import Settings
from xscrape.config import check_browser
from xscrape.config import session_cookies
from xscrape.errors import ConfigError

LOGGED_IN = {"auth_token": "a1", "ct0": "c0"}


def not_installed(name: str) -> ConfigError:
    """The error browser-cookie3 gives for a browser absent from the machine (its real wording)."""
    return ConfigError(f"Could not read cookies from {name}: Failed to find cookies for {name.title()} browser")


@pytest.fixture
def browsers(monkeypatch):
    """Replace the real cookie reading: ``browsers[name]`` is the cookies of a browser, or the error it raises.

    A browser without an entry is not installed. ``browsers["asked"]`` lists the browsers read, in order.
    """
    answers: dict = {}
    asked: list[str] = []

    def browser_cookies(name):
        asked.append(name)
        answer = answers.get(name, not_installed(name))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(config, "browser_cookies", browser_cookies)
    answers["asked"] = asked
    return answers


def test_the_browsers_most_used_first():
    assert BROWSERS[:4] == ("chrome", "edge", "safari", "firefox")
    assert len(set(BROWSERS)) == len(BROWSERS) == 11
    assert "lynx" not in BROWSERS and "w3m" not in BROWSERS  # no JavaScript: no x.com session there


def test_auto_takes_the_first_logged_in_browser_in_order(browsers):
    browsers["chrome"] = LOGGED_IN
    browsers["firefox"] = {"auth_token": "other", "ct0": "other"}
    assert Settings.load().cookies == LOGGED_IN
    assert browsers["asked"] == ["chrome"]  # the others are not even read


def test_auto_reaches_a_less_used_browser_silently(browsers, caplog):
    browsers["vivaldi"] = LOGGED_IN
    with caplog.at_level(logging.INFO, logger="xscrape"):
        assert session_cookies("auto") == (LOGGED_IN, "vivaldi")
    assert browsers["asked"] == list(BROWSERS[: BROWSERS.index("vivaldi") + 1])
    assert caplog.text == ""  # browsers that are not installed are normal: nothing to report


@pytest.mark.parametrize("chrome", [ConfigError("Could not read cookies from chrome: keyring locked"), {"lang": "en"}])
def test_auto_goes_on_when_a_browser_fails_or_is_logged_out(browsers, chrome, caplog):
    browsers["chrome"] = chrome
    browsers["firefox"] = LOGGED_IN
    with caplog.at_level(logging.INFO, logger="xscrape"):
        assert session_cookies() == (LOGGED_IN, "firefox")
    assert browsers["asked"] == ["chrome", "edge", "safari", "firefox"]
    if isinstance(chrome, ConfigError):  # an installed browser that cannot be read is reported
        assert "Using the x.com session of firefox (could not read chrome" in caplog.text
    else:
        assert caplog.text == ""


def test_no_session_in_any_browser(browsers):
    browsers["firefox"] = {"lang": "en"}
    browsers["brave"] = ConfigError("Could not read cookies from brave: keyring locked")
    with pytest.raises(ConfigError) as error:
        Settings.load()
    message = str(error.value)
    assert "not logged in to x.com: firefox" in message
    assert "could not be read: brave: Could not read cookies from brave: keyring locked" in message
    assert "not installed: chrome, edge, safari, opera" in message
    assert "--browser" in message and "import-curl" in message
    assert browsers["asked"] == list(BROWSERS)


def test_a_named_browser_is_the_only_one_read(browsers):
    browsers["chrome"] = LOGGED_IN
    browsers["firefox"] = {"lang": "en"}
    with pytest.raises(ConfigError, match=r"No x\.com session in firefox"):
        Settings.load("Firefox")
    assert browsers["asked"] == ["firefox"]


@pytest.mark.parametrize(
    ("value", "name"),
    [("auto", "auto"), ("Chrome", "chrome"), ("OPERA-GX", "opera_gx"), ("opera gx", "opera_gx"), (" edge ", "edge")],
)
def test_check_browser_accepts_any_spelling(value, name):
    assert check_browser(value) == name


@pytest.mark.parametrize(
    ("value", "hint"),
    [("crome", "did you mean chrome?"), ("firefx", "did you mean firefox?"), ("netscape", None)],
)
def test_check_browser_refuses_an_unknown_browser(value, hint):
    with pytest.raises(ConfigError) as error:
        check_browser(value)
    message = str(error.value)
    assert f"Unknown browser {value!r}" in message
    assert ("did you mean" in message) == (hint is not None) and (hint is None or hint in message)
    assert "chrome, edge, safari, firefox" in message  # the valid names, in their order


def test_an_unknown_browser_is_refused_before_reading_anything(browsers):
    with pytest.raises(ConfigError, match="Unknown browser 'netscape'"):
        Settings.load("netscape")
    assert browsers["asked"] == []


def test_browser_cookies_checks_the_name_too():
    with pytest.raises(ConfigError, match="did you mean chrome"):
        config.browser_cookies("crome")


@pytest.mark.parametrize(
    ("error", "absent"),
    [
        (Exception("Failed to find cookies for Chrome browser"), True),
        (Exception("Can not find Safari cookie file"), True),
        (Exception("Could not find LibreWolf profile directory"), True),
        (TypeError("expected str, bytes or os.PathLike object, not NoneType"), True),  # Arc on Linux
        (Exception("Failed to decrypt the cookies: keyring locked"), False),
        (TypeError("unsupported operand type(s) for +: 'int' and 'str'"), False),  # a bug: reported, not hidden
        (Exception("Unsupported operating system: aix"), True),
    ],
)
def test_not_installed_or_a_real_failure(error, absent):
    assert config._not_installed(error) is absent


def test_xscrape_cookies_win_over_the_browsers(browsers, monkeypatch):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=e1; ct0=e0")
    assert Settings.load().cookies == {"auth_token": "e1", "ct0": "e0"}
    assert browsers["asked"] == []
