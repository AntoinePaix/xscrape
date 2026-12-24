"""Communities: their description, tweets and members, as on the page of a community."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from collections.abc import Callable
from typing import Any

from xscrape import operations
from xscrape.client import BASE
from xscrape.client import XClient
from xscrape.errors import NotFoundError
from xscrape.models import Community
from xscrape.models import Tweet
from xscrape.models import User
from xscrape.parser import parse_community
from xscrape.timelines import dig
from xscrape.timelines import paginate

COMMUNITY_URL = re.compile(r"/communities/(\d+)")
PAGE_SIZE = 20  # what the web app asks for


def community_id(value: str | Community) -> str:
    """The id of a community given as a ``Community``, an id or a URL (``https://x.com/i/communities/1234``)."""
    if isinstance(value, Community):
        return value.id
    value = value.strip()
    if value.isdigit():
        return value
    match = COMMUNITY_URL.search(value)
    if not match:
        raise ValueError(f"not a community id or URL: {value!r}")
    return match.group(1)


async def get_community(client: XClient, community: str) -> Community:
    """A community by id or URL; ``NotFoundError`` if it does not exist or is not visible."""
    cid = community_id(community)
    operation = operations.get("CommunityByRestId")
    data = await client.graphql(operation, {**operation.variables, "communityId": cid}, referer=_page(cid))
    found = parse_community(dig(data, "community_results_by_rest_id", "result"))
    if found is None:
        raise _not_found(cid)
    return found


async def community_tweets(
    client: XClient, community: str | Community, *, query: str | None = None, limit: int | None = None
) -> AsyncIterator[Tweet]:
    """Yield the tweets of a community, newest first after the pinned one; with ``query``, those that match it."""
    cid = community_id(community)
    if query is None:
        operation, which, extra = operations.get("communityTimelineQuery"), "community_timeline", {}
    else:
        operation, which = operations.get("searchCommunityPostsQuery"), "community_filtered_timeline"
        extra = {"query": query}
    async for tweet in paginate(
        client,
        operation,
        {**operation.variables, "communityId": cid, "count": PAGE_SIZE, **extra},
        timeline=_timeline(cid, which),
        pick=lambda page: page.tweets,
        limit=limit,
        referer=_page(cid),
    ):
        yield tweet


async def community_members(
    client: XClient, community: str | Community, *, limit: int | None = None
) -> AsyncIterator[User]:
    """Yield the members of a community (without their follower counts: see ``get_users``)."""
    cid = community_id(community)
    operation = operations.get("communityMembersQuery")
    async for account in paginate(
        client,
        operation,
        {**operation.variables, "communityId": cid, "count": PAGE_SIZE},
        timeline=_timeline(cid, "members_timeline"),
        pick=lambda page: page.users,
        limit=limit,
        referer=f"{_page(cid)}/members",
    ):
        yield account


def _timeline(cid: str, which: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def find(data: dict[str, Any]) -> dict[str, Any]:
        timeline = dig(data, "community_results_by_rest_id", "result", which, "timeline")
        if timeline is None:
            raise _not_found(cid)
        return timeline

    return find


def _page(cid: str) -> str:
    return f"{BASE}/i/communities/{cid}"


def _not_found(cid: str) -> NotFoundError:
    return NotFoundError(f"Community {cid}: not found, or not visible to this session.")
