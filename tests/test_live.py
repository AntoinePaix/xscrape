"""Live smoke tests against x.com, deselected by default: run them with `pytest -m live`.

They use your session (XSCRAPE_COOKIES, or the cookies of Chrome then Firefox / of the browser named by
`XSCRAPE_BROWSER`) and the
operations imported with `xscrape config import-curl`, and are skipped without them.
"""

import asyncio
import os

import pytest

from xscrape import operations
from xscrape.client import XClient
from xscrape.config import Settings
from xscrape.errors import ConfigError
from xscrape.search import search
from xscrape.users import get_user
from xscrape.users import user_tweets

pytestmark = pytest.mark.live


@pytest.fixture(autouse=True)
def isolated():
    """Override the offline isolation of conftest.py: these tests use the real settings."""


def _settings() -> Settings:
    try:
        return Settings.load(os.environ.get("XSCRAPE_BROWSER", "auto"))
    except ConfigError as exc:
        pytest.skip(str(exc))


def test_live_bearer_token():
    async def go():
        async with XClient(Settings(cookies=_settings().cookies)) as client:
            return await client.ensure_bearer()

    assert asyncio.run(go()).startswith("AAAAAAAA")


def test_live_imported_operations():
    known = operations.all_operations()
    if not known:
        pytest.skip("no operation imported yet (xscrape config import-curl FILE)")

    async def go():
        async with XClient(_settings()) as client:
            return {name: await client.graphql(op, op.variables) for name, op in known.items()}

    assert all(asyncio.run(go()).values())


def test_live_search_pages():
    async def go():
        async with XClient(_settings()) as client:
            return [tweet async for tweet in search(client, "python", limit=25)]

    tweets = asyncio.run(go())
    assert len({t.id for t in tweets}) == 25  # more than one page
    assert all(t.author and t.author.username and t.created_at for t in tweets)


def test_live_user_and_tweets():
    async def go():
        async with XClient(_settings()) as client:
            user = await get_user(client, "NASA")
            return user, [tweet async for tweet in user_tweets(client, user, limit=25)]

    user, tweets = asyncio.run(go())
    assert user.username == "NASA" and user.followers > 1_000_000
    assert len({t.id for t in tweets}) == 25 and all(t.author.id == user.id for t in tweets)


def test_live_tabs_and_download(tmp_path):
    from xscrape.downloader import Downloader
    from xscrape.downloader import jobs_from

    async def go():
        async with XClient(_settings()) as client:
            user = await get_user(client, "NASA")
            reposts = [t async for t in user_tweets(client, user, tab="reposts", limit=3)]
            stats = await Downloader(client).run(jobs_from(user_tweets(client, user, tab="media", limit=1), tmp_path))
            return reposts, stats

    reposts, stats = asyncio.run(go())
    assert len(reposts) == 3 and all(t.retweeted for t in reposts)
    assert stats.downloaded >= 1 and not stats.failed
    assert sum(p.stat().st_size for p in tmp_path.iterdir()) == stats.bytes


def test_live_following():
    from xscrape.users import following

    async def go():
        async with XClient(_settings()) as client:
            return [user async for user in following(client, "NASA", limit=80)]

    accounts = asyncio.run(go())
    assert len({u.id for u in accounts}) == 80  # more than one page
    assert all(u.username for u in accounts)


def test_live_tweet_and_replies():
    from xscrape.tweets import get_tweet
    from xscrape.tweets import tweet_replies

    nasa_tweet = "https://x.com/NASA/status/2124903027370774900"

    async def go():
        async with XClient(_settings()) as client:
            tweet = await get_tweet(client, nasa_tweet)
            replies = [reply async for reply in tweet_replies(client, nasa_tweet, sort="Recency", limit=10)]
            return tweet, replies

    tweet, replies = asyncio.run(go())
    assert tweet.author.username == "NASA" and tweet.media
    assert replies and all(int(r.id) > int(tweet.id) for r in replies)


def test_live_about():
    from xscrape.users import get_about

    async def go():
        async with XClient(_settings()) as client:
            return await get_about(client, "X")

    about = asyncio.run(go())
    assert about.user.username == "X" and about.username_changes and about.username_changes >= 1
    assert about.last_username_change is not None


def test_live_batch_lookups():
    from xscrape.tweets import get_tweets
    from xscrape.users import get_users

    async def go():
        async with XClient(_settings()) as client:
            tweets = [t async for _, t in get_tweets(client, ["2124903027370774900", "1"])]
            users = [u async for _, u in get_users(client, ["NASA", "id:783214", "this_account_does_not_exist_zz9"])]
            return tweets, users

    tweets, users = asyncio.run(go())
    assert tweets[0].author.username == "NASA" and tweets[1] is None
    assert [u.username if u else None for u in users] == ["NASA", "X", None]


def test_live_retweeters():
    from xscrape.tweets import tweet_retweeters

    async def go():
        async with XClient(_settings()) as client:
            return [u async for u in tweet_retweeters(client, "2124903027370774900", limit=50)]

    accounts = asyncio.run(go())
    assert len({u.id for u in accounts}) == 50  # more than one page


def test_live_new_web_app_alone(monkeypatch):
    """The fallback for the day /i/jf/ stops serving x.com's former web app: bearer and transaction ids from /home."""
    from xscrape import client as client_module

    monkeypatch.setattr(client_module, "HOME_PAGES", ("https://x.com/home",))

    async def go():
        async with XClient(Settings(cookies=_settings().cookies)) as client:
            return [tweet async for tweet in search(client, "NASA", limit=5)]

    assert len(asyncio.run(go())) == 5
