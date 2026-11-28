"""The parser, against answers in the shape of x.com's (tests/fixtures: made-up content, real structure)."""

import json
from datetime import UTC
from datetime import datetime
from pathlib import Path

from xscrape.parser import parse_timeline
from xscrape.parser import parse_tweet
from xscrape.parser import parse_user

FIXTURES = Path(__file__).parent / "fixtures"


def timeline(name: str) -> dict:
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data["search_by_raw_query"]["search_timeline"]["timeline"]


def tweets_by_id(name: str) -> dict:
    return {t.id: t for t in parse_timeline(timeline(name)).tweets}


def test_page_skips_tombstones_ads_and_prompts():
    page = parse_timeline(timeline("search_page1"))
    # 2000 is deleted (tombstone), 2999 is an ad; 2006 is unwrapped from TweetWithVisibilityResults, 2007 is in a module
    assert [t.id for t in page.tweets] == ["2001", "2002", "2003", "2004", "2005", "2006", "2007"]
    assert page.cursor == "PAGE-2"


def test_next_pages_replace_the_cursor():
    page = parse_timeline(timeline("search_page2"))
    assert [t.id for t in page.tweets] == ["2007", "2008"]
    assert page.cursor == "PAGE-3"


def test_tweet_fields_and_current_user_shape():
    tweet = tweets_by_id("search_page1")["2001"]
    assert tweet.text.startswith("Learning #python")
    assert tweet.created_at == datetime(2026, 11, 23, 17, 11, 36, tzinfo=UTC)
    assert (tweet.replies, tweet.retweets, tweet.quotes, tweet.likes, tweet.bookmarks, tweet.views) == (
        3,
        4,
        2,
        5,
        1,
        42,
    )
    assert tweet.hashtags == ["python"] and tweet.mentions == ["user2"] and tweet.urls == ["https://example.com/a"]
    assert tweet.url == "https://x.com/user1/status/2001"
    [photo] = tweet.media
    assert (photo.kind, photo.url, photo.width, photo.height) == (
        "photo",
        "https://pbs.twimg.com/media/PHOTO.jpg?name=orig",
        1200,
        800,
    )
    author = tweet.author
    assert (author.id, author.username, author.name, author.description) == ("101", "user1", "Alice", "Bio of Alice")
    assert (author.followers, author.following, author.tweets, author.verified, author.protected) == (
        100,
        10,
        1001,
        True,
        False,
    )
    assert author.created_at == datetime(2022, 1, 17, 7, 10, 30, tzinfo=UTC)


def test_reply_with_video_and_no_view_count():
    tweet = tweets_by_id("search_page1")["2002"]
    assert tweet.reply_to == "2001" and tweet.views is None
    [video] = tweet.media
    assert video.kind == "video" and video.url.endswith("/high.mp4")  # highest bitrate MP4, not the HLS playlist
    assert video.duration_ms == 10401 and video.preview.endswith("/V.jpg")


def test_long_tweet_text_comes_from_note_tweet():
    tweet = tweets_by_id("search_page1")["2003"]
    assert len(tweet.text) > 280 and tweet.text.endswith("#longform")
    assert tweet.hashtags == ["longform"]


def test_quote_and_retweet_with_the_legacy_user_shape():
    tweets = tweets_by_id("search_page1")
    quoted = tweets["2004"].quoted
    assert quoted.id == "1999" and quoted.text == "The quoted tweet"
    assert (quoted.author.username, quoted.author.followers, quoted.author.protected) == ("user3", 7, True)

    retweet = tweets["2005"]
    assert retweet.retweeted.id == "1998" and retweet.retweeted.author.name == "Carol"
    [gif] = retweet.retweeted.media
    assert (gif.kind, gif.url) == ("animated_gif", "https://video.twimg.com/tweet_video/G.mp4")


def test_unavailable_results():
    assert parse_tweet(None) is None
    assert parse_tweet({"__typename": "TweetUnavailable", "reason": "Protected"}) is None
    assert parse_tweet({"__typename": "TweetWithVisibilityResults"}) is None
    assert parse_user({"__typename": "UserUnavailable", "rest_id": "1"}) is None
    assert parse_timeline({}).tweets == []


def test_people_page():
    page = parse_timeline(timeline("search_people_page1"))
    assert [(u.id, u.username) for u in page.users] == [("101", "user1"), ("102", "user2")]  # 199 is suspended
    assert page.tweets == [] and page.cursor == "PEOPLE-2"


def test_lists_page_and_items_added_to_the_module():
    page = parse_timeline(timeline("search_lists_page1"))
    first, second = page.lists
    assert (first.id, first.name, first.description, first.members, first.subscribers) == (
        "301",
        "Space news",
        "About Space news",
        40,
        500,
    )
    assert first.created_at == datetime(2020, 5, 20, 18, 40, tzinfo=UTC) and not first.private
    assert first.owner.username == "user1" and first.url == "https://x.com/i/lists/301"
    assert second.private and page.cursor == "LISTS-2"

    page = parse_timeline(timeline("search_lists_page2"))  # TimelineAddToModule
    assert [lst.id for lst in page.lists] == ["302", "303"]
    assert page.lists[1].owner.username == "user3" and page.cursor == "LISTS-3"
