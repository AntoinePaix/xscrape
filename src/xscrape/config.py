"""Settings: the x.com session (cookies, bearer token), from ``.env`` files, the environment or a browser.

Lookup order for the ``.env`` file: ``$XSCRAPE_ENV_FILE``, ``./.env``, ``~/.config/xscrape/.env``.
Real environment variables always win. Without ``XSCRAPE_COOKIES``, the cookies are read from a browser: by default
(``auto``) the first one of ``BROWSERS`` logged in to x.com, the most used browsers first.
"""

from __future__ import annotations

import difflib
import logging
import os
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from xscrape.errors import ConfigError

log = logging.getLogger(__name__)

PREFIX = "XSCRAPE_"
CONFIG_DIR = Path.home() / ".config" / "xscrape"
CACHE_DIR = Path.home() / ".cache" / "xscrape"  # the SQLite cache of users; $XSCRAPE_CACHE_DIR overrides it
# The browsers whose cookies browser-cookie3 can read, the most used first (approximate share of desktop browsers):
# browser="auto" tries them in this order. Not lynx and w3m: without JavaScript, nobody is logged in to x.com there.
BROWSERS = (
    "chrome",
    "edge",
    "safari",
    "firefox",
    "opera",
    "brave",
    "opera_gx",
    "arc",
    "vivaldi",
    "chromium",
    "librewolf",
)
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
    if os.environ.get(f"{PREFIX}ENV_FILE"):
        paths.append(Path(os.environ[f"{PREFIX}ENV_FILE"]))
    paths += [Path.cwd() / ".env", CONFIG_DIR / ".env"]
    return paths


def load_env() -> dict[str, str]:
    """The ``XSCRAPE_*`` values of the ``.env`` files and of the environment (the environment wins)."""
    env: dict[str, str] = {}
    for path in reversed(dotenv_candidates()):  # the first candidate has priority
        if path.is_file():
            env.update(_parse_dotenv(path.read_text(encoding="utf-8")))
    env.update({k: v for k, v in os.environ.items() if k.startswith(PREFIX)})
    return env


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


def check_browser(browser: str) -> str:
    """The name of ``browser`` as ``BROWSERS`` writes it (``Opera-GX`` gives ``opera_gx``), or ``auto``.

    ``ConfigError`` for another name, with the closest known one when it looks like a typo.
    """
    name = browser.strip().lower().replace("-", "_").replace(" ", "_")
    if name == "auto" or name in BROWSERS:
        return name
    close = difflib.get_close_matches(name, ("auto", *BROWSERS), n=1, cutoff=0.6)
    hint = f" (did you mean {close[0]}?)" if close else ""
    raise ConfigError(
        f"Unknown browser {browser!r}{hint}. Choose auto (the first browser logged in to x.com, the most used "
        f"first) or one of: {', '.join(BROWSERS)}.",
    )


def browser_cookies(browser: str) -> dict[str, str]:
    """Read the x.com cookies of a browser installed on this machine (one of ``BROWSERS``)."""
    browser = check_browser(browser)
    if browser == "auto":
        raise ConfigError("browser_cookies() reads one browser: use session_cookies() for auto.")
    import browser_cookie3  # slow to import: only when it is needed

    try:
        jar = getattr(browser_cookie3, browser)(domain_name="x.com")
    except Exception as exc:  # browser not installed, profile locked, keyring error...
        raise ConfigError(f"Could not read cookies from {browser}: {exc}") from exc
    return {c.name: c.value for c in jar if c.value is not None}


def session_cookies(browser: str = "auto") -> tuple[dict[str, str], str]:
    """The x.com cookies of ``browser``, and the name of the browser they come from.

    ``auto`` tries every browser of ``BROWSERS``, the most used first: the first one logged in to x.com (with
    ``auth_token`` and ``ct0``) wins. A browser that is not installed is skipped silently; one that is installed
    but cannot be read (a locked keyring...) is reported.
    """
    browser = check_browser(browser)
    if browser != "auto":
        return browser_cookies(browser), browser
    missing: list[str] = []  # not installed, or no cookie file
    logged_out: list[str] = []  # readable, without an x.com session
    errors: list[str] = []  # installed, but could not be read
    for name in BROWSERS:
        try:
            cookies = browser_cookies(name)
        except ConfigError as exc:
            if _not_installed(exc.__cause__ or exc):
                missing.append(name)
            else:
                errors.append(f"{name}: {exc.__cause__ or exc}")
            continue
        if all(cookies.get(cookie) for cookie in REQUIRED_COOKIES):
            if errors:
                log.info("Using the x.com session of %s (could not read %s).", name, "; ".join(errors))
            else:
                log.debug("x.com session read from %s (not installed: %s)", name, ", ".join(missing) or "none")
            return cookies, name
        logged_out.append(name)
    found = []
    if logged_out:
        found.append(f"not logged in to x.com: {', '.join(logged_out)}")
    if errors:
        found.append(f"could not be read: {'; '.join(errors)}")
    found.append(f"not installed: {', '.join(missing)}" if missing else "every browser is installed")
    raise ConfigError(
        f"No x.com session in a browser ({'. '.join(found)}). Log in to x.com in one of them, choose a browser "
        "with --browser, or run `xscrape config import-curl FILE` with a request copied from it.",
    )


def _not_installed(error: BaseException) -> bool:
    """Whether a browser-cookie3 error means "this browser is not on this machine" rather than a real failure."""
    reason = str(error).lower()
    if isinstance(error, TypeError) and "nonetype" in reason:
        return True  # a browser without a known cookie path on this system (Arc on Linux...)
    markers = ("failed to find", "can not find", "could not find", "not found", "no such file", "unsupported operating")
    return any(marker in reason for marker in markers)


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
