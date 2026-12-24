"""Profiles (``UserByScreenName``), the tabs of a profile page (posts, replies, reposts, media), and its followers and
following."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from collections.abc import Iterable
from enum import StrEnum
from typing import TYPE_CHECKING

from xscrape import operations
from xscrape.client import BASE
from xscrape.client import XClient
from xscrape.downloader import with_media
from xscrape.errors import NotFoundError
from xscrape.models import AccountAbout
from xscrape.models import Tweet
from xscrape.models import User
from xscrape.parser import parse_about
from xscrape.parser import parse_user
from xscrape.timelines import dig
from xscrape.timelines import paginate

if TYPE_CHECKING:
    from xscrape.cache import Cache

log = logging.getLogger(__name__)
PAGE_SIZE = 20  # what the web app asks for


class Tab(StrEnum):
    """The tabs of a profile page."""

    posts = "posts"  # the account's tweets and its own threads, no retweets
    replies = "replies"  # its tweets and its replies to anyone
    reposts = "reposts"  # its retweets
    media = "media"  # its tweets with photos, videos or GIFs


OPERATION = {
    Tab.posts: "UserOriginalsTimeline",
    Tab.replies: "UserRepliesTimeline",
    Tab.reposts: "UserRepostsTimeline",
    Tab.media: "UserVideoTimeline",
}
PATH = {Tab.posts: "", Tab.replies: "/with_replies", Tab.reposts: "/reposts", Tab.media: "/media"}


USER_ID = re.compile(r"^(?:id:|(?:https?://)?(?:www\.)?(?:x|twitter)\.com/i/user/)(\d+)/?$", re.IGNORECASE)


def user_id_of(value: str) -> str | None:
    """The user id of ``id:11348282`` or ``https://x.com/i/user/11348282``; None for a username.

    A bare number is a username: x.com usernames can be all digits.
    """
    match = USER_ID.match(value.strip())
    return match.group(1) if match else None


def clean_username(username: str) -> str:
    """``@NASA``, ``NASA`` and ``https://x.com/NASA`` all give ``NASA``."""
    name = username.strip().rstrip("/")
    if "/" in name:
        name = name.rsplit("/", 1)[1]
    return name.removeprefix("@")


async def get_user(client: XClient, username: str) -> User:
    """The profile of an account, from x.com; ``NotFoundError`` if it does not exist or is suspended.

    ``username`` is a username (``NASA``, ``@NASA``, a profile URL) or a user id (``id:11348282``,
    ``https://x.com/i/user/11348282``).
    """
    if (uid := user_id_of(username)) is not None:
        return await _get_user_by_id(client, uid)
    username = clean_username(username)
    operation = operations.get("UserByScreenName")
    variables = {**operation.variables, "screen_name": username}
    data = await client.graphql(operation, variables, referer=f"{BASE}/{username}")
    result = dig(data, "user", "result")
    user = parse_user(result)
    if user is None:
        reason = (result or {}).get("reason") or (result or {}).get("message") or "does not exist"
        raise NotFoundError(f"@{username}: {reason}.")
    return user


async def _get_user_by_id(client: XClient, uid: str) -> User:
    operation = operations.get("UserByRestId")
    data = await client.graphql(operation, {**operation.variables, "userId": uid}, referer=f"{BASE}/i/user/{uid}")
    result = dig(data, "user", "result")
    user = parse_user(result)
    if user is None:
        reason = (result or {}).get("reason") or (result or {}).get("message") or "does not exist"
        raise NotFoundError(f"User {uid}: {reason}.")
    return user


async def get_about(client: XClient, username: str) -> AccountAbout:
    """The "About this account" panel of an account: country, creation source, username changes, verification.

    The panel is looked up by username: a user id (``id:…``) costs one more request, to find it.
    """
    if user_id_of(username) is not None:
        username = (await get_user(client, username)).username
    username = clean_username(username)
    operation = operations.get("AboutAccountQuery")
    data = await client.graphql(
        operation, {**operation.variables, "screenName": username}, referer=f"{BASE}/{username}/about"
    )
    result = dig(data, "user_result_by_screen_name", "result")
    about = parse_about(result)
    if about is None:
        reason = (result or {}).get("reason") or (result or {}).get("message") or "does not exist"
        raise NotFoundError(f"@{username}: {reason}.")
    return about


async def resolve_user(client: XClient, username: str, cache: Cache | None = None) -> User:
    """The account of a username or user id: from the cache when it was seen before, else from x.com (then cached)."""
    uid = user_id_of(username)
    if cache:
        found = await (cache.find_user_by_id(uid) if uid is not None else cache.find_user(clean_username(username)))
        if found:
            return found
    user = await get_user(client, username)
    if cache:
        await cache.observe(user)
    return user


async def user_tweets(
    client: XClient,
    user: User | str,
    *,
    tab: Tab | str = Tab.posts,
    limit: int | None = None,
    cache: Cache | None = None,
) -> AsyncIterator[Tweet]:
    """Yield the tweets of an account from one tab of its profile, newest first.

    ``user`` is a ``User`` or a username (looked up in ``cache`` first). Only the account's own tweets are yielded:
    not the tweets it answers (replies tab) nor the "who to follow" suggestions. The pinned tweet comes first on the
    posts tab. Like search, a tab ends after a few hundred to a few thousand tweets.
    """
    tab = Tab(tab)
    if not isinstance(user, User):
        user = await resolve_user(client, user, cache)
    operation = operations.get(OPERATION[tab])
    variables = {**operation.variables, "userId": user.id, "count": PAGE_SIZE, "includePromotedContent": False}
    owner_id = user.id
    async for tweet in paginate(
        client,
        operation,
        variables,
        timeline=lambda data: dig(data, "user", "result", "timeline", "timeline"),
        pick=lambda page: [t for t in page.tweets if t.author and t.author.id == owner_id],
        limit=limit,
        referer=f"{BASE}/{user.username}{PATH[tab]}",
    ):
        yield tweet


async def user_media(
    client: XClient,
    user: User | str,
    *,
    limit: int | None = None,
    cache: Cache | None = None,
) -> AsyncIterator[Tweet]:
    """Yield the tweets with photos, videos or GIFs of an account, newest first.

    From its media tab; when that tab is empty, from its posts tab, keeping the tweets with media. x.com sends an
    empty media tab for the accounts it marks as sensitive (their profile opens with a warning), whose posts still
    hold the media. ``limit`` counts tweets with media in both cases.
    """
    if not isinstance(user, User):
        user = await resolve_user(client, user, cache)
    count = 0
    async for tweet in user_tweets(client, user, tab=Tab.media, limit=limit):
        count += 1
        yield tweet
    if count:
        return
    log.warning(
        "The media tab of @%s is empty (x.com empties it for accounts marked as sensitive): taking the media of its "
        "posts instead.",
        user.username,
    )
    async for tweet in with_media(user_tweets(client, user, tab=Tab.posts), limit):
        yield tweet


class Relation(StrEnum):
    """The lists of accounts of a profile page."""

    followers = "followers"
    verified_followers = "verified_followers"  # its followers with a verified account
    following = "following"


RELATION_OPERATION = {
    Relation.followers: "Followers",
    Relation.verified_followers: "BlueVerifiedFollowers",
    Relation.following: "Following",
}


async def user_relations(
    client: XClient,
    user: User | str,
    relation: Relation | str,
    *,
    limit: int | None = None,
    cache: Cache | None = None,
) -> AsyncIterator[User]:
    """Yield the followers, verified followers or followed accounts of an account, most recent first.

    ``user`` is a ``User`` or a username (looked up in ``cache`` first). Suspended accounts are left out. The list of
    a protected account is only visible to its followers. Like timelines, a long list ends after some thousands.
    """
    relation = Relation(relation)
    if not isinstance(user, User):
        user = await resolve_user(client, user, cache)
    operation = operations.get(RELATION_OPERATION[relation])
    variables = {**operation.variables, "userId": user.id, "count": PAGE_SIZE, "includePromotedContent": False}
    async for account in paginate(
        client,
        operation,
        variables,
        timeline=lambda data: dig(data, "user", "result", "timeline", "timeline"),
        pick=lambda page: page.users,
        limit=limit,
        referer=f"{BASE}/{user.username}/{relation.value}",
    ):
        yield account


def followers(
    client: XClient,
    user: User | str,
    *,
    verified: bool = False,
    limit: int | None = None,
    cache: Cache | None = None,
) -> AsyncIterator[User]:
    """Yield the followers of an account (only the verified ones with ``verified``), most recent first."""
    relation = Relation.verified_followers if verified else Relation.followers
    return user_relations(client, user, relation, limit=limit, cache=cache)


def following(
    client: XClient,
    user: User | str,
    *,
    limit: int | None = None,
    cache: Cache | None = None,
) -> AsyncIterator[User]:
    """Yield the accounts an account follows, most recently followed first."""
    return user_relations(client, user, Relation.following, limit=limit, cache=cache)


BATCH_SIZE = 100  # accounts per UsersByRestIds / UsersByScreenNames request


async def get_users(
    client: XClient,
    users: Iterable[str],
    *,
    batch_size: int = BATCH_SIZE,
) -> AsyncIterator[tuple[str, User | None]]:
    """Yield ``(username or id as given, User or None)`` for many accounts, ``batch_size`` per request.

    Usernames go to ``UsersByScreenNames``, user ids (``id:…``, ``https://x.com/i/user/…``) to ``UsersByRestIds``:
    at most two requests per batch instead of one per account. The accounts come in the order given, each once;
    None is an account that does not exist or is suspended.
    """
    refs = list(dict.fromkeys(user.strip() for user in users if user.strip()))
    by_name = operations.get("UsersByScreenNames")
    by_id = operations.get("UsersByRestIds")
    for start in range(0, len(refs), max(1, batch_size)):
        batch = refs[start : start + batch_size]
        ids = {ref: uid for ref in batch if (uid := user_id_of(ref)) is not None}
        names = {ref: clean_username(ref) for ref in batch if ref not in ids}
        found: dict[str, User | None] = {}
        if names:
            data = await client.graphql(
                by_name, {**by_name.variables, "screen_names": list(names.values())}, referer=f"{BASE}/home"
            )
            found.update(_match(list(names), data.get("users") or []))
        if ids:
            data = await client.graphql(
                by_id, {**by_id.variables, "userIds": list(ids.values())}, referer=f"{BASE}/home"
            )
            found.update(_match(list(ids), data.get("users") or []))
        for ref in batch:
            yield ref, found.get(ref)


def _match(refs: list[str], results: list) -> dict[str, User | None]:
    """The results of a batch, one per requested ref, in order (x.com answers ``null`` for a missing account)."""
    return {
        ref: parse_user((results[index] or {}).get("result")) if index < len(results) else None
        for index, ref in enumerate(refs)
    }


async def affiliates(client: XClient, user: User | str, *, limit: int | None = None) -> AsyncIterator[User]:
    """Yield the accounts affiliated with an organisation (``@NASA`` → ``@NASAHubble``...): none for most accounts.

    ``user`` is a ``User``, a username or a user id (one more request, to find the username).
    """
    if not isinstance(user, User) and user_id_of(user) is not None:
        user = await get_user(client, user)
    username = user.username if isinstance(user, User) else clean_username(user)
    operation = operations.get("affiliatesQuery")

    def timeline(data: dict) -> dict:
        if not dig(data, "user_result_by_screen_name", "result"):
            raise NotFoundError(f"@{username}: does not exist.")
        return dig(data, "user_result_by_screen_name", "result", "business_profile_team_timeline", "timeline") or {}

    async for account in paginate(
        client,
        operation,
        {**operation.variables, "screenName": username, "count": PAGE_SIZE},
        timeline=timeline,
        pick=lambda page: page.users,
        limit=limit,
        referer=f"{BASE}/{username}/affiliates",
    ):
        yield account
