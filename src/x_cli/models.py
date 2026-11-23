"""What x-cli returns: tweets, users and media, independent of the shape of x.com's raw JSON.

The parser that builds them from the GraphQL answers comes with the first operation (see the README).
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
