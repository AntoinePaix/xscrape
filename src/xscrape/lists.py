"""The tweets (``ListLatestTweetsTimeline``), members and subscribers of a list, as on the page of a list."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

from xscrape import operations
from xscrape.client import BASE
from xscrape.client import XClient
from xscrape.errors import NotFoundError
from xscrape.models import Tweet
from xscrape.models import TwitterList
from xscrape.models import User
from xscrape.timelines import dig
from xscrape.timelines import paginate

LIST_URL = re.compile(r"/lists/(\d+)")
PAGE_SIZE = 20  # what the web app asks for (x.com sends more)


def list_id(value: str | TwitterList) -> str:
    """The id of a list given as a ``TwitterList``, an id or a URL (``https://x.com/i/lists/1234``)."""
    if isinstance(value, TwitterList):
        return value.id
    value = value.strip()
    if value.isdigit():
        return value
    match = LIST_URL.search(value)
    if not match:
        raise ValueError(f"not a list id or URL: {value!r}")
    return match.group(1)


async def list_tweets(
    client: XClient, twitter_list: str | TwitterList, *, limit: int | None = None
) -> AsyncIterator[Tweet]:
    """Yield the tweets of the members of a list, newest first, with the tweets they answer or quote in context.

    A private list is only visible to its owner and its followers.
    """
    lid = list_id(twitter_list)
    operation = operations.get("ListLatestTweetsTimeline")
    async for tweet in paginate(
        client,
        operation,
        {**operation.variables, "listId": lid, "count": PAGE_SIZE},
        timeline=lambda data: _timeline(data, lid),
        pick=lambda page: page.tweets,
        limit=limit,
        referer=f"{BASE}/i/lists/{lid}",
    ):
        yield tweet


def _timeline(data: dict, lid: str) -> dict:
    timeline = dig(data, "list", "tweets_timeline", "timeline")
    if timeline is None:  # x.com answers {"list": {"tweets_timeline": {}}} for a list it does not show
        raise NotFoundError(f"List {lid}: not found, or private.")
    return timeline


def list_members(client: XClient, twitter_list: str | TwitterList, *, limit: int | None = None) -> AsyncIterator[User]:
    """Yield the accounts whose tweets a list shows (without their follower counts: see ``get_users``)."""
    return _accounts(client, twitter_list, "listMembersQuery", "members", limit)


def list_subscribers(
    client: XClient, twitter_list: str | TwitterList, *, limit: int | None = None
) -> AsyncIterator[User]:
    """Yield the accounts that follow a list (without their follower counts: see ``get_users``)."""
    return _accounts(client, twitter_list, "listSubscribersQuery", "subscribers", limit)


async def _accounts(
    client: XClient, twitter_list: str | TwitterList, name: str, which: str, limit: int | None
) -> AsyncIterator[User]:
    lid = list_id(twitter_list)
    operation = operations.get(name)

    def timeline(data: dict) -> dict:
        found = dig(data, "list_by_rest_id_v2", f"{which}_timeline", "timeline")
        if found is None:
            raise NotFoundError(f"List {lid}: not found, or private.")
        return found

    async for account in paginate(
        client,
        operation,
        {**operation.variables, "listId": lid, "count": PAGE_SIZE},
        timeline=timeline,
        pick=lambda page: page.users,
        limit=limit,
        referer=f"{BASE}/i/lists/{lid}/{which}",
    ):
        yield account
