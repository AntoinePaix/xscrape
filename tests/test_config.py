"""The session: XSCRAPE_COOKIES first, else the cookies of a browser (auto: Chrome, then Firefox)."""

import logging

import pytest

from xscrape import config
from xscrape.config import Settings
from xscrape.errors import ConfigError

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
    with caplog.at_level(logging.INFO, logger="xscrape"):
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


def test_xscrape_cookies_win_over_the_browsers(browsers, monkeypatch):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=e1; ct0=e0")
    assert Settings.load().cookies == {"auth_token": "e1", "ct0": "e0"}
    assert browsers["asked"] == []


# ---------------------------------------------------------------- x-cli, the former name of the project
def test_old_variable_names_still_work(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(config, "_warned", set())
    (tmp_path / ".env").write_text('X_CLI_COOKIES="auth_token=old; ct0=c0"\nX_CLI_BEARER=B-old\n')
    with caplog.at_level(logging.WARNING, logger="xscrape"):
        settings = Settings.load()
    assert settings.cookies["auth_token"] == "old" and settings.bearer == "B-old"
    assert "X_CLI_COOKIES" in caplog.text and "XSCRAPE_COOKIES" in caplog.text

    monkeypatch.setenv("XSCRAPE_BEARER", "B-new")  # a new name wins over an old one
    monkeypatch.setenv("X_CLI_BEARER", "B-old-env")
    assert Settings.load().bearer == "B-new"


def test_old_env_file_variable(monkeypatch, tmp_path):
    env_file = tmp_path / "elsewhere.env"
    env_file.write_text('XSCRAPE_COOKIES="auth_token=a1; ct0=c0"\n')
    monkeypatch.setenv("X_CLI_ENV_FILE", str(env_file))
    assert Settings.load().cookies == LOGGED_IN


def test_old_folders_are_renamed_once(tmp_path):
    config.OLD_CONFIG_DIR.mkdir()
    (config.OLD_CONFIG_DIR / "operations.json").write_text("{}")
    config.OLD_CACHE_DIR.mkdir()
    (config.OLD_CACHE_DIR / "cache.db").write_text("db")
    config.migrate_old_dirs()
    assert (config.CONFIG_DIR / "operations.json").read_text() == "{}"
    assert (config.CACHE_DIR / "cache.db").read_text() == "db"
    assert not config.OLD_CONFIG_DIR.exists() and not config.OLD_CACHE_DIR.exists()


def test_old_folders_never_overwrite_new_ones():
    config.OLD_CACHE_DIR.mkdir()
    (config.OLD_CACHE_DIR / "cache.db").write_text("old")
    config.CACHE_DIR.mkdir()
    (config.CACHE_DIR / "cache.db").write_text("new")
    config.migrate_old_dirs()
    assert (config.CACHE_DIR / "cache.db").read_text() == "new"
    assert (config.OLD_CACHE_DIR / "cache.db").read_text() == "old"  # left alone
