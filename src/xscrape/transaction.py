"""The ``x-client-transaction-id`` header: x.com answers HTTP 404 to some GraphQL calls (search...) without it.

The web app signs each request with a value computed from the method, the path, the time, a key of the home page
(``<meta name="twitter-site-verification">``), an animation drawn in the home page's SVGs, and indices read from
its ``ondemand.s`` script. The computation is done by the XClientTransaction library
(https://github.com/iSarabjitDhiman/XClientTransaction); xscrape only fetches its inputs, through its own session.

The ``ondemand.s`` script can be kept on disk between runs (:class:`OndemandCache`): its URL names its content
(``ondemand.s.<hash>a.js``), so a saved copy is valid until x.com names another one; it is still downloaded again
after ``max_age`` (24 hours by default). The home page is always fetched: it names the current script, and holds
the key the ids are computed from.

x.com's new web app has no ``ondemand.s``: the same indices are in a script found from its entry script (see
``ENTRY_SCRIPT``). It is the fallback, for when x.com stops serving the former app.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time
from pathlib import Path
from urllib.parse import urljoin
from urllib.parse import urlsplit

import aiofiles
import bs4
from x_client_transaction import ClientTransaction
from x_client_transaction.utils import get_ondemand_file_url

from xscrape.errors import WebAppError

log = logging.getLogger(__name__)
ONDEMAND_MAX_AGE = 24 * 3600.0  # seconds
SAVED_NAME = re.compile(r"^(?:ondemand\.s\.[0-9a-f]+a?|entry-client-[\w-]+)\.js$")
# x.com's new web app (x-web): its page names the entry script, which names the startup script, whose only
# `import("./<name>.js").then(e => e.default())` is the script that replaces ondemand.s, under a meaningless name.
ENTRY_SCRIPT = re.compile(r"https://abs\.twimg\.com/x-web/x-web/entry-client-[\w-]+\.js")
STARTUP_SCRIPT = re.compile(r"assets/startup-dynamic-[\w-]+\.js")
ID_SCRIPT = re.compile(r"""import\(["'`]\./([\w-]+\.js)["'`]\)\.then\((\w+)=>\2\.default\(\)\)""")


class TransactionIds:
    """Generates ``x-client-transaction-id`` values from x.com's home page and its ``ondemand.s`` script."""

    def __init__(self, home_html: str, ondemand_js: str) -> None:
        try:
            self._ct = ClientTransaction(_frames_only(_soup(home_html)), ondemand_js)
        except Exception as exc:  # the library raises bare Exceptions, IndexErrors... when x.com changes
            raise WebAppError(f"Cannot compute x-client-transaction-id from x.com's home page: {exc}") from exc

    @staticmethod
    def ondemand_url(home_html: str) -> str:
        """URL of the ``ondemand.s`` script named by the home page."""
        try:
            return get_ondemand_file_url(_soup(home_html))
        except (AttributeError, IndexError) as exc:  # a regex did not match
            raise WebAppError(
                "Cannot find the ondemand.s script in x.com's pages: x.com has probably changed its web app. Look for "
                "a newer version of xscrape (https://github.com/AntoinePaix/xscrape/issues).",
            ) from exc

    def generate(self, method: str, path: str) -> str:
        return self._ct.generate_transaction_id(method=method.upper(), path=path)


def _soup(html: str) -> bs4.BeautifulSoup:
    return bs4.BeautifulSoup(html, "html.parser")


def _frames_only(soup: bs4.BeautifulSoup) -> bs4.BeautifulSoup:
    """Keep the ids of the animation frames (``loading-x-anim-0`` to ``-3``) only: the library takes every
    ``loading-x-anim*`` element for a frame, and the new web app also has ``loading-x-anim-css`` and ``-svgs``."""
    for element in soup.select("[id^='loading-x-anim']"):
        if not re.fullmatch(r"loading-x-anim-\d+", str(element["id"])):
            del element["id"]
    return soup


def entry_url(home_html: str) -> str | None:
    """URL of the entry script of x.com's new web app, or None if the page is not one of this app."""
    match = ENTRY_SCRIPT.search(home_html)
    return match.group(0) if match else None


def startup_url(entry: str, entry_js: str) -> str:
    """URL of the startup script named by the entry script (``entry`` is the URL of the latter)."""
    match = STARTUP_SCRIPT.search(entry_js)
    if not match:
        raise WebAppError("Cannot find the startup script in x.com's new web app.")
    return urljoin(entry, match.group(0))


def id_script_url(startup: str, startup_js: str) -> str:
    """URL of the script that replaces ``ondemand.s`` in the new web app, named by its startup script."""
    match = ID_SCRIPT.search(startup_js)
    if not match:
        raise WebAppError("Cannot find the transaction-id script in x.com's new web app.")
    return urljoin(startup, match.group(1))


class OndemandCache:
    """Copies of x.com's ``ondemand.s`` script in ``directory``, reused for ``max_age`` seconds.

    A copy is stored under the script's own file name; for x.com's new web app, under the name of its entry script,
    which changes with each build and leads to the script. Saving a script deletes the copies of older ones. Reading and
    writing never fail a run: a broken cache is only a missed shortcut.
    """

    def __init__(self, directory: Path, max_age: float = ONDEMAND_MAX_AGE) -> None:
        self.directory = directory
        self.max_age = max_age

    def path(self, url: str) -> Path | None:
        """Where the script of ``url`` is kept; None for a URL of an unexpected shape (not cached)."""
        name = urlsplit(url).path.rsplit("/", 1)[-1]
        return self.directory / name if SAVED_NAME.match(name) else None

    async def get(self, url: str) -> str | None:
        """The saved script of ``url``, or None if it is missing, empty or older than ``max_age``."""
        path = self.path(url)
        try:
            if path is None or time.time() - path.stat().st_mtime > self.max_age:
                return None
            async with aiofiles.open(path, encoding="utf-8") as file:
                text = await file.read()
        except OSError:
            return None
        return text or None

    async def put(self, url: str, text: str) -> None:
        """Save the script of ``url`` (and delete the copies of the other ones)."""
        path = self.path(url)
        if path is None or not text:
            return
        part = path.with_name(path.name + ".part")
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            async with aiofiles.open(part, "w", encoding="utf-8") as file:
                await file.write(text)
            part.replace(path)
            for old in self.files():
                if old != path:
                    old.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Could not save %s: %s", path, exc)
            with contextlib.suppress(OSError):  # the folder itself may be what is broken
                part.unlink(missing_ok=True)

    def files(self) -> list[Path]:
        """The saved scripts."""
        return sorted(path for path in self.directory.glob("*.js") if SAVED_NAME.match(path.name))

    def clear(self) -> int:
        """Delete every saved script; the number deleted."""
        saved = self.files()
        for path in saved:
            path.unlink(missing_ok=True)
        return len(saved)
