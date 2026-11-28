import asyncio
from datetime import UTC
from datetime import datetime

from xscrape.cache import Cache
from xscrape.models import Tweet
from xscrape.models import TwitterList
from xscrape.models import User

ALICE = User(
    id="101",
    username="Alice_",
    name="Alice",
    description="Bio",
    created_at=datetime(2022, 1, 17, 7, 10, 30, tzinfo=UTC),
    followers=100,
    following=10,
    tweets=1001,
    verified=True,
    location="Somewhere",
    website="https://example.com/",
    avatar="https://pbs.twimg.com/profile_images/1/a.jpg",
)
BOB = User(id="102", username="bob", name="Bob", followers=5)
CAROL = User(id="103", username="carol", name="Carol")


def run(path, work):
    async def go():
        async with Cache(path) as cache:
            return await work(cache)

    return asyncio.run(go())


def test_round_trip_of_a_full_profile(tmp_path):
    db = tmp_path / "cache.db"
    run(db, lambda cache: cache.observe(ALICE))
    found = run(db, lambda cache: cache.find_user("@alice_"))  # another session, any case, with @
    assert found == ALICE


def test_every_user_of_a_tweet_and_a_list(tmp_path):
    db = tmp_path / "cache.db"
    quoted = Tweet(id="2", author=BOB)
    retweet = Tweet(id="3", author=ALICE, retweeted=Tweet(id="4", author=CAROL, quoted=quoted))

    async def work(cache):
        await cache.observe(retweet)
        await cache.observe(TwitterList(id="9", name="L", owner=User(id="104", username="dave")))
        return sorted(row["username"] for row in await cache.rows())

    assert run(db, work) == ["Alice_", "bob", "carol", "dave"]


def test_missing_values_never_erase_known_ones(tmp_path):
    db = tmp_path / "cache.db"
    run(db, lambda cache: cache.observe(ALICE))
    renamed = User(id="101", username="alice_new", followers=150)  # a partial sighting, later
    run(db, lambda cache: cache.observe(renamed))
    user = run(db, lambda cache: cache.find_user("alice_new"))
    assert (user.username, user.followers, user.name, user.location, user.website) == (
        "alice_new",
        150,
        "Alice",
        "Somewhere",
        "https://example.com/",
    )
    assert run(db, lambda cache: cache.find_user("Alice_")) is None  # the old name now points nowhere


def test_buffer_merges_and_flushes_in_batches(tmp_path, monkeypatch):
    monkeypatch.setattr(Cache, "FLUSH_EVERY", 2)

    async def work(cache):
        await cache.observe(BOB)
        await cache.observe(User(id="102", username="bob", location="Paris"))  # merged in the buffer
        async with cache.db.execute("SELECT COUNT(*) FROM users") as cursor:
            before = (await cursor.fetchone())[0]
        await cache.observe(CAROL)  # 2 users buffered: written
        async with cache.db.execute("SELECT COUNT(*) FROM users") as cursor:
            after = (await cursor.fetchone())[0]
        return before, after, await cache.find_user("bob")

    before, after, bob = run(tmp_path / "cache.db", work)
    assert (before, after) == (0, 2)
    assert (bob.followers, bob.location) == (5, "Paris")


def test_rows_search_limit_count_and_clear(tmp_path):
    async def work(cache):
        for user in (ALICE, BOB, CAROL):
            await cache.observe(user)
        found = [r["user_id"] for r in await cache.rows(search="ar")]  # carol (username), not the others
        limited = await cache.rows(limit=2)
        count = await cache.count()
        await cache.clear()
        return found, len(limited), count, await cache.count()

    assert run(tmp_path / "cache.db", work) == (["103"], 2, 3, 0)
