"""Turn x.com's GraphQL answers into ``Tweet``, ``User`` and ``TwitterList`` models.

Timelines (search, user tweets...) are lists of ``instructions``: ``TimelineAddEntries`` brings items and cursors,
``TimelineReplaceEntry`` moves a cursor on the next pages, and ``TimelineAddToModule`` adds items to a module
(a group of items in one entry, like the lists of a list search) of an earlier page. A tweet result is a ``Tweet``,
a ``Tweet`` wrapped in ``TweetWithVisibilityResults``, or a ``TweetTombstone`` / ``TweetUnavailable`` without content.

Users come in two shapes: the current one (``core``, ``avatar``, ``relationship_counts``... next to ``rest_id``) and
the older ``legacy`` block. Both are read, the current one first.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from typing import Any

from xscrape.models import AccountAbout
from xscrape.models import Community
from xscrape.models import CommunityNote
from xscrape.models import Media
from xscrape.models import Tweet
from xscrape.models import TwitterList
from xscrape.models import User

TWITTER_DATE = "%a %b %d %H:%M:%S %z %Y"  # Mon Nov 23 17:11:36 +0000 2026


@dataclass
class Page:
    """One page of a timeline: its tweets, users and lists, and the cursor of the next page (None at the end)."""

    tweets: list[Tweet] = field(default_factory=list)
    users: list[User] = field(default_factory=list)
    lists: list[TwitterList] = field(default_factory=list)
    cursor: str | None = None
    #: entries of this page, the pinned tweet left out (it comes back on every page): 0 at the end of a timeline
    entries: int = 0


def parse_timeline(timeline: dict[str, Any]) -> Page:
    """Parse a ``timeline`` object (the one holding ``instructions``)."""
    page = Page()
    for content, pinned in _contents(timeline.get("instructions") or []):
        kind = content.get("__typename") or content.get("entryType")
        if kind in ("TimelineTimelineItem", "TimelineTimelineModule") and not pinned:
            page.entries += 1
        if kind == "TimelineTimelineCursor":
            if (content.get("cursorType") or content.get("cursor_type")) == "Bottom":
                page.cursor = content.get("value")
        elif kind == "TimelineTimelineItem":
            _add_item(page, content.get("itemContent") or {})
        elif kind == "TimelineTimelineModule":  # conversations, carousels, lists: several items in one entry
            for item in content.get("items") or []:
                _add_item(page, (item.get("item") or {}).get("itemContent") or {})
    return page


def _contents(instructions: list[dict[str, Any]]) -> Iterator[tuple[dict[str, Any], bool]]:
    """The ``content`` of each entry, in order, and whether it is the pinned tweet; items added to a module come
    as items of their own."""
    for instruction in instructions:
        pinned = (instruction.get("type") or instruction.get("__typename")) == "TimelinePinEntry"
        entries = [*(instruction.get("entries") or [])]
        if instruction.get("entry"):  # TimelineReplaceEntry, TimelinePinEntry
            entries.append(instruction["entry"])
        for entry in entries:
            yield entry.get("content") or {}, pinned
        for item in instruction.get("moduleItems") or []:  # TimelineAddToModule
            content = {"__typename": "TimelineTimelineItem", "itemContent": (item.get("item") or {}).get("itemContent")}
            yield content, False


def _add_item(page: Page, item: dict[str, Any]) -> None:
    kind = item.get("itemType") or item.get("__typename")
    if item.get("promotedMetadata") or item.get("promoted_metadata"):  # ads
        return
    if kind == "TimelineTweet":
        tweet = parse_tweet((item.get("tweet_results") or {}).get("result"))
        if tweet:
            page.tweets.append(tweet)
    elif kind == "TimelineUser":
        user = parse_user((item.get("user_results") or {}).get("result"))
        if user:
            page.users.append(user)
    elif kind == "TimelineTwitterList":
        twitter_list = parse_list(item.get("list"))
        if twitter_list:
            page.lists.append(twitter_list)


def _unwrap(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if not result:
        return None
    if result.get("__typename") == "TweetWithVisibilityResults":
        result = result.get("tweet")
    if result and result.get("details"):
        result = _from_new_app(result)
    if not result or not result.get("legacy"):  # TweetTombstone, TweetUnavailable
        return None
    return result


def _from_new_app(result: dict[str, Any]) -> dict[str, Any]:
    """A tweet of x.com's new web app (``details``, ``counts``...) in the shape of the former one."""
    details = result["details"]
    legacy = {
        **(result.get("legacy") or {}),
        **(result.get("counts") or {}),
        "full_text": details.get("full_text", ""),
        "created_at": details.get("created_at_ms"),
        "extended_entities": {"media": result.get("media_entities2") or []},
        "entities": {
            "hashtags": details.get("hashtag_entities"),
            "user_mentions": result.get("mention_entities"),
            "urls": result.get("url_entities"),
        },
        "in_reply_to_status_id_str": (result.get("reply_to_results") or {}).get("rest_id"),
    }
    return {**result, "legacy": legacy, "quoted_status_result": result.get("quoted_tweet_results"), "details": None}


def parse_tweet(result: dict[str, Any] | None) -> Tweet | None:
    """Parse a tweet result, or None for a deleted, withheld or otherwise unavailable tweet."""
    result = _unwrap(result)
    if result is None:
        return None
    legacy = result["legacy"]
    text = legacy.get("full_text", "")
    entities = legacy.get("entities") or {}
    # Long tweets: legacy.full_text is cut at 280 characters, the whole text is in note_tweet.
    note = ((result.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {}
    if note.get("text"):
        text = note["text"]
        entities = note.get("entity_set") or entities
    user = parse_user(((result.get("core") or {}).get("user_results") or {}).get("result"))
    quoted = (result.get("quoted_status_result") or {}).get("result")
    retweeted = (legacy.get("retweeted_status_result") or {}).get("result")
    return Tweet(
        id=result.get("rest_id") or legacy["id_str"],
        author=user,
        text=text,
        created_at=_date(legacy.get("created_at")),
        lang=legacy.get("lang"),
        replies=legacy.get("reply_count"),
        retweets=legacy.get("retweet_count"),
        quotes=legacy.get("quote_count"),
        likes=legacy.get("favorite_count"),
        bookmarks=legacy.get("bookmark_count"),
        views=_int((result.get("views") or {}).get("count")),
        media=[_media(m) for m in (legacy.get("extended_entities") or {}).get("media") or []],
        hashtags=[h["text"] for h in entities.get("hashtags") or [] if h.get("text")],
        mentions=[m["screen_name"] for m in entities.get("user_mentions") or [] if m.get("screen_name")],
        urls=[
            u.get("expanded_url") or u["url"]
            for u in entities.get("urls") or []
            if u.get("expanded_url") or u.get("url")
        ],
        reply_to=legacy.get("in_reply_to_status_id_str"),
        quoted=parse_tweet(quoted),
        retweeted=parse_tweet(retweeted),
    )


def parse_user(result: dict[str, Any] | None) -> User | None:
    if not result or result.get("__typename") not in (None, "User") or not result.get("rest_id"):
        return None  # UserUnavailable
    legacy = result.get("legacy") or {}
    core = result.get("core") or {}
    counts = result.get("relationship_counts") or {}
    verification = result.get("verification") or {}
    return User(
        id=result["rest_id"],
        username=core.get("screen_name") or legacy.get("screen_name", ""),
        name=core.get("name") or legacy.get("name", ""),
        description=(result.get("profile_bio") or {}).get("description") or legacy.get("description", ""),
        created_at=_date(core.get("created_at") or legacy.get("created_at")),
        followers=_first(counts.get("followers"), legacy.get("followers_count")),
        following=_first(counts.get("following"), legacy.get("friends_count")),
        tweets=_first((result.get("tweet_counts") or {}).get("tweets"), legacy.get("statuses_count")),
        verified=bool(
            result.get("is_blue_verified")
            or verification.get("is_blue_verified")
            or verification.get("verified")
            or legacy.get("verified"),
        ),
        protected=bool((result.get("privacy") or {}).get("protected") or legacy.get("protected")),
        location=(result.get("location") or {}).get("location") or legacy.get("location", ""),
        website=_website(result, legacy),
        avatar=_full_size_avatar(
            (result.get("avatar") or {}).get("image_url") or legacy.get("profile_image_url_https"),
        ),
        banner=(result.get("banner") or {}).get("image_url") or legacy.get("profile_banner_url"),
    )


def _website(result: dict[str, Any], legacy: dict[str, Any]) -> str | None:
    """The address of the profile's link: its expanded URL, else the t.co link."""
    entities = ((result.get("profile_bio") or {}).get("entities") or {}).get("url") or (
        legacy.get("entities") or {}
    ).get("url")
    for url in (entities or {}).get("urls") or []:
        if url.get("expanded_url"):
            return url["expanded_url"]
    return (result.get("website") or {}).get("url") or legacy.get("url") or None


def _full_size_avatar(url: str | None) -> str | None:
    # .../0ZxKlEKB_normal.jpg is 48x48; without the suffix it is the uploaded image
    return url.replace("_normal.", ".") if url else None


def parse_about(result: dict[str, Any] | None) -> AccountAbout | None:
    """The "About this account" data of an ``AboutAccountQuery`` user result, or None for an unavailable account."""
    user = parse_user(result)
    if user is None or result is None:
        return None
    about = result.get("about_profile") or {}
    changes = about.get("username_changes") or {}
    reason = (result.get("verification_info") or {}).get("reason") or {}
    return AccountAbout(
        user=user,
        country=about.get("account_based_in"),
        country_accurate=about.get("created_country_accurate"),
        location_accurate=about.get("location_accurate"),
        source=about.get("source"),
        affiliate=about.get("affiliate_username"),
        username_changes=_int(changes.get("count")),
        last_username_change=_millis(changes.get("last_changed_at_msec")),
        verified_type=(result.get("verification") or {}).get("verified_type"),
        verified_since=_millis(reason.get("verified_since_msec")),
        identity_verified=(result.get("verification_info") or {}).get("is_identity_verified"),
    )


def _millis(value: Any) -> datetime | None:
    """A date from milliseconds since the epoch (a string or a number); None for a missing or negative value."""
    millis = _int(value)
    if millis is None or millis < 0:  # some accounts carry an override far in the past
        return None
    return datetime.fromtimestamp(millis / 1000, UTC)


def parse_community(result: dict[str, Any] | None) -> Community | None:
    """A community, or None if it does not exist any more or is not visible (``CommunityUnavailable``)."""
    if not result or result.get("__typename") not in (None, "Community") or not result.get("rest_id"):
        return None
    banner = ((result.get("custom_banner_media_results") or {}).get("result") or {}).get("media_info") or {}
    return Community(
        id=result["rest_id"],
        name=result.get("name", ""),
        description=result.get("description") or "",
        created_at=_millis(result.get("created_at")),
        members=result.get("member_count"),
        topic=(result.get("primary_community_topic") or {}).get("topic_name"),
        join_policy=result.get("join_policy"),
        sensitive=bool(result.get("is_nsfw")),
        rules=[rule["name"] for rule in result.get("rules") or [] if rule.get("name")],
        banner=banner.get("original_img_url"),
        creator=parse_user((result.get("creator_results") or {}).get("result")),
    )


def parse_note(note: dict[str, Any]) -> CommunityNote | None:
    data = note.get("data_v1") or {}
    text = (data.get("summary") or {}).get("text")
    if not note.get("rest_id") or not text or note.get("deleted"):
        return None
    links = [(e.get("ref") or {}).get("url") for e in (data["summary"].get("entities") or [])]
    return CommunityNote(
        id=note["rest_id"],
        text=text,
        created_at=_millis(note.get("created_at")),
        status=note.get("rating_status"),
        classification=data.get("classification"),
        lang=note.get("language"),
        urls=[link for link in links if link],
        tags=note.get("helpful_tags") or [],
    )


def parse_list(result: dict[str, Any] | None) -> TwitterList | None:
    if not result or not (result.get("id_str") or result.get("rest_id")):
        return None
    created = result.get("created_at")  # milliseconds since the epoch
    return TwitterList(
        id=result.get("id_str") or result["rest_id"],
        name=result.get("name", ""),
        description=result.get("description", ""),
        created_at=datetime.fromtimestamp(created / 1000, UTC) if isinstance(created, int | float) else None,
        members=result.get("member_count"),
        subscribers=result.get("subscriber_count"),
        private=result.get("mode") == "Private",
        owner=parse_user((result.get("user_results") or {}).get("result")),
    )


def _media(media: dict[str, Any]) -> Media:
    kind = media.get("type", "photo")
    preview = media.get("media_url_https")
    info = media.get("original_info") or {}
    video = media.get("video_info") or {}
    if kind == "photo" or not video:
        url = f"{preview}?name=orig" if preview else media.get("expanded_url", "")
    else:  # video, animated_gif: the MP4 of highest bitrate (the other variant is an HLS playlist)
        mp4 = [v for v in video.get("variants") or [] if v.get("content_type") == "video/mp4"]
        best = max(mp4, key=lambda v: v.get("bitrate") or 0, default=None)
        url = best["url"] if best else media.get("expanded_url", "")
    return Media(
        kind=kind,
        url=url,
        preview=preview,
        width=info.get("width"),
        height=info.get("height"),
        duration_ms=video.get("duration_millis"),
    )


def _date(value: str | int | None) -> datetime | None:
    if not value:
        return None
    if isinstance(value, int):  # the new web app
        return _millis(value)
    try:
        return datetime.strptime(value, TWITTER_DATE)
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _first(*values: Any) -> Any:
    return next((v for v in values if v is not None), None)
