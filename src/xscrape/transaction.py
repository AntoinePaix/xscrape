"""The ``x-client-transaction-id`` header: x.com answers HTTP 404 to some GraphQL calls (search...) without it.

The web app signs each request with a value computed from the method, the path, the time, a key of the home page
(``<meta name="twitter-site-verification">``), an animation drawn in the home page's SVGs, and indices read from
its ``ondemand.s`` script. The computation is done by the XClientTransaction library
(https://github.com/iSarabjitDhiman/XClientTransaction); xscrape only fetches its inputs, through its own session.

The ``ondemand.s`` script can be kept on disk between runs (:class:`OndemandCache`): its URL names its content
(``ondemand.s.<hash>a.js``), so a saved copy is valid until x.com names another one; it is still downloaded again
after ``max_age`` (24 hours by default). The home page is always fetched: it names the current script, and holds
the key the ids are computed from.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiofiles
import bs4
from x_client_transaction import ClientTransaction
from x_client_transaction.utils import get_ondemand_file_url

from xscrape.errors import XError

log = logging.getLogger(__name__)
ONDEMAND_MAX_AGE = 24 * 3600.0  # seconds
ONDEMAND_NAME = re.compile(r"^ondemand\.s\.[0-9a-f]+a?\.js$")


class TransactionIds:
    """Generates ``x-client-transaction-id`` values from x.com's home page and its ``ondemand.s`` script."""

    def __init__(self, home_html: str, ondemand_js: str) -> None:
        try:
            self._ct = ClientTransaction(_soup(home_html), ondemand_js)
        except Exception as exc:  # the library raises bare Exceptions, IndexErrors... when x.com changes
            raise XError(f"Cannot compute x-client-transaction-id from x.com's home page: {exc}") from exc

    @staticmethod
    def ondemand_url(home_html: str) -> str:
        """URL of the ``ondemand.s`` script named by the home page."""
        try:
            return get_ondemand_file_url(_soup(home_html))
        except (AttributeError, IndexError) as exc:  # a regex did not match
            raise XError(
                "Cannot find the ondemand.s script in x.com's pages: x.com has probably changed its web app. Look for "
                "a newer version of xscrape (https://github.com/AntoinePaix/xscrape/issues).",
            ) from exc

    def generate(self, method: str, path: str) -> str:
        return self._ct.generate_transaction_id(method=method.upper(), path=path)


def _soup(html: str) -> bs4.BeautifulSoup:
    return bs4.BeautifulSoup(html, "html.parser")


class OndemandCache:
    """Copies of x.com's ``ondemand.s`` script in ``directory``, reused for ``max_age`` seconds.

    A copy is stored under the script's own file name. Saving a script deletes the copies of older ones. Reading and
    writing never fail a run: a broken cache is only a missed shortcut.
    """

    def __init__(self, directory: Path, max_age: float = ONDEMAND_MAX_AGE) -> None:
        self.directory = directory
        self.max_age = max_age

    def path(self, url: str) -> Path | None:
        """Where the script of ``url`` is kept; None for a URL of an unexpected shape (not cached)."""
        name = urlsplit(url).path.rsplit("/", 1)[-1]
        return self.directory / name if ONDEMAND_NAME.match(name) else None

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
            for old in self.directory.glob("ondemand.s.*.js"):
                if old != path:
                    old.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Could not save %s: %s", path, exc)
            with contextlib.suppress(OSError):  # the folder itself may be what is broken
                part.unlink(missing_ok=True)

    def clear(self) -> int:
        """Delete every saved script; the number deleted."""
        removed = 0
        for old in self.directory.glob("ondemand.s.*.js*"):
            old.unlink(missing_ok=True)
            removed += 1
        return removed
