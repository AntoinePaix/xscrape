"""Page through a GraphQL timeline (search, user tweets...) by its bottom cursor."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from collections.abc import Callable
from typing import Any
from typing import TypeVar

from xscrape.client import XClient
from xscrape.models import Tweet
from xscrape.models import TwitterList
from xscrape.models import User
from xscrape.operations import Operation
from xscrape.parser import Page
from xscrape.parser import parse_timeline

log = logging.getLogger(__name__)
T = TypeVar("T", Tweet, User, TwitterList)
MAX_IDLE_PAGES = 3


async def paginate(
    client: XClient,
    operation: Operation,
    variables: dict[str, Any],
    *,
    timeline: Callable[[dict[str, Any]], dict[str, Any]],
    pick: Callable[[Page], list[T]],
    limit: int | None = None,
    referer: str,
) -> AsyncIterator[T]:
    """Yield the new results of each page (``pick``), following the cursor.

    ``timeline`` finds the timeline object in the ``data`` of an answer. It stops after ``limit`` results, at a page
    without entries (the pinned tweet aside) or without a new cursor (the end of what x.com serves), or after
    ``MAX_IDLE_PAGES`` pages in a row with no new result (``pick`` may leave some items out: a page of them alone
    does not end the timeline).
    """
    variables = {k: v for k, v in variables.items() if k != "cursor"}  # an imported example may hold an old one
    seen: set[str] = set()
    page_number = idle = 0
    while True:
        page = parse_timeline(timeline(await client.graphql(operation, variables, referer=referer)) or {})
        page_number += 1
        new = [item for item in pick(page) if item.id not in seen]
        log.debug("%s, page %d: %d new result(s)", operation.name, page_number, len(new))
        for item in new:
            seen.add(item.id)
            yield item
            if limit is not None and len(seen) >= limit:
                return
        idle = 0 if new else idle + 1
        if not page.entries or idle >= MAX_IDLE_PAGES or not page.cursor or page.cursor == variables.get("cursor"):
            return
        variables["cursor"] = page.cursor


def dig(data: Any, *keys: str) -> Any:
    """``data[k1][k2]...``, or None where a level is missing."""
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data
