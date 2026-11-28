import asyncio
import json
from pathlib import Path

import pytest

from xscrape.errors import NotFoundError
from xscrape.models import User
from xscrape.users import clean_username
from xscrape.users import followers
from xscrape.users import following
from xscrape.users import get_user
from xscrape.users import user_tweets

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeClient:
    """Answers each GraphQL call with the next answer, and records the calls."""

    def __init__(self, *answers: dict):
        self.answers = list(answers)
        self.calls: list[tuple[str, dict, str]] = []

    async def graphql(self, operation, variables, *, referer):
        self.calls.append((operation.name, dict(variables), referer))
        return self.answers.pop(0)


@pytest.mark.parametrize("value", ["user1", "@user1", "https://x.com/user1", "https://x.com/user1/", " @user1 "])
def test_clean_username(value):
    assert clean_username(value) == "user1"


def test_get_user_reads_the_whole_profile():
    client = FakeClient(fixture("user_by_screen_name"))
    user = asyncio.run(get_user(client, "@user1"))
    assert client.calls == [
        ("UserByScreenName", {"screen_name": "user1", "withGrokTranslatedBio": False}, "https://x.com/user1"),
    ]
    assert (user.id, user.username, user.name, user.followers, user.location) == (
        "101",
        "user1",
        "Alice",
        100,
        "Somewhere",
    )
    assert user.website == "https://example.com/"  # the expanded address, not the t.co link
    assert user.avatar == "https://pbs.twimg.com/profile_images/1/abc.jpg"  # full size, not _normal
    assert user.banner == "https://pbs.twimg.com/profile_banners/101/1700000000"


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        ({"user": {}}, "does not exist"),
        ({}, "does not exist"),
        ({"user": {"result": {"__typename": "UserUnavailable", "rest_id": "9", "reason": "Suspended"}}}, "Suspended"),
    ],
)
def test_get_user_not_found(answer, message):
    with pytest.raises(NotFoundError, match=message):
        asyncio.run(get_user(FakeClient(answer), "ghost"))


def collect(client: FakeClient, user, **options) -> list[str]:
    async def go():
        return [t.id async for t in user_tweets(client, user, **options)]

    return asyncio.run(go())


def test_user_tweets_pages_once_per_tweet():
    pages = [fixture(f"user_tweets_page{n}") for n in (1, 2, 3)]
    client = FakeClient(fixture("user_by_screen_name"), *pages)
    # pinned first and only once, no "who to follow" account, both tweets of the thread
    assert collect(client, "user1") == ["3000", "3001", "3002", "3003", "3004", "3005"]
    names = [name for name, _, _ in client.calls]
    assert names == ["UserByScreenName", *["UserOriginalsTimeline"] * 3]
    _, variables, referer = client.calls[1]
    assert variables["userId"] == "101" and variables["count"] == 20 and not variables["includePromotedContent"]
    assert "cursor" not in variables and referer == "https://x.com/user1"
    assert [vars.get("cursor") for _, vars, _ in client.calls[2:]] == ["UT-2", "UT-3"]


def test_user_tweets_of_a_known_user_and_limit():
    client = FakeClient(fixture("user_tweets_page1"))
    assert collect(client, User(id="101", username="user1"), limit=2) == ["3000", "3001"]
    assert len(client.calls) == 1  # no profile lookup with a User, no second page with the limit reached


@pytest.mark.parametrize(
    ("tab", "operation", "referer"),
    [
        ("replies", "UserRepliesTimeline", "https://x.com/user1/with_replies"),
        ("reposts", "UserRepostsTimeline", "https://x.com/user1/reposts"),
        ("media", "UserVideoTimeline", "https://x.com/user1/media"),
    ],
)
def test_tabs(tab, operation, referer):
    client = FakeClient(fixture("user_tweets_page3"))
    assert collect(client, User(id="101", username="user1"), tab=tab) == ["3000"]
    name, variables, sent_referer = client.calls[0]
    assert (name, variables["userId"], sent_referer) == (operation, "101", referer)


def test_only_the_account_tweets_and_filtered_pages_do_not_end_the_timeline():
    # page 1 seen as another account's: nothing of it is kept, but the next page is still fetched
    pages = [fixture(f"user_tweets_page{n}") for n in (1, 2, 3)]
    client = FakeClient(*pages)
    assert collect(client, User(id="999", username="someone")) == []
    assert len(client.calls) == 3  # stops on page 3: the pinned tweet alone, no new entry


def test_username_resolved_from_the_cache(tmp_path):
    from xscrape.cache import Cache

    async def go():
        async with Cache(tmp_path / "cache.db") as cache:
            first = FakeClient(fixture("user_by_screen_name"), fixture("user_tweets_page3"))
            ids = [t.id async for t in user_tweets(first, "user1", cache=cache)]
            second = FakeClient(fixture("user_tweets_page3"))  # no profile answer: it must not be asked
            ids += [t.id async for t in user_tweets(second, "@USER1", cache=cache)]
            return ids, [c[0] for c in first.calls], [c[0] for c in second.calls]

    ids, first, second = asyncio.run(go())
    assert ids == ["3000", "3000"]
    assert first == ["UserByScreenName", "UserOriginalsTimeline"] and second == ["UserOriginalsTimeline"]


def test_user_media_falls_back_to_the_posts_tab_when_the_media_tab_is_empty(caplog):
    from xscrape.users import user_media

    empty = {
        "user": {
            "result": {
                "timeline": {
                    "timeline": {
                        "instructions": [
                            {"type": "TimelineAddEntries", "entries": []},
                            {"type": "TimelineTerminateTimeline", "direction": "Bottom"},
                        ]
                    }
                }
            }
        }
    }
    posts = fixture("user_tweets_page1")
    entries = posts["user"]["result"]["timeline"]["timeline"]["instructions"][2]["entries"]
    photo = {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/P.jpg", "original_info": {}}
    legacy = entries[0]["content"]["itemContent"]["tweet_results"]["result"]["legacy"]  # tweet 3001
    legacy["extended_entities"] = {"media": [photo]}
    client = FakeClient(empty, posts, fixture("user_tweets_page3"))

    async def go():
        return [t.id async for t in user_media(client, User(id="101", username="user1"))]

    assert asyncio.run(go()) == ["3001"]  # only the post with media
    assert [c[0] for c in client.calls] == ["UserVideoTimeline", "UserOriginalsTimeline", "UserOriginalsTimeline"]
    assert "media tab of @user1 is empty" in caplog.text


def test_user_media_uses_the_media_tab_when_it_has_tweets():
    from xscrape.users import user_media

    client = FakeClient(fixture("user_tweets_page1"))

    async def go():
        return [t.id async for t in user_media(client, User(id="101", username="user1"), limit=2)]

    assert asyncio.run(go()) == ["3000", "3001"]
    assert [c[0] for c in client.calls] == ["UserVideoTimeline"]


@pytest.mark.parametrize(
    ("call", "operation", "path"),
    [
        (lambda c, u: followers(c, u), "Followers", "followers"),
        (lambda c, u: followers(c, u, verified=True), "BlueVerifiedFollowers", "verified_followers"),
        (lambda c, u: following(c, u), "Following", "following"),
    ],
)
def test_followers_and_following(call, operation, path):
    client = FakeClient(fixture("relations_page1"), fixture("relations_page2"))

    async def go():
        return [u.username async for u in call(client, User(id="101", username="user1"))]

    assert asyncio.run(go()) == ["user1", "user2"]  # the suspended account is left out
    name, variables, referer = client.calls[0]
    assert (name, variables["userId"], referer) == (operation, "101", f"https://x.com/user1/{path}")
    assert client.calls[1][1]["cursor"] == "REL-2" and len(client.calls) == 2  # ends on the empty page


def test_relations_resolve_the_username_and_limit():
    client = FakeClient(fixture("user_by_screen_name"), fixture("relations_page1"))

    async def go():
        return [u.id async for u in following(client, "@user1", limit=1)]

    assert asyncio.run(go()) == ["101"]
    assert [c[0] for c in client.calls] == ["UserByScreenName", "Following"]


def test_get_about():
    from datetime import UTC
    from datetime import datetime

    from xscrape.users import get_about

    client = FakeClient(fixture("about_account"))
    about = asyncio.run(get_about(client, "https://x.com/user1"))
    assert client.calls == [("AboutAccountQuery", {"screenName": "user1"}, "https://x.com/user1/about")]
    assert (about.user.id, about.user.username, about.user.avatar) == (
        "101",
        "user1",
        "https://pbs.twimg.com/profile_images/1/abc.jpg",
    )
    assert (about.country, about.country_accurate, about.location_accurate, about.source, about.affiliate) == (
        "France",
        True,
        False,
        "Web",
        "user2",
    )
    assert about.username_changes == 2
    assert about.last_username_change == datetime(2023, 7, 26, 2, 56, 42, 387000, tzinfo=UTC)
    assert (about.verified_type, about.identity_verified) == ("Business", True)
    assert about.verified_since == datetime(2020, 9, 13, 12, 26, 40, tzinfo=UTC)


def test_get_about_edge_cases():
    from xscrape.users import get_about

    answer = fixture("about_account")
    result = answer["user_result_by_screen_name"]["result"]
    result["verification_info"]["reason"]["verified_since_msec"] = "-156836000000000"  # an override, not a date
    del result["about_profile"]
    about = asyncio.run(get_about(FakeClient(answer), "user1"))
    assert about.verified_since is None and about.country is None and about.username_changes is None

    suspended = {"user_result_by_screen_name": {"result": {"__typename": "UserUnavailable", "reason": "Suspended"}}}
    with pytest.raises(NotFoundError, match="Suspended"):
        asyncio.run(get_about(FakeClient(suspended), "ghost"))
    with pytest.raises(NotFoundError, match="does not exist"):
        asyncio.run(get_about(FakeClient({"user_result_by_screen_name": {}}), "ghost"))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("id:11348282", "11348282"),
        ("ID:11348282", "11348282"),
        ("https://x.com/i/user/11348282", "11348282"),
        ("x.com/i/user/11348282/", "11348282"),
        ("https://twitter.com/i/user/11348282", "11348282"),
        ("11348282", None),  # a username: they can be all digits
        ("NASA", None),
        ("https://x.com/NASA", None),
        ("id:NASA", None),
    ],
)
def test_user_id_of(value, expected):
    from xscrape.users import user_id_of

    assert user_id_of(value) == expected


def test_get_user_by_id():
    client = FakeClient(fixture("user_by_screen_name"))  # UserByRestId answers in the same shape
    user = asyncio.run(get_user(client, "https://x.com/i/user/101"))
    assert user.username == "user1"
    assert client.calls == [("UserByRestId", {"userId": "101"}, "https://x.com/i/user/101")]
    with pytest.raises(NotFoundError, match="User 1: does not exist"):
        asyncio.run(get_user(FakeClient({"user": {}}), "id:1"))


def test_resolve_by_id_uses_the_cache_and_about_by_id(tmp_path):
    from xscrape.cache import Cache
    from xscrape.users import get_about
    from xscrape.users import resolve_user

    async def go():
        async with Cache(tmp_path / "cache.db") as cache:
            first = FakeClient(fixture("user_by_screen_name"))
            a = await resolve_user(first, "id:101", cache)
            second = FakeClient()  # no answer: it must not be asked
            b = await resolve_user(second, "id:101", cache)
            return a, b, first.calls, second.calls

    a, b, first, second = asyncio.run(go())
    assert a.username == b.username == "user1" and len(first) == 1 and second == []

    client = FakeClient(fixture("user_by_screen_name"), fixture("about_account"))
    about = asyncio.run(get_about(client, "id:101"))
    assert about.country == "France"
    assert [c[0] for c in client.calls] == ["UserByRestId", "AboutAccountQuery"]
    assert client.calls[1][1] == {"screenName": "user1"}


def test_get_users_mixes_usernames_and_ids_in_order():
    from xscrape.users import get_users

    profile = fixture("user_by_screen_name")["user"]["result"]
    other = json.loads(json.dumps(profile))
    other["rest_id"], other["core"]["screen_name"] = "102", "user2"
    client = FakeClient(
        {"users": [{"result": profile}, None]},  # UsersByScreenNames: user1, then a missing account
        {"users": [{"result": other}]},  # UsersByRestIds: 102
    )

    async def go():
        refs = ["@user1", "id:102", "ghost", "@user1"]
        return [(ref, u.username if u else None) async for ref, u in get_users(client, refs)]

    assert asyncio.run(go()) == [("@user1", "user1"), ("id:102", "user2"), ("ghost", None)]
    assert [(c[0], c[1]) for c in client.calls] == [
        ("UsersByScreenNames", {"screen_names": ["user1", "ghost"]}),
        ("UsersByRestIds", {"userIds": ["102"]}),
    ]


def test_get_users_batches():
    from xscrape.users import get_users

    profile = fixture("user_by_screen_name")["user"]["result"]
    client = FakeClient(*[{"users": [{"result": profile}] * 2}] * 2, {"users": [{"result": profile}]})

    async def go():
        return [ref async for ref, _ in get_users(client, ["a", "b", "c", "d", "e"], batch_size=2)]

    assert asyncio.run(go()) == ["a", "b", "c", "d", "e"]
    assert [c[1]["screen_names"] for c in client.calls] == [["a", "b"], ["c", "d"], ["e"]]
