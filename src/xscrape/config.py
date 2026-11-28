"""Settings: the x.com session (cookies, bearer token), from ``.env`` files, the environment or a browser.

Lookup order for the ``.env`` file: ``$XSCRAPE_ENV_FILE``, ``./.env``, ``~/.config/xscrape/.env``.
Real environment variables always win. Without ``XSCRAPE_COOKIES``, the cookies are read from a browser: Chrome,
then Firefox by default (``auto``).

The project was called x-cli: its ``X_CLI_*`` variables are still read (``XSCRAPE_*`` win), with a warning, and its
``~/.config/x-cli`` and ``~/.cache/x-cli`` folders are renamed to the new ones on first use.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from xscrape.errors import ConfigError

log = logging.getLogger(__name__)

PREFIX = "XSCRAPE_"
OLD_PREFIX = "X_CLI_"  # the variables of x-cli, the former name of the project
CONFIG_DIR = Path.home() / ".config" / "xscrape"
CACHE_DIR = Path.home() / ".cache" / "xscrape"  # the SQLite cache of users; $XSCRAPE_CACHE_DIR overrides it
OLD_CONFIG_DIR = Path.home() / ".config" / "x-cli"
OLD_CACHE_DIR = Path.home() / ".cache" / "x-cli"
_warned: set[str] = set()
BROWSERS = ("firefox", "chrome", "chromium", "brave", "edge", "opera", "vivaldi", "librewolf", "safari")
AUTO_BROWSERS = ("chrome", "firefox")  # tried in this order by browser="auto"
REQUIRED_COOKIES = ("auth_token", "ct0")  # session, and the CSRF token echoed in x-csrf-token


def _parse_dotenv(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def dotenv_candidates() -> list[Path]:
    paths = []
    env_file = os.environ.get(f"{PREFIX}ENV_FILE") or os.environ.get(f"{OLD_PREFIX}ENV_FILE")
    if env_file:
        paths.append(Path(env_file))
    paths += [Path.cwd() / ".env", CONFIG_DIR / ".env"]
    return paths


def _ours(values: dict[str, str], where: str) -> dict[str, str]:
    """The ``XSCRAPE_*`` values of ``values``; an old ``X_CLI_*`` name counts as the new one when that is unset."""
    found = {k: v for k, v in values.items() if k.startswith(PREFIX)}
    for key, value in values.items():
        if key.startswith(OLD_PREFIX):
            new = PREFIX + key.removeprefix(OLD_PREFIX)
            found.setdefault(new, value)
            if key not in _warned:
                _warned.add(key)
                log.warning(
                    "%s (%s) is the old name of %s: rename it, the old names will stop working.", key, where, new
                )
    return found


def load_env() -> dict[str, str]:
    """The ``XSCRAPE_*`` values of the ``.env`` files and of the environment (the environment wins)."""
    migrate_old_dirs()
    env: dict[str, str] = {}
    for path in reversed(dotenv_candidates()):  # the first candidate has priority
        if path.is_file():
            env.update(_ours(_parse_dotenv(path.read_text(encoding="utf-8")), str(path)))
    env.update(_ours(dict(os.environ), "environment"))
    return env


def migrate_old_dirs() -> None:
    """Rename the folders of x-cli to those of xscrape, once: the cache and the saved operations are kept."""
    for old, new in ((OLD_CONFIG_DIR, CONFIG_DIR), (OLD_CACHE_DIR, CACHE_DIR)):
        if old.is_dir() and not new.exists():
            try:
                new.parent.mkdir(parents=True, exist_ok=True)
                old.rename(new)
            except OSError as exc:
                log.warning("Could not rename %s to %s: %s", old, new, exc)
            else:
                log.info("Renamed %s to %s (x-cli is now xscrape).", old, new)


def parse_cookies(raw: str) -> dict[str, str]:
    """Parse a ``name=value; name2=value2`` cookie string.

    Split by hand: ``http.cookies.SimpleCookie`` silently stops at the first value it does not accept (x.com sets
    ``g_state={"i_l":1,...}``), which loses every cookie after it, ``auth_token`` and ``ct0`` included.
    """
    cookies: dict[str, str] = {}
    for part in raw.split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name:
            cookies[name] = value.strip()
    return cookies


def browser_cookies(browser: str) -> dict[str, str]:
    """Read the x.com cookies of a browser installed on this machine."""
    import browser_cookie3  # slow to import: only when it is needed

    try:
        jar = getattr(browser_cookie3, browser)(domain_name="x.com")
    except Exception as exc:  # browser not installed, profile locked, keyring error...
        raise ConfigError(f"Could not read cookies from {browser}: {exc}") from exc
    return {c.name: c.value for c in jar if c.value is not None}


def session_cookies(browser: str = "auto") -> tuple[dict[str, str], str]:
    """The x.com cookies of ``browser``, and the name of the browser they come from.

    ``auto`` tries Chrome, then Firefox: the first one logged in to x.com (with ``auth_token`` and ``ct0``) wins.
    """
    if browser != "auto":
        return browser_cookies(browser), browser
    problems = []
    for name in AUTO_BROWSERS:
        try:
            cookies = browser_cookies(name)
        except ConfigError as exc:
            problems.append(str(exc))
            continue
        if all(cookies.get(cookie) for cookie in REQUIRED_COOKIES):
            if problems:
                log.info("%s; using the x.com session of %s.", "; ".join(problems), name)
            else:
                log.debug("x.com session read from %s", name)
            return cookies, name
        problems.append(f"{name} is not logged in to x.com")
    raise ConfigError(
        f"No x.com session in Chrome or Firefox ({'; '.join(problems)}). Log in to x.com in one of them, choose "
        "another browser with --browser, or run `xscrape config import-curl FILE` with a request copied from it.",
    )


@dataclass(frozen=True)
class Settings:
    cookies: dict[str, str] = field(default_factory=dict)
    bearer: str = ""  # empty: read from x.com's own script (see XClient)
    user_agent: str = ""  # empty: the one of the impersonated browser

    @property
    def csrf_token(self) -> str:
        return self.cookies.get("ct0", "")

    @classmethod
    def load(cls, browser: str = "auto") -> Settings:
        """The session: ``XSCRAPE_COOKIES`` if set, else the cookies of ``browser`` (``auto``: Chrome, then Firefox)."""
        env = load_env()
        if env.get("XSCRAPE_COOKIES"):
            cookies, source = parse_cookies(env["XSCRAPE_COOKIES"]), "XSCRAPE_COOKIES"
        else:
            cookies, source = session_cookies(browser)
        missing = [name for name in REQUIRED_COOKIES if not cookies.get(name)]
        if missing:
            raise ConfigError(
                f"No x.com session in {source} (missing cookie(s): {', '.join(missing)}). Log in to x.com in "
                "the browser, or run `xscrape config import-curl FILE` with a request copied from it.",
            )
        return cls(cookies=cookies, bearer=env.get("XSCRAPE_BEARER", ""), user_agent=env.get("XSCRAPE_USER_AGENT", ""))


def cache_path() -> Path:
    """The SQLite cache file: ``$XSCRAPE_CACHE_DIR/cache.db`` (environment or ``.env``), else ``~/.cache/xscrape``."""
    directory = load_env().get("XSCRAPE_CACHE_DIR")
    return (Path(directory).expanduser() if directory else CACHE_DIR) / "cache.db"


def ondemand_dir() -> Path:
    """Where x.com's ``ondemand.s`` script is kept between runs: ``ondemand/`` next to the cache database."""
    return cache_path().parent / "ondemand"
