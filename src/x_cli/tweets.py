"""One tweet (``TweetResultByRestId``) and the replies to it (``TweetDetail``), as on the page of a tweet."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from enum import StrEnum

from x_cli import operations
from x_cli.client import BASE
from x_cli.client import XClient
from x_cli.errors import NotFoundError
from x_cli.models import Tweet
from x_cli.parser import parse_tweet
from x_cli.timelines import dig
from x_cli.timelines import paginate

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
