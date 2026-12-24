"""What xscrape returns: tweets, users, lists and media, independent of the shape of x.com's raw JSON.

``xscrape.parser`` builds them from the GraphQL answers.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel
from pydantic import Field


class Media(BaseModel):
    kind: str  # photo, video, animated_gif
    url: str  # best quality: original photo, highest bitrate video
    preview: str | None = None
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None


class User(BaseModel):
    id: str
    username: str
    name: str = ""
    description: str = ""
    created_at: datetime | None = None
    followers: int | None = None
    following: int | None = None
    tweets: int | None = None
    verified: bool = False
    protected: bool = False
    location: str = ""
    website: str | None = None  # the address shown on the profile, not its t.co link
    avatar: str | None = None  # full size
    banner: str | None = None

    @property
    def url(self) -> str:
        return f"https://x.com/{self.username}"


class Tweet(BaseModel):
    id: str
    author: User | None = None
    text: str = ""
    created_at: datetime | None = None
    lang: str | None = None
    replies: int | None = None
    retweets: int | None = None
    quotes: int | None = None
    likes: int | None = None
    bookmarks: int | None = None
    views: int | None = None
    media: list[Media] = Field(default_factory=list)
    hashtags: list[str] = Field(default_factory=list)
    mentions: list[str] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    reply_to: str | None = None  # id of the tweet it answers
    quoted: Tweet | None = None
    retweeted: Tweet | None = None

    @property
    def url(self) -> str:
        username = self.author.username if self.author else "i"
        return f"https://x.com/{username}/status/{self.id}"


class TwitterList(BaseModel):
    """A list of accounts (x.com still calls them TwitterList)."""

    id: str
    name: str
    description: str = ""
    created_at: datetime | None = None
    members: int | None = None
    subscribers: int | None = None
    private: bool = False
    owner: User | None = None

    @property
    def url(self) -> str:
        return f"https://x.com/i/lists/{self.id}"


class AccountAbout(BaseModel):
    """The "About this account" panel of a profile: where and how the account was created, its renames."""

    user: User
    country: str | None = None  # the country the account is based in
    country_accurate: bool | None = None
    location_accurate: bool | None = None
    source: str | None = None  # how it was created or connected: "Web", "United States App Store"...
    affiliate: str | None = None  # username of the account it is affiliated with
    username_changes: int | None = None
    last_username_change: datetime | None = None
    verified_type: str | None = None  # "Government", "Business"... (None for a plain verified account)
    verified_since: datetime | None = None
    identity_verified: bool | None = None


class Community(BaseModel):
    """A community of x.com."""

    id: str
    name: str = ""
    description: str = ""
    created_at: datetime | None = None
    members: int | None = None
    topic: str | None = None
    join_policy: str | None = None  # "Open", "RestrictedJoinRequestsRequireModeratorApproval"...
    sensitive: bool = False
    rules: list[str] = Field(default_factory=list)
    banner: str | None = None
    creator: User | None = None

    @property
    def url(self) -> str:
        return f"https://x.com/i/communities/{self.id}"


class CommunityNote(BaseModel):
    """A Community Note proposed on a tweet, whether it is shown under it or not (see ``status``)."""

    id: str
    text: str
    created_at: datetime | None = None
    status: str | None = None  # "CurrentlyRatedHelpful" (shown), "NeedsMoreRatings", "CurrentlyRatedNotHelpful"
    classification: str | None = None  # "MisinformedOrPotentiallyMisleading" or "NotMisleading"
    lang: str | None = None
    urls: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)  # why it was rated helpful: "Clear", "GoodSources"...
