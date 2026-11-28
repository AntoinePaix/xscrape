import asyncio
import json
from pathlib import Path

import pytest

from xscrape.errors import NotFoundError
from xscrape.lists import list_id
from xscrape.lists import list_tweets
from xscrape.models import TwitterList
from xscrape.tweets import ReplySort
from xscrape.tweets import get_tweet
from xscrape.tweets import tweet_id
from xscrape.tweets import tweet_replies

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeClient:
    def __init__(self, *answers: dict):
        self.answers = list(answers)
        self.calls: list[tuple[str, dict, str]] = []

    async def graphql(self, operation, variables, *, referer):
        self.calls.append((operation.name, dict(variables), referer))
        return self.answers.pop(0)


async def collect(items) -> list[str]:
    return [item.id async for item in items]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2124903027370774900", "2124903027370774900"),
        ("https://x.com/NASA/status/2124903027370774900", "2124903027370774900"),
        ("https://twitter.com/NASA/statuses/2124903027370774900?s=20", "2124903027370774900"),
        ("x.com/NASA/status/2124903027370774900/photo/1", "2124903027370774900"),
    ],
)
def test_tweet_id(value, expected):
    assert tweet_id(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1234", "1234"), ("https://x.com/i/lists/1234", "1234"), (TwitterList(id="77", name="L"), "77")],
)
def test_list_id(value, expected):
    assert list_id(value) == expected


def test_bad_ids():
    with pytest.raises(ValueError, match="not a tweet"):
        tweet_id("https://x.com/NASA")
    with pytest.raises(ValueError, match="not a list"):
        list_id("nasa")


def test_get_tweet():
    client = FakeClient(fixture("tweet_result"))
    tweet = asyncio.run(get_tweet(client, "https://x.com/user1/status/4001"))
    assert (tweet.id, tweet.author.username, tweet.media[0].kind) == ("4001", "user1", "photo")
    name, variables, referer = client.calls[0]
    assert (name, variables["tweetId"], referer) == ("TweetResultByRestId", "4001", "https://x.com/i/status/4001")


def test_get_tweet_not_found():
    answer = {"tweetResult": {"result": {"__typename": "TweetUnavailable", "reason": "Suspended"}}}
    with pytest.raises(NotFoundError, match="Suspended"):
        asyncio.run(get_tweet(FakeClient(answer), "4001"))
    with pytest.raises(NotFoundError, match="not found"):
        asyncio.run(get_tweet(FakeClient({"tweetResult": {}}), "4001"))


def test_replies_leave_out_the_tweet_and_what_it_answers():
    pages = [fixture(f"tweet_detail_page{n}") for n in (1, 2, 3)]
    client = FakeClient(*pages)
    assert asyncio.run(collect(tweet_replies(client, "4001", sort="Recency"))) == ["4002", "4003", "4004", "4005"]
    name, variables, referer = client.calls[0]
    assert (name, variables["focalTweetId"], variables["rankingMode"]) == ("TweetDetail", "4001", "Recency")
    assert not variables["includePromotedContent"] and referer == "https://x.com/i/status/4001"
    assert [c[1].get("cursor") for c in client.calls] == [None, "CONV-2", "CONV-3"]


def test_replies_limit_sort_and_deleted_tweet():
    client = FakeClient(fixture("tweet_detail_page1"))
    assert asyncio.run(collect(tweet_replies(client, "4001", sort=ReplySort.likes, limit=2))) == ["4002", "4003"]
    assert client.calls[0][1]["rankingMode"] == "Likes" and len(client.calls) == 1
    with pytest.raises(NotFoundError, match="deleted by the Post author"):
        asyncio.run(collect(tweet_replies(FakeClient(fixture("tweet_detail_deleted")), "4009")))


def test_list_tweets():
    client = FakeClient(fixture("list_tweets_page1"), fixture("list_tweets_page2"))
    assert asyncio.run(collect(list_tweets(client, "https://x.com/i/lists/77"))) == ["5001", "5002", "5003"]
    name, variables, referer = client.calls[0]
    assert (name, variables["listId"], referer) == ("ListLatestTweetsTimeline", "77", "https://x.com/i/lists/77")
    assert client.calls[1][1]["cursor"] == "LIST-2"
    with pytest.raises(NotFoundError, match="List 1: not found"):
        asyncio.run(collect(list_tweets(FakeClient(fixture("list_missing")), "1")))


def test_get_tweets_in_batches_in_order_with_missing_ones():
    from xscrape.tweets import get_tweets

    def answer(ids):
        tweet = fixture("tweet_result")["tweetResult"]["result"]
        results = []
        for tid in ids:
            if tid == "9":
                results.append(None)  # x.com answers null for a missing tweet
            else:
                one = json.loads(json.dumps(tweet))
                one["rest_id"] = one["legacy"]["id_str"] = tid
                results.append({"result": one})
        return {"tweetResult": results}

    client = FakeClient(answer(["1", "2"]), answer(["9", "3"]))
    refs = ["1", "https://x.com/user1/status/2", "1", "9", "3"]  # 1 twice

    async def go():
        return [(tid, t.id if t else None) async for tid, t in get_tweets(client, refs, batch_size=2)]

    assert asyncio.run(go()) == [("1", "1"), ("2", "2"), ("9", None), ("3", "3")]
    assert [(c[0], c[1]["tweetIds"]) for c in client.calls] == [
        ("TweetResultsByRestIds", ["1", "2"]),
        ("TweetResultsByRestIds", ["9", "3"]),
    ]


def test_get_tweets_refuses_a_bad_id_before_any_request():
    from xscrape.tweets import get_tweets

    client = FakeClient()

    async def go():
        return [x async for x in get_tweets(client, ["1", "nope"])]

    with pytest.raises(ValueError, match="not a tweet"):
        asyncio.run(go())
    assert client.calls == []


def test_retweeters():
    from xscrape.tweets import tweet_retweeters

    client = FakeClient(fixture("retweeters_page1"), fixture("retweeters_page2"))
    assert asyncio.run(collect(tweet_retweeters(client, "https://x.com/user1/status/4001"))) == ["101", "102"]
    name, variables, referer = client.calls[0]
    assert (name, variables["tweetId"], variables["includePromotedContent"]) == ("Retweeters", "4001", False)
    assert referer == "https://x.com/i/status/4001/retweets" and client.calls[1][1]["cursor"] == "REL-2"

    with pytest.raises(NotFoundError, match="Tweet 1: not found"):
        asyncio.run(collect(tweet_retweeters(FakeClient({"retweeters_timeline": {}}), "1")))
