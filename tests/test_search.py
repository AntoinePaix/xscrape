import asyncio
import json
from pathlib import Path

import pytest

from xscrape.search import search

FIXTURES = Path(__file__).parent / "fixtures"


def page(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeClient:
    """Answers each GraphQL call with the next page, and records the calls."""

    def __init__(self, *pages: dict):
        self.pages = list(pages)
        self.calls: list[tuple[str, dict, str]] = []

    async def graphql(self, operation, variables, *, referer):
        self.calls.append((operation.name, dict(variables), referer))
        return self.pages.pop(0)


def run(client: FakeClient, query: str = "python lang:en", **options) -> list[str]:
    async def go():
        return [t.id async for t in search(client, query, **options)]

    return asyncio.run(go())


def test_pages_until_no_new_tweet():
    client = FakeClient(page("search_page1"), page("search_page2"), page("search_page3"))
    ids = run(client)
    assert ids == ["2001", "2002", "2003", "2004", "2005", "2006", "2007", "2008"]  # 2007 again on page 2: once
    assert [vars.get("cursor") for _, vars, _ in client.calls] == [None, "PAGE-2", "PAGE-3"]
    name, variables, referer = client.calls[0]
    assert name == "SearchTimeline"
    assert variables["rawQuery"] == "python lang:en" and variables["product"] == "Latest" and variables["count"] == 20
    assert referer == "https://x.com/search?q=python+lang%3Aen&src=typed_query&f=live"


def test_limit_stops_without_fetching_more():
    client = FakeClient(page("search_page1"))
    assert run(client, limit=3) == ["2001", "2002", "2003"]
    assert len(client.calls) == 1


@pytest.mark.parametrize(("product", "tab"), [("top", ""), ("Media", "&f=media")])
def test_product(product, tab):
    client = FakeClient(page("search_page3"))
    assert run(client, "nasa", product=product.capitalize()) == []
    _, variables, referer = client.calls[0]
    assert variables["product"] == product.capitalize()
    assert referer == f"https://x.com/search?q=nasa&src=typed_query{tab}"


def test_imported_cursor_is_not_reused(monkeypatch):
    from xscrape import operations
    from xscrape.operations import Operation

    operations.save(Operation("SearchTimeline", "Q1", variables={"rawQuery": "old", "cursor": "STALE", "extra": 1}))
    client = FakeClient(page("search_page3"))
    run(client)
    _, variables, _ = client.calls[0]
    assert "cursor" not in variables and variables["extra"] == 1 and variables["rawQuery"] == "python lang:en"


def test_people_and_lists():
    from xscrape.search import search_lists
    from xscrape.search import search_users

    async def collect(results):
        return [item.id async for item in results]

    client = FakeClient(page("search_people_page1"), page("search_people_page2"))
    assert asyncio.run(collect(search_users(client, "data", limit=3))) == ["101", "102", "103"]
    assert client.calls[0][1]["product"] == "People"
    assert client.calls[0][2] == "https://x.com/search?q=data&src=typed_query&f=user"
    assert client.calls[1][1]["cursor"] == "PEOPLE-2"

    client = FakeClient(page("search_lists_page1"), page("search_lists_page2"), page("search_page3"))
    assert asyncio.run(collect(search_lists(client, "data"))) == ["301", "302", "303"]
    assert [c[1]["product"] for c in client.calls] == ["Lists"] * 3
    assert client.calls[0][2].endswith("&f=list")


def test_search_refuses_the_tabs_without_tweets():
    with pytest.raises(ValueError, match="search_users"):
        run(FakeClient(), product="People")
