"""Async client for the x.com web app's API (``/i/api/graphql``), authenticated with the browser session."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Iterable
from types import TracebackType
from typing import Any

from curl_cffi import requests as cffi
from curl_cffi.requests.exceptions import RequestException

from x_cli.config import Settings
from x_cli.errors import AuthError
from x_cli.errors import NotFoundError
from x_cli.errors import RateLimitError
from x_cli.errors import XError
from x_cli.operations import Operation
from x_cli.proxies import ProxyPool
from x_cli.proxies import Rotation
from x_cli.proxies import mask_proxy

BASE = "https://x.com"
RETRY_STATUSES = frozenset({500, 502, 503, 504})
RETRY_PAUSE = 2.0  # seconds before the first retry; doubled for each later one
MAX_RATE_LIMIT_WAIT = 15 * 60.0  # x.com rate-limit windows last 15 minutes
# The web app's bearer token is a constant of its main script.
MAIN_SCRIPT = re.compile(r'https://abs\.twimg\.com/responsive-web/client-web[^"\']*/main\.[0-9a-f]+\.js')
BEARER = re.compile(r'"(AAAAAAAAAAAAAAAAAAAAA[A-Za-z0-9%]{60,})"')

log = logging.getLogger(__name__)


class XClient:
    """Async client for x.com's GraphQL API, authenticated with the cookies of a logged-in session.

    Use it as ``async with XClient(Settings.load()) as x:``. Requests that fail with a network error or HTTP 5xx
    are sent again up to ``retries`` times; on HTTP 429 the client waits for the end of the rate-limit window
    (``x-rate-limit-reset``) when ``wait_on_rate_limit``. With ``proxies``, one proxy is used at a time and the
    next one takes over when it fails. ``session`` replaces the HTTP session (for tests).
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
        session: Any = None,
    ) -> None:
        self.settings = settings
        self.retries = retries
        self.retry_pause = RETRY_PAUSE
        self.wait_on_rate_limit = wait_on_rate_limit
        self.language = language
        self.bearer = settings.bearer
        # A logged-in session should keep one address: stick to a proxy until it fails.
        self.proxies = proxies if isinstance(proxies, ProxyPool) else ProxyPool(proxies or (), rotation=Rotation.sticky)
        if session is None:
            session = cffi.AsyncSession(impersonate=impersonate, timeout=timeout)  # type: ignore[arg-type]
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

    async def ensure_bearer(self) -> str:
        """The bearer token of the web app: from the settings, else read from x.com's main script."""
        if self.bearer:
            return self.bearer
        home = await self._send("GET", f"{BASE}/home")
        script = MAIN_SCRIPT.search(home.text or "")
        if not script:
            raise XError("Could not find the main script of x.com: set X_CLI_BEARER (see README).")
        match = BEARER.search((await self._send("GET", script.group(0))).text or "")
        if not match:
            raise XError("Could not find the bearer token in x.com's main script: set X_CLI_BEARER (see README).")
        self.bearer = match.group(1)
        log.debug("Bearer token read from %s", script.group(0))
        return self.bearer

    async def graphql(self, operation: Operation, variables: dict[str, Any], *, referer: str = BASE) -> dict[str, Any]:
        """Call a GraphQL operation and return its decoded ``data``."""
        await self.ensure_bearer()
        url = BASE + operation.path
        headers = self._headers(referer)
        if operation.method == "POST":
            resp = await self._send("POST", url, json=operation.body(variables), headers=headers)
        else:
            resp = await self._send("GET", url, params=operation.payload(variables), headers=headers)
        return self._decode(resp, operation.name)

    @staticmethod
    def _decode(resp: Any, name: str) -> dict[str, Any]:
        status = resp.status_code
        if status in (401, 403):
            raise AuthError(
                f"{name}: HTTP {status}. The session is not accepted: log in to x.com in the browser again, "
                "or refresh the cookies with `x-cli config import-curl FILE`.",
            )
        if status == 404:
            raise NotFoundError(f"{name}: HTTP 404. The query id may be outdated: import a fresh request.")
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
        for error in errors:  # partial answers: some fields failed, the rest is usable
            log.warning("%s: %s", name, error.get("message"))
        return payload.get("data") or {}
