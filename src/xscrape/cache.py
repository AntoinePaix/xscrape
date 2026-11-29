"""SQLite cache (aiosqlite) of every user seen while scraping: tweet authors, quoted and retweeted authors, search
results, list owners and profiles.

Table
-----
``users``  user_id (PK), username, name, description, created_at, followers, following, tweets, verified,
           protected, location, website, avatar, banner, first_seen, last_seen

Records are merged on conflict: a missing value (``NULL``) never overwrites a known one. The cache saves requests:
``xscrape tweets USERNAME`` takes the user id from it instead of calling ``UserByScreenName``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC
from datetime import datetime
from pathlib import Path
from typing import Any

import aiosqlite

from xscrape.models import Tweet
from xscrape.models import TwitterList
from xscrape.models import User

# column -> User field ("user_id" is User.id)
USER_FIELDS = (
    "user_id",
    "username",
    "name",
    "description",
    "created_at",
    "followers",
    "following",
    "tweets",
    "verified",
    "protected",
    "location",
    "website",
    "avatar",
    "banner",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     TEXT PRIMARY KEY,
    username    TEXT,
    name        TEXT,
    description TEXT,
    created_at  TEXT,
    followers   INTEGER,
    following   INTEGER,
    tweets      INTEGER,
    verified    INTEGER,
    protected   INTEGER,
    location    TEXT,
    website     TEXT,
    avatar      TEXT,
    banner      TEXT,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username COLLATE NOCASE);
"""

UPSERT = (
    f"INSERT INTO users ({', '.join(USER_FIELDS)}, first_seen, last_seen) "
    f"VALUES ({', '.join(':' + f for f in USER_FIELDS)}, :now, :now) "
    "ON CONFLICT(user_id) DO UPDATE SET "
    + ", ".join(f"{f} = COALESCE(excluded.{f}, {f})" for f in USER_FIELDS[1:])
    + ", last_seen = excluded.last_seen"
)


def users_in(item: Tweet | User | TwitterList) -> Iterator[User]:
    """Every user an item holds: a tweet's author and those of its quoted and retweeted tweets, a list's owner."""
    if isinstance(item, User):
        yield item
    elif isinstance(item, TwitterList):
        if item.owner:
            yield item.owner
    else:
        if item.author:
            yield item.author
        for inner in (item.quoted, item.retweeted):
            if inner:
                yield from users_in(inner)


def to_record(user: User) -> dict[str, Any]:
    data = user.model_dump(mode="json")
    record = {"user_id": data.pop("id"), **{k: data.get(k) for k in USER_FIELDS[1:]}}
    for flag in ("verified", "protected"):
        record[flag] = int(record[flag]) if record[flag] is not None else None
    # empty strings are "not known" (a partial profile), not a value to overwrite with
    return {k: (None if v == "" else v) for k, v in record.items()}


def from_row(row: dict[str, Any]) -> User:
    values = {k: v for k, v in row.items() if k in USER_FIELDS[1:] and v is not None}
    return User(id=row["user_id"], **values)


class Cache:
    """Async SQLite cache. Use as ``async with Cache(path) as cache``; writes are buffered and flushed in batches."""

    FLUSH_EVERY = 200

    def __init__(self, path: Path) -> None:
        self.path = path
        self._db: aiosqlite.Connection | None = None
        self._users: dict[str, dict[str, Any]] = {}

    async def __aenter__(self) -> Cache:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(self.path)
        self._db.row_factory = sqlite3.Row
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.executescript(SCHEMA)
        await self._db.commit()
        return self

    async def __aexit__(self, *exc: object) -> None:
        try:
            await self.flush()
        finally:
            await self.db.close()

    @property
    def db(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("Cache is not open")
        return self._db

    # ------------------------------------------------------------------ writing
    async def observe(self, item: Tweet | User | TwitterList) -> None:
        """Remember every user of ``item`` (buffered: written every ``FLUSH_EVERY`` users, and on exit)."""
        for user in users_in(item):
            record = to_record(user)
            current = self._users.setdefault(record["user_id"], {})
            current.update({k: v for k, v in record.items() if v is not None})
        if len(self._users) >= self.FLUSH_EVERY:
            await self.flush()

    async def flush(self) -> None:
        if not self._users:
            return
        now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
        rows = [{**dict.fromkeys(USER_FIELDS), **record, "now": now} for record in self._users.values()]
        await self.db.executemany(UPSERT, rows)
        await self.db.commit()
        self._users.clear()

    # ------------------------------------------------------------------ reading
    async def find_user(self, username: str) -> User | None:
        """The most recently seen account with this username (case-insensitive), or None."""
        await self.flush()
        sql = "SELECT * FROM users WHERE username = ? COLLATE NOCASE ORDER BY last_seen DESC LIMIT 1"
        async with self.db.execute(sql, (username.lstrip("@"),)) as cursor:
            row = await cursor.fetchone()
        return from_row(dict(row)) if row else None

    async def find_user_by_id(self, user_id: str) -> User | None:
        """The account with this id, or None."""
        await self.flush()
        async with self.db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        return from_row(dict(row)) if row else None

    async def rows(self, search: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """Rows of ``users``, most recently seen first; ``search`` filters on (part of) the username or the name."""
        await self.flush()
        sql, params = "SELECT * FROM users", list[Any]()
        if search:
            sql += " WHERE username LIKE ? OR name LIKE ?"
            params += [f"%{search}%"] * 2
        sql += " ORDER BY last_seen DESC"
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        async with self.db.execute(sql, params) as cursor:
            return [dict(row) async for row in cursor]

    async def count(self) -> int:
        await self.flush()
        async with self.db.execute("SELECT COUNT(*) FROM users") as cursor:
            row = await cursor.fetchone()
        return row[0] if row else 0

    async def clear(self) -> None:
        self._users.clear()
        await self.db.execute("DELETE FROM users")
        await self.db.commit()
