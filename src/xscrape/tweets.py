"""One tweet (``TweetResultByRestId``) and the replies to it (``TweetDetail``), as on the page of a tweet."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from collections.abc import Iterable
from collections.abc import Iterator
from enum import StrEnum

from xscrape import operations
from xscrape.client import BASE
from xscrape.client import XClient
from xscrape.errors import NotFoundError
from xscrape.models import CommunityNote
from xscrape.models import Tweet
from xscrape.models import User
from xscrape.parser import parse_note
from xscrape.parser import parse_timeline
from xscrape.parser import parse_tweet
from xscrape.timelines import dig
from xscrape.timelines import paginate

STATUS_URL = re.compile(r"/status(?:es)?/(\d+)")


class ReplySort(StrEnum):
    """How the page of a tweet sorts the replies."""

    relevance = "Relevance"
    recent = "Recency"
    likes = "Likes"


def tweet_id(value: str) -> str:
    """The id of a tweet given as an id or a URL (``https://x.com/NASA/status/2124903027370774900``)."""
    value = value.strip()
    if value.isdigit():
        return value
    match = STATUS_URL.search(value)
    if not match:
        raise ValueError(f"not a tweet id or URL: {value!r}")
    return match.group(1)


async def get_tweet(client: XClient, tweet: str) -> Tweet:
    """A tweet by id or URL; ``NotFoundError`` if it was deleted or is not visible to this session."""
    tid = tweet_id(tweet)
    operation = operations.get("TweetResultByRestId")
    data = await client.graphql(operation, {**operation.variables, "tweetId": tid}, referer=f"{BASE}/i/status/{tid}")
    result = dig(data, "tweetResult", "result")
    found = parse_tweet(result)
    if found is None:
        reason = dig(result, "tombstone", "text", "text") or (result or {}).get("reason") or "not found"
        raise NotFoundError(f"Tweet {tid}: {reason}")
    return found


async def tweet_replies(
    client: XClient,
    tweet: str,
    *,
    sort: ReplySort | str = ReplySort.relevance,
    limit: int | None = None,
) -> AsyncIterator[Tweet]:
    """Yield the replies to a tweet (id or URL), and the replies to them, as the page of the tweet shows them.

    The tweet itself, and the tweets it answers when it is a reply, are left out. ``sort`` is the order of the page:
    relevance (x.com's choice), recent (newest first) or likes (most liked first, then the answers to each).
    """
    tid = tweet_id(tweet)
    focal = int(tid)
    operation = operations.get("TweetDetail")
    variables = {
        **operation.variables,
        "focalTweetId": tid,
        "rankingMode": ReplySort(sort).value,
        "includePromotedContent": False,
    }
    async for reply in paginate(
        client,
        operation,
        variables,
        timeline=lambda data: _conversation(data, tid),
        pick=lambda page: [t for t in page.tweets if int(t.id) > focal],  # ids grow with time: not the ancestors
        limit=limit,
        referer=f"{BASE}/i/status/{tid}",
    ):
        yield reply


def _conversation(data: dict, tid: str) -> dict:
    """The conversation timeline; ``NotFoundError`` when the tweet itself is there without content (deleted...)."""
    timeline = dig(data, "threaded_conversation_with_injections_v2") or {}
    for instruction in timeline.get("instructions") or []:
        for entry in instruction.get("entries") or []:
            if entry.get("entryId") == f"tweet-{tid}":
                result = dig(entry, "content", "itemContent", "tweet_results", "result")
                if parse_tweet(result) is None:
                    reason = dig(result, "tombstone", "text", "text") or (result or {}).get("reason") or "not found"
                    raise NotFoundError(f"Tweet {tid}: {reason}")
    return timeline


BATCH_SIZE = 100  # ids per TweetResultsByRestIds request (x.com answered 250 in full; 100 keeps URLs short)


async def get_tweets(
    client: XClient,
    tweets: Iterable[str],
    *,
    batch_size: int = BATCH_SIZE,
) -> AsyncIterator[tuple[str, Tweet | None]]:
    """Yield ``(tweet id, Tweet or None)`` for many tweets (ids or URLs), ``batch_size`` per request.

    One request (``TweetResultsByRestIds``) per batch instead of one per tweet. The tweets come in the order given,
    each id once; None is a tweet that x.com does not return (deleted, hidden, or not visible to this session).
    A malformed id or URL raises ``ValueError`` before any request.
    """
    ids = list(dict.fromkeys(tweet_id(tweet) for tweet in tweets))
    operation = operations.get("TweetResultsByRestIds")
    for batch in _batches(ids, batch_size):
        data = await client.graphql(operation, {**operation.variables, "tweetIds": batch}, referer=f"{BASE}/home")
        results = data.get("tweetResult") or []
        for index, tid in enumerate(batch):
            found = parse_tweet((results[index] or {}).get("result")) if index < len(results) else None
            yield tid, found


def _batches(items: list[str], size: int) -> Iterator[list[str]]:
    for start in range(0, len(items), max(1, size)):
        yield items[start : start + size]


async def tweet_retweeters(client: XClient, tweet: str, *, limit: int | None = None) -> AsyncIterator[User]:
    """Yield the accounts that retweeted a tweet (id or URL), as the page of its retweets lists them.

    x.com lists only part of them for a tweet with many retweets: fewer accounts than its ``retweets`` count.
    """
    tid = tweet_id(tweet)
    operation = operations.get("Retweeters")
    variables = {**operation.variables, "tweetId": tid, "includePromotedContent": False}
    async for account in paginate(
        client,
        operation,
        variables,
        timeline=lambda data: _retweeters(data, tid),
        pick=lambda page: page.users,
        limit=limit,
        referer=f"{BASE}/i/status/{tid}/retweets",
    ):
        yield account


def _retweeters(data: dict, tid: str) -> dict:
    timeline = dig(data, "retweeters_timeline", "timeline")
    if timeline is None:  # {"retweeters_timeline": {}}; a tweet without retweets has an empty timeline
        raise NotFoundError(f"Tweet {tid}: not found")
    return timeline


async def tweet_notes(client: XClient, tweet: str) -> list[CommunityNote]:
    """The Community Notes proposed on a tweet (id or URL), shown under it or not: see their ``status``."""
    tid = tweet_id(tweet)
    operation = operations.get("TweetNotesPageQuery")
    data = await client.graphql(operation, {**operation.variables, "tweetId": tid}, referer=f"{BASE}/i/status/{tid}")
    result = dig(data, "post", "result")
    if not result:
        raise NotFoundError(f"Tweet {tid}: not found")
    kinds = ("misleading_birdwatch_notes", "not_misleading_birdwatch_notes")
    notes = [parse_note(note) for kind in kinds for note in dig(result, kind, "notes") or []]
    return [note for note in notes if note]


async def tweet_edits(client: XClient, tweet: str) -> list[Tweet]:
    """The versions of a tweet (id or URL of any of them), newest first; the tweet alone if it was never edited."""
    tid = tweet_id(tweet)
    operation = operations.get("tweetEditHistoryQuery")
    data = await client.graphql(operation, {**operation.variables, "tweetId": tid}, referer=f"{BASE}/i/status/{tid}")
    result = dig(data, "tweet_result_by_rest_id", "result")
    if not result:
        raise NotFoundError(f"Tweet {tid}: not found")
    history = dig(result.get("tweet") or result, "edit_history_timeline", "timeline")
    versions = {version.id: version for version in parse_timeline(history or {}).tweets}
    if not versions:
        return [await get_tweet(client, tid)]
    return sorted(versions.values(), key=lambda version: int(version.id), reverse=True)
