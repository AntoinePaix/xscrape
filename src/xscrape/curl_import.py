"""Read a request copied from the browser ("Copy as cURL"): the session, and the GraphQL operation it calls."""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs
from urllib.parse import urlsplit

from xscrape.errors import ConfigError
from xscrape.operations import Operation

GRAPHQL_PATH = re.compile(r"/i/api/graphql/(?P<query_id>[\w-]+)/(?P<name>\w+)")


@dataclass
class CurlRequest:
    url: str = ""
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)  # lower-case names
    cookies: list[str] = field(default_factory=list)
    data: str = ""


def parse_curl(text: str) -> CurlRequest:
    """Split a curl command (bash or "Copy as cURL (POSIX)") into its URL, method, headers, cookies and body."""
    try:
        tokens = shlex.split(text.replace("\\\n", " "))
    except ValueError as exc:
        raise ConfigError(f"Cannot parse the curl command: {exc}") from None
    request = CurlRequest()
    it = iter(tokens)
    for token in it:
        if token in ("-H", "--header"):
            name, _, value = next(it, "").partition(":")
            name, value = name.strip().lower(), value.strip()
            if name == "cookie":
                request.cookies.append(value)
            else:
                request.headers[name] = value
        elif token in ("-b", "--cookie"):
            request.cookies.append(next(it, "").strip())
        elif token in ("-X", "--request"):
            request.method = next(it, "GET").upper()
        elif token in ("-d", "--data", "--data-raw", "--data-binary", "--data-ascii"):
            request.data = next(it, "")
            if request.method == "GET":
                request.method = "POST"
        elif token.startswith(("http://", "https://")):
            request.url = token
    if not request.url:
        raise ConfigError("No URL found in the curl command.")
    return request


def credentials(request: CurlRequest) -> dict[str, str]:
    """The ``XSCRAPE_*`` settings of the request: cookies, bearer token and user agent."""
    found: dict[str, str] = {}
    cookies = "; ".join(c.strip("; ") for c in request.cookies if c)
    if not cookies:
        raise ConfigError("No cookie found in the curl command (-H 'cookie: …' or -b).")
    found["XSCRAPE_COOKIES"] = cookies
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        found["XSCRAPE_BEARER"] = auth.split(None, 1)[1]
    if request.headers.get("user-agent"):
        found["XSCRAPE_USER_AGENT"] = request.headers["user-agent"]
    return found


def operation(request: CurlRequest) -> Operation | None:
    """The GraphQL operation the request calls, or None if it is not a GraphQL call."""
    match = GRAPHQL_PATH.search(urlsplit(request.url).path)
    if not match:
        return None
    if request.method == "POST" and request.data:
        try:
            source: dict[str, Any] = json.loads(request.data)
        except ValueError as exc:
            raise ConfigError(f"The body of the request is not JSON: {exc}") from None
    else:
        query = parse_qs(urlsplit(request.url).query)
        try:
            source = {key: json.loads(values[0]) for key, values in query.items()}
        except ValueError as exc:
            raise ConfigError(f"A parameter of the request is not JSON: {exc}") from None
    return Operation(
        name=match["name"],
        query_id=match["query_id"],
        method=request.method,
        features=source.get("features") or {},
        field_toggles=source.get("fieldToggles") or {},
        variables=source.get("variables") or {},
    )


def update_env_file(path: Path, values: dict[str, str]) -> None:
    """Set ``values`` in a ``.env`` file, keeping its other lines (the file is created if missing, mode 600)."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    pending = dict(values)
    for i, line in enumerate(lines):
        key = line.partition("=")[0].strip()
        if key in pending:
            lines[i] = f'{key}="{pending.pop(key)}"'
    lines += [f'{key}="{value}"' for key, value in pending.items()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)
