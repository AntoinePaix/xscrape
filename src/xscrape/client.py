"""Async client for the x.com web app's API (``/i/api/graphql``), authenticated with the browser session."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import Counter
from collections.abc import AsyncGenerator
from collections.abc import Iterable
from contextlib import asynccontextmanager
from types import TracebackType
from typing import Any

from curl_cffi import requests as cffi
from curl_cffi.requests.exceptions import RequestException

from xscrape.config import Settings
from xscrape.errors import AuthError
from xscrape.errors import NotFoundError
from xscrape.errors import RateLimitError
from xscrape.errors import WebAppError
from xscrape.errors import XError
from xscrape.operations import Operation
from xscrape.proxies import ProxyPool
from xscrape.proxies import Rotation
from xscrape.proxies import mask_proxy
from xscrape.transaction import OndemandCache
from xscrape.transaction import TransactionIds
from xscrape.transaction import entry_url
from xscrape.transaction import id_script_url
from xscrape.transaction import startup_url

BASE = "https://x.com"
# The pages the bearer token and the transaction ids are read from, in the order they are tried. /i/jf/ still serves
# x.com's former web app (responsive-web), which names its main and ondemand.s scripts; /home and the other pages serve
# the new one (x-web), where the same data is found differently.
HOME_PAGES = (f"{BASE}/i/jf/", f"{BASE}/home")
RETRY_STATUSES = frozenset({500, 502, 503, 504})
RETRY_PAUSE = 2.0  # seconds before the first retry; doubled for each later one
MAX_RATE_LIMIT_WAIT = 15 * 60.0  # x.com rate-limit windows last 15 minutes
# The web app's bearer token is a constant of its main script.
MAIN_SCRIPT = re.compile(r'https://abs\.twimg\.com/responsive-web/client-web[^"\']*/main\.[0-9a-f]+\.js')
BEARER = re.compile(r'"(AAAAAAAAAAAAAAAAAAAAA[A-Za-z0-9%]{60,})"')

PAGE_BEARER = re.compile(r"Bearer (AAAAAAAAAAAAAAAAAAAAA[A-Za-z0-9%]{60,})")  # in the pages of the new web app

log = logging.getLogger(__name__)


class XClient:
    """Async client for x.com's GraphQL API, authenticated with the cookies of a logged-in session.

    Use it as ``async with XClient(Settings.load()) as x:``. Requests that fail with a network error or HTTP 5xx
    are sent again up to ``retries`` times; on HTTP 429 the client waits for the end of the rate-limit window
    (``x-rate-limit-reset``) when ``wait_on_rate_limit``. With ``proxies``, one proxy is used at a time and the
    next one takes over when it fails. Each GraphQL call carries an ``x-client-transaction-id`` header unless
    ``transaction_ids`` is false; with an ``ondemand_cache``, the ``ondemand.s`` script it needs is kept on disk
    between runs. ``session`` replaces the HTTP session (for tests).
    """

    def __init__(
        self,
        settings: Settings,
        *,
        impersonate: str = "chrome",
        timeout: float = 30.0,
        retries: int = 3,
        proxies: ProxyPool | Iterable[str] | None = None,
        wait_on_rate_limit: bool = True,
        language: str = "en",
        transaction_ids: bool = True,
        ondemand_cache: OndemandCache | None = None,
        session: Any = None,
    ) -> None:
        self.settings = settings
        self.retries = retries
        self.retry_pause = RETRY_PAUSE
        self.wait_on_rate_limit = wait_on_rate_limit
        self.language = language
        self.bearer = settings.bearer
        self.transaction_ids = transaction_ids
        self.ondemand_cache = ondemand_cache
        self._pages: dict[str, str] = {}  # the pages of HOME_PAGES already fetched
        self._transactions: TransactionIds | None = None
        # A logged-in session should keep one address: stick to a proxy until it fails.
        self.proxies = proxies if isinstance(proxies, ProxyPool) else ProxyPool(proxies or (), rotation=Rotation.sticky)
        if session is None:
            session = cffi.AsyncSession(impersonate=impersonate, timeout=timeout)
            for name, value in settings.cookies.items():
                session.cookies.set(name, value, domain=".x.com")
        self.session = session

    async def __aenter__(self) -> XClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.session.close()

    # ------------------------------------------------------------------ requests
    async def _send(self, method: str, url: str, **kwargs: Any) -> Any:
        """Send one request, trying again after a network error or HTTP 5xx, and waiting out HTTP 429."""
        failed: str | None = None
        attempt = 0
        while True:
            proxy = self.proxies.next(exclude=failed)
            if proxy:
                kwargs["proxy"] = proxy
            try:
                resp = await self.session.request(method, url, **kwargs)
            except RequestException as exc:
                self.proxies.report_failure(proxy)
                failed = proxy
                if attempt >= self.retries:
                    raise XError(f"Network error via {mask_proxy(proxy)}: {exc}") from exc
                log.warning(
                    "Network error via %s: %s, trying again (%d/%d)", mask_proxy(proxy), exc, attempt + 1, self.retries
                )
            else:
                log.debug("%s %s -> HTTP %s", method, url.split("?")[0], resp.status_code)
                if resp.status_code == 429:
                    await self._wait_rate_limit(resp)
                    continue  # waiting is not an attempt
                if resp.status_code not in RETRY_STATUSES or attempt >= self.retries:
                    self.proxies.report_success(proxy)
                    return resp
                log.warning("HTTP %s, trying again (%d/%d)", resp.status_code, attempt + 1, self.retries)
            await asyncio.sleep(self.retry_pause * 2**attempt)
            attempt += 1

    @asynccontextmanager
    async def stream(self, url: str) -> AsyncGenerator[Any, None]:
        """A streamed GET of a media file (pbs.twimg.com, video.twimg.com), through the current proxy.

        The response has ``status_code``, ``headers`` and ``aiter_content()``; it is closed on exit. Only network
        errors are reported to the proxy pool: the caller decides what to do with the status.
        """
        proxy = self.proxies.next()
        kwargs: dict[str, Any] = {"stream": True, "headers": {"referer": f"{BASE}/"}}
        if proxy:
            kwargs["proxy"] = proxy
        try:
            resp = await self.session.request("GET", url, **kwargs)
        except RequestException as exc:
            self.proxies.report_failure(proxy)
            raise XError(f"Network error via {mask_proxy(proxy)}: {exc}") from exc
        self.proxies.report_success(proxy)
        try:
            yield resp
        finally:
            await resp.aclose()

    async def _wait_rate_limit(self, resp: Any) -> None:
        reset = resp.headers.get("x-rate-limit-reset")
        wait = max(0.0, float(reset) - time.time()) + 1 if reset and reset.isdigit() else 60.0
        if not self.wait_on_rate_limit or wait > MAX_RATE_LIMIT_WAIT + 60:
            raise RateLimitError(f"Rate limited (HTTP 429): the window ends in {wait:.0f} s.")
        log.warning("Rate limited (HTTP 429): waiting %.0f s for the window to end.", wait)
        await asyncio.sleep(wait)

    def _headers(self, referer: str) -> dict[str, str]:
        headers = {
            "authorization": f"Bearer {self.bearer}",
            "x-csrf-token": self.settings.csrf_token,
            "x-twitter-auth-type": "OAuth2Session",
            "x-twitter-active-user": "yes",
            "x-twitter-client-language": self.language,
            "content-type": "application/json",
            "referer": referer,
        }
        if self.settings.user_agent:
            headers["user-agent"] = self.settings.user_agent
        return headers

    async def _page(self, url: str) -> str:
        """A page of ``HOME_PAGES`` (fetched once)."""
        if url not in self._pages:
            self._pages[url] = (await self._send("GET", url)).text or ""
        return self._pages[url]

    async def ensure_bearer(self) -> str:
        """The bearer token of the web app: from the settings, else read from x.com's pages or main script."""
        if self.bearer:
            return self.bearer
        for url in HOME_PAGES:
            page = await self._page(url)
            match = PAGE_BEARER.search(page)  # the new web app has it in the page
            script = MAIN_SCRIPT.search(page)
            if not match and script:
                match = BEARER.search((await self._send("GET", script.group(0))).text or "")
            if match:
                self.bearer = match.group(1)
                log.debug("Bearer token read from %s", url)
                return self.bearer
        raise XError("Could not find the bearer token of x.com's web app: set XSCRAPE_BEARER (see README).")

    async def ensure_transactions(self, *, fresh: bool = False) -> TransactionIds | None:
        """The generator of ``x-client-transaction-id`` values, built on first use from the first of ``HOME_PAGES``
        that allows it.

        The script it needs comes from ``ondemand_cache`` when it holds a recent copy, unless ``fresh``.
        """
        if self.transaction_ids and self._transactions is None:
            error: WebAppError | None = None
            for url in HOME_PAGES:
                try:
                    self._transactions = await self._build_transactions(await self._page(url), fresh=fresh)
                except WebAppError as exc:
                    log.debug("No transaction id from %s: %s", url, exc)
                    error = exc
                else:
                    log.debug("x-client-transaction-id generator ready, from %s", url)
                    return self._transactions
            if error:
                raise error
        return self._transactions

    async def _build_transactions(self, page: str, *, fresh: bool) -> TransactionIds:
        entry = entry_url(page)
        # the script is saved under the URL the page names: ondemand.s itself, or the entry script of the new app
        url = entry if entry and "ondemand.s" not in page else TransactionIds.ondemand_url(page)
        name = url.rsplit("/", 1)[-1]
        cache = self.ondemand_cache
        saved = None if fresh or cache is None else await cache.get(url)
        if saved is not None:
            try:
                transactions = TransactionIds(page, saved)
            except WebAppError:
                log.info("The saved %s is unusable, downloading it again", name)
            else:
                log.debug("%s from the cache", name)
                return transactions
        script = await self._new_app_script(url) if url == entry else await self._script(url)
        transactions = TransactionIds(page, script)
        if cache is not None:
            await cache.put(url, script)
        return transactions

    async def _script(self, url: str) -> str:
        return (await self._send("GET", url)).text or ""

    async def _new_app_script(self, entry: str) -> str:
        """The script that replaces ``ondemand.s`` in x.com's new web app, found from its entry script."""
        startup = startup_url(entry, await self._script(entry))
        return await self._script(id_script_url(startup, await self._script(startup)))

    async def graphql(self, operation: Operation, variables: dict[str, Any], *, referer: str = BASE) -> dict[str, Any]:
        """Call a GraphQL operation and return its decoded ``data``."""
        await self.ensure_bearer()
        resp = await self._call(operation, variables, referer)
        if resp.status_code == 404 and self._transactions is not None:
            # A new x.com build changes the transaction-id key: reload it once before giving up.
            log.info("%s: HTTP 404, reloading x.com's home page for a fresh x-client-transaction-id", operation.name)
            self._pages.clear()
            self._transactions = None
            await self.ensure_transactions(fresh=True)  # not the saved ondemand.s: it may be what failed
            resp = await self._call(operation, variables, referer)
        return self._decode(resp, operation.name)

    async def _call(self, operation: Operation, variables: dict[str, Any], referer: str) -> Any:
        url = BASE + operation.path
        headers = self._headers(referer)
        transactions = await self.ensure_transactions()
        if transactions:
            headers["x-client-transaction-id"] = transactions.generate(operation.method, operation.path)
        if operation.method == "POST":
            return await self._send("POST", url, json=operation.body(variables), headers=headers)
        return await self._send("GET", url, params=operation.payload(variables), headers=headers)

    @staticmethod
    def _decode(resp: Any, name: str) -> dict[str, Any]:
        status = resp.status_code
        if status in (401, 403):
            raise AuthError(
                f"{name}: HTTP {status}. The session is not accepted: log in to x.com in the browser again, "
                "or refresh the cookies with `xscrape config import-curl FILE`.",
            )
        if status == 404:
            raise NotFoundError(
                f"{name}: HTTP 404. The query id may be outdated (import a fresh request with "
                "`xscrape config import-curl FILE`), or x.com refused the x-client-transaction-id.",
            )
        try:
            payload = resp.json()
        except ValueError:
            raise XError(f"{name}: HTTP {status}, the answer is not JSON.") from None
        if status >= 400 or not isinstance(payload, dict):
            raise XError(f"{name}: HTTP {status}: {str(payload)[:200]}")
        errors = payload.get("errors") or []
        if errors and not payload.get("data"):
            messages = "; ".join(str(e.get("message")) for e in errors)
            raise XError(f"{name}: {messages}")
        # Partial answers: some fields failed, the rest is usable. x.com often repeats one error for every item.
        for message, count in Counter(str(e.get("message")) for e in errors).items():
            log.warning("%s: %s%s", name, message, f" ({count} times)" if count > 1 else "")
        return payload.get("data") or {}
