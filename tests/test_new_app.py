"""The data read from x.com's new web app, whose answers have another shape (made-up content, real structure)."""

import asyncio
import json
from datetime import UTC
from datetime import datetime

import pytest
from typer.testing import CliRunner

from xscrape import cli
from xscrape import operations
from xscrape.communities import community_id
from xscrape.communities import community_members
from xscrape.communities import community_tweets
from xscrape.communities import get_community
from xscrape.errors import NotFoundError
from xscrape.lists import list_members
from xscrape.lists import list_subscribers
from xscrape.models import Community
from xscrape.models import User
from xscrape.parser import parse_tweet
from xscrape.tweets import tweet_edits
from xscrape.tweets import tweet_notes
from xscrape.users import affiliates


def user(n: int) -> dict:
    return {
        "__typename": "User",
        "rest_id": f"10{n}",
        "core": {"name": f"User {n}", "screen_name": f"user{n}"},
        "avatar": {"image_url": "https://pbs.twimg.com/profile_images/1/a_normal.jpg"},
        "privacy": {"protected": False},
        "profile_bio": {"description": "Bio"},
        "verification": {"is_blue_verified": n == 1},
    }


def tweet(tid: str, text: str = "Hello #python", **extra) -> dict:
    return {
        "__typename": "Tweet",
        "rest_id": tid,
        "core": {"user_results": {"result": user(1)}},
        "details": {"full_text": text, "created_at_ms": 1764000000000, "hashtag_entities": [{"text": "python"}]},
        "counts": {"favorite_count": 5, "reply_count": 3, "retweet_count": 4, "quote_count": 2, "bookmark_count": 1},
        "legacy": {"lang": "en", "conversation_id_str": tid, "entities": {"media": []}},
        "views": {"count": "42"},
        "mention_entities": [{"id_str": "102", "screen_name": "user2"}],
        "url_entities": [{"url": "https://t.co/x", "expanded_url": "https://example.com/a"}],
        "media_entities2": [],
        **extra,
    }


def item(kind: str, result: dict, **extra) -> dict:
    key = "user_results" if kind == "TimelineUser" else "tweet_results"
    return {
        "content": {
            "__typename": "TimelineTimelineItem",
            "itemContent": {"__typename": kind, key: {"result": result}, **extra},
        }
    }


def timeline(entries: list[dict], cursor: str, pinned: dict | None = None) -> dict:
    bottom = {"content": {"__typename": "TimelineTimelineCursor", "cursor_type": "Bottom", "value": cursor}}
    instructions: list[dict] = [{"__typename": "TimelineClearCache"}]
    if pinned:
        instructions.append({"__typename": "TimelinePinEntry", "entry": pinned})
    return {
        "timeline": {
            "instructions": [*instructions, {"__typename": "TimelineAddEntries", "entries": [*entries, bottom]}]
        }
    }


class FakeClient:
    def __init__(self, *answers: dict):
        self.answers = list(answers)
        self.calls: list[tuple[str, dict, str]] = []

    async def graphql(self, operation, variables, *, referer):
        self.calls.append((operation.name, dict(variables), referer))
        return self.answers.pop(0)


async def collect(items) -> list[str]:
    return [found.id async for found in items]


USERS = [
    item("TimelineUser", user(1)),
    item("TimelineUser", user(2)),
    item("TimelineUser", {"__typename": "UserUnavailable"}),
]


def test_tweet_of_the_new_app():
    media = [
        {
            "type": "video",
            "media_url_https": "https://pbs.twimg.com/v.jpg",
            "original_info": {"width": 720, "height": 1280},
            "video_info": {
                "duration_millis": 1000,
                "variants": [
                    {"content_type": "application/x-mpegURL", "url": "https://video.twimg.com/v.m3u8"},
                    {"content_type": "video/mp4", "bitrate": 1, "url": "https://video.twimg.com/low.mp4"},
                    {"content_type": "video/mp4", "bitrate": 9, "url": "https://video.twimg.com/high.mp4"},
                ],
            },
        },
    ]
    note = {
        "note_tweet_results": {"result": {"text": "The whole text", "entity_set": {"hashtags": [{"text": "long"}]}}}
    }
    found = parse_tweet(
        tweet(
            "3001",
            media_entities2=media,
            reply_to_results={"rest_id": "3000"},
            quoted_tweet_results={"result": tweet("2999", "Quoted", note_tweet=note)},
        ),
    )
    assert (found.id, found.text, found.author.username, found.author.verified) == (
        "3001",
        "Hello #python",
        "user1",
        True,
    )
    assert found.created_at == datetime(2025, 11, 24, 16, 0, tzinfo=UTC) and found.lang == "en"
    assert (found.likes, found.replies, found.retweets, found.quotes, found.bookmarks, found.views) == (
        5,
        3,
        4,
        2,
        1,
        42,
    )
    assert (found.hashtags, found.mentions, found.urls) == (["python"], ["user2"], ["https://example.com/a"])
    assert found.media[0].url == "https://video.twimg.com/high.mp4" and found.media[0].duration_ms == 1000
    assert found.reply_to == "3000" and (found.quoted.text, found.quoted.hashtags) == ("The whole text", ["long"])


@pytest.mark.parametrize(
    ("function", "name", "which"),
    [(list_members, "listMembersQuery", "members"), (list_subscribers, "listSubscribersQuery", "subscribers")],
)
def test_accounts_of_a_list(function, name, which):
    def answer(*page):
        return {"list_by_rest_id_v2": {f"{which}_timeline": timeline(*page)}}

    client = FakeClient(answer(USERS, "C2"), answer([], "C3"))
    assert asyncio.run(collect(function(client, "https://x.com/i/lists/77"))) == ["101", "102"]
    assert [c[0] for c in client.calls] == [name] * 2 and client.calls[1][1]["cursor"] == "C2"
    assert client.calls[0][1]["listId"] == "77" and client.calls[0][2] == f"https://x.com/i/lists/77/{which}"
    with pytest.raises(NotFoundError, match="List 1"):
        asyncio.run(collect(function(FakeClient({"list_by_rest_id_v2": None}), "1")))


def test_affiliates():
    def answer(result):
        return {"user_result_by_screen_name": {"result": result}}

    page = answer({"__typename": "User", "business_profile_team_timeline": timeline(USERS, "C2")})
    client = FakeClient(page)
    assert asyncio.run(collect(affiliates(client, "@NASA", limit=2))) == ["101", "102"]
    assert client.calls[0][1]["screenName"] == "NASA" and client.calls[0][1]["teamName"] == "NotAssigned"
    # by id: the username is looked up first
    client = FakeClient({"user": {"result": user(1)}}, page)
    assert asyncio.run(collect(affiliates(client, "id:101", limit=1))) == ["101"]
    assert client.calls[1][1]["screenName"] == "user1"
    assert (
        asyncio.run(collect(affiliates(FakeClient(answer({"__typename": "User"})), User(id="1", username="a")))) == []
    )
    with pytest.raises(NotFoundError, match="@ghost"):
        asyncio.run(collect(affiliates(FakeClient({}), "ghost")))


COMMUNITY = {
    "__typename": "Community",
    "rest_id": "55",
    "name": "Space",
    "description": "About space",
    "created_at": 1764000000000,
    "member_count": 12,
    "primary_community_topic": {"topic_name": "Science"},
    "join_policy": "Open",
    "is_nsfw": False,
    "rules": [{"name": "Be kind"}],
    "creator_results": {"result": user(1)},
}


def community(result: dict | None) -> dict:
    return {"community_results_by_rest_id": {"result": result}}


def test_community():
    found = asyncio.run(get_community(FakeClient(community(COMMUNITY)), "https://x.com/i/communities/55"))
    assert (found.id, found.name, found.members, found.topic, found.rules) == (
        "55",
        "Space",
        12,
        "Science",
        ["Be kind"],
    )
    assert found.creator.username == "user1" and found.created_at.year == 2025
    assert found.url == "https://x.com/i/communities/55" and community_id(found) == "55"
    for missing in (community(None), community({"__typename": "CommunityUnavailable"})):
        with pytest.raises(NotFoundError, match="Community 9"):
            asyncio.run(get_community(FakeClient(missing), "9"))
    with pytest.raises(ValueError, match="not a community"):
        community_id("space")


def test_community_tweets_search_and_members():
    ad = item("TimelineTweet", tweet("9"), promoted_metadata={"advertiser": {}})
    first = timeline([item("TimelineTweet", tweet("2")), ad], "C2", pinned=item("TimelineTweet", tweet("1")))
    client = FakeClient(community({"community_timeline": first}), community({"community_timeline": timeline([], "C3")}))
    assert asyncio.run(collect(community_tweets(client, Community(id="55")))) == ["1", "2"]

    client = FakeClient(community({"community_filtered_timeline": timeline([item("TimelineTweet", tweet("3"))], "C2")}))
    assert asyncio.run(collect(community_tweets(client, "55", query="moon", limit=1))) == ["3"]
    assert (client.calls[0][0], client.calls[0][1]["query"]) == ("searchCommunityPostsQuery", "moon")

    client = FakeClient(community({"members_timeline": timeline(USERS, "C2")}))
    assert asyncio.run(collect(community_members(client, "55", limit=2))) == ["101", "102"]
    with pytest.raises(NotFoundError, match="Community 1"):
        asyncio.run(collect(community_members(FakeClient(community(None)), "1")))


NOTE = {
    "rest_id": "71",
    "created_at": 1764000000000,
    "rating_status": "CurrentlyRatedHelpful",
    "language": "en",
    "helpful_tags": ["Clear"],
    "data_v1": {
        "classification": "MisinformedOrPotentiallyMisleading",
        "summary": {"text": "It is a render.", "entities": [{"ref": {"url": "https://example.com/proof"}}]},
    },
}


def notes(*found: dict) -> dict:
    post = {"misleading_birdwatch_notes": {"notes": list(found)}, "not_misleading_birdwatch_notes": {"notes": []}}
    return {"post": {"result": post}}


def test_notes():
    deleted = {**NOTE, "rest_id": "72", "deleted": True}
    [found] = asyncio.run(tweet_notes(FakeClient(notes(NOTE, deleted)), "https://x.com/user1/status/3001"))
    assert (found.id, found.status, found.text, found.tags) == (
        "71",
        "CurrentlyRatedHelpful",
        "It is a render.",
        ["Clear"],
    )
    assert found.urls == ["https://example.com/proof"] and found.created_at.year == 2025
    assert asyncio.run(tweet_notes(FakeClient(notes()), "3001")) == []
    with pytest.raises(NotFoundError, match="Tweet 1"):
        asyncio.run(tweet_notes(FakeClient({"post": None}), "1"))


def history(*versions: dict) -> dict:
    groups = [
        {"content": {"__typename": "TimelineTimelineModule", "items": [{"item": item("TimelineTweet", v)["content"]}]}}
        for v in versions
    ]
    found = {"edit_history_timeline": timeline(groups, "C2")}
    return {"tweet_result_by_rest_id": {"result": {"__typename": "TweetWithVisibilityResults", "tweet": found}}}


def test_edits():
    found = asyncio.run(tweet_edits(FakeClient(history(tweet("3001", "Tpyo"), tweet("3002", "Typo"))), "3001"))
    assert [(version.id, version.text) for version in found] == [("3002", "Typo"), ("3001", "Tpyo")]
    never_edited = {
        "tweet_result_by_rest_id": {"result": {"__typename": "Tweet", "edit_history_timeline": {"id": "x"}}}
    }
    client = FakeClient(never_edited, {"tweetResult": {"result": tweet("3001")}})
    assert [version.id for version in asyncio.run(tweet_edits(client, "3001"))] == ["3001"]
    with pytest.raises(NotFoundError, match="Tweet 1"):
        asyncio.run(tweet_edits(FakeClient({"tweet_result_by_rest_id": {}}), "1"))


def test_operations_of_the_new_app_say_the_viewer_is_logged_in():
    variables = operations.get("listMembersQuery").variables
    provided = {name: value for name, value in variables.items() if name.startswith("__relay_internal__pv__")}
    assert [name for name, value in provided.items() if value] == [
        "__relay_internal__pv__xclientsfeaturesappviewerisloggedinrelayprovider"
    ]
    assert len(provided) == 15


@pytest.mark.parametrize(
    ("args", "answer", "expected"),
    [
        (["list-members", "77"], {"list_by_rest_id_v2": {"members_timeline": timeline(USERS, "C")}}, "101"),
        (["list-subscribers", "77"], {"list_by_rest_id_v2": {"subscribers_timeline": timeline(USERS, "C")}}, "101"),
        (
            ["affiliates", "NASA"],
            {"user_result_by_screen_name": {"result": {"business_profile_team_timeline": timeline(USERS, "C")}}},
            "101",
        ),
        (
            ["community-tweets", "55"],
            community({"community_timeline": timeline([item("TimelineTweet", tweet("2"))], "C")}),
            "2",
        ),
        (
            ["community-tweets", "55", "-s", "moon"],
            community({"community_filtered_timeline": timeline([item("TimelineTweet", tweet("3"))], "C")}),
            "3",
        ),
        (["community-members", "55"], community({"members_timeline": timeline(USERS, "C")}), "101"),
        (["notes", "3001"], notes(NOTE), "71"),
        (["edits", "3001"], history(tweet("3001")), "3001"),
    ],
)
def test_commands(monkeypatch, args, answer, expected):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        return answer

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    limit = [] if args[0] in ("notes", "edits") else ["-n", "1"]
    result = CliRunner().invoke(cli.app, [*args, *limit, "-q"])
    assert result.exit_code == 0, result.output
    assert [json.loads(line)["id"] for line in result.stdout.splitlines()] == [expected]


def test_community_command_and_bad_reference(monkeypatch, tmp_path):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        return community(COMMUNITY)

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    result = CliRunner().invoke(cli.app, ["community", "55", "-q"])
    assert result.exit_code == 0 and json.loads(result.stdout)["name"] == "Space"
    result = CliRunner().invoke(cli.app, ["community", "55", "-o", "c.json"])
    assert result.exit_code == 0 and json.loads((tmp_path / "c.json").read_text())["members"] == 12
    assert CliRunner().invoke(cli.app, ["community", "space"]).exit_code == 2
