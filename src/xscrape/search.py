"""Search tweets, people and lists, as the search page of the web app does (``SearchTimeline``), page after page."""

from __future__ import annotations

from collections.abc import AsyncIterator
from collections.abc import Callable
from enum import StrEnum
from urllib.parse import urlencode

from xscrape import operations
from xscrape.client import BASE
from xscrape.client import XClient
from xscrape.models import Tweet
from xscrape.models import TwitterList
from xscrape.models import User
from xscrape.parser import Page
from xscrape.timelines import T
from xscrape.timelines import dig
from xscrape.timelines import paginate

PAGE_SIZE = 20  # what the web app asks for


class Product(StrEnum):
    """The tabs of the search page."""

    top = "Top"
    latest = "Latest"
    people = "People"
    media = "Media"
    lists = "Lists"


TWEET_PRODUCTS = (Product.top, Product.latest, Product.media)
TAB = {Product.top: None, Product.latest: "live", Product.people: "user", Product.media: "media", Product.lists: "list"}


async def search(
    client: XClient,
    query: str,
    *,
    product: Product | str = Product.latest,
    limit: int | None = None,
) -> AsyncIterator[Tweet]:
    """Yield the tweets matching ``query`` (any x.com search syntax: ``from:``, ``since:``, ``lang:``, ``-filter:``...).

    ``product`` is the tab: top, latest or media. It stops after ``limit`` tweets, or when x.com sends no new tweet
    (searches end after a few hundred to a few thousand tweets).
    """
    product = Product(product)
    if product not in TWEET_PRODUCTS:
        raise ValueError(f"{product} is not a tab of tweets: use search_users or search_lists.")
    async for tweet in _search(client, query, product, limit, lambda page: page.tweets):
        yield tweet


async def search_users(client: XClient, query: str, *, limit: int | None = None) -> AsyncIterator[User]:
    """Yield the accounts matching ``query`` (the People tab)."""
    async for user in _search(client, query, Product.people, limit, lambda page: page.users):
        yield user


async def search_lists(client: XClient, query: str, *, limit: int | None = None) -> AsyncIterator[TwitterList]:
    """Yield the lists matching ``query`` (the Lists tab)."""
    async for twitter_list in _search(client, query, Product.lists, limit, lambda page: page.lists):
        yield twitter_list


async def _search(
    client: XClient,
    query: str,
    product: Product,
    limit: int | None,
    pick: Callable[[Page], list[T]],
) -> AsyncIterator[T]:
    operation = operations.get("SearchTimeline")
    variables = {
        **operation.variables,
        "rawQuery": query,
        "count": PAGE_SIZE,
        "querySource": "typed_query",
        "product": product.value,
    }
    tab = {"f": TAB[product]} if TAB[product] else {}
    async for item in paginate(
        client,
        operation,
        variables,
        timeline=lambda data: dig(data, "search_by_raw_query", "search_timeline", "timeline"),
        pick=pick,
        limit=limit,
        referer=f"{BASE}/search?" + urlencode({"q": query, "src": "typed_query", **tab}),
    ):
        yield item
