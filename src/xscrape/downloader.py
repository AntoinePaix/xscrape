"""Concurrent media downloads (photos, videos, GIFs) driven by an :class:`asyncio.Queue`.

A single *producer* turns tweets (usually a paginated async iterator) into :class:`DownloadJob` objects and puts them
on a bounded queue; ``concurrency`` *workers* take jobs off it and stream each file to disk with aiofiles. The bounded
queue gives back-pressure: pages of tweets are only fetched as fast as the workers download them.

Files are named ``<date>_<tweet id>_<n>.<ext>`` (``20261123_2124903027370774900_1.mp4``): sorted by date, and the
tweet of a file is ``https://x.com/i/status/<tweet id>``. A retweet gives the files of the retweeted tweet.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from urllib.parse import urlsplit

import aiofiles
from rich.progress import Progress
from rich.progress import TaskID

from xscrape.client import XClient
from xscrape.models import Media
from xscrape.models import Tweet

KNOWN_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4"}


@dataclass(frozen=True)
class DownloadJob:
    """One file to fetch: candidate urls (tried in order) and the destination path."""

    urls: tuple[str, ...]
    path: Path


@dataclass
class DownloadStats:
    downloaded: int = 0
    skipped: int = 0
    failed: list[tuple[Path, str]] = field(default_factory=list)
    bytes: int = 0


def _urls(media: Media) -> tuple[str, ...]:
    if media.kind == "photo" and "?" in media.url:
        return (media.url, media.url.split("?", 1)[0])  # original size, then the default one
    return (media.url,)


def _suffix(url: str, kind: str) -> str:
    suffix = Path(urlsplit(url).path).suffix.lower()
    if suffix in KNOWN_SUFFIXES:
        return suffix
    return ".jpg" if kind == "photo" else ".mp4"


def jobs_for(tweet: Tweet, directory: Path) -> list[DownloadJob]:
    """The files of a tweet (of the retweeted tweet, for a retweet)."""
    source = tweet.retweeted or tweet
    date = source.created_at.strftime("%Y%m%d") if source.created_at else "undated"
    return [
        DownloadJob(_urls(media), directory / f"{date}_{source.id}_{number}{_suffix(media.url, media.kind)}")
        for number, media in enumerate(source.media, 1)
    ]


def folder_name(query: str, max_length: int = 80) -> str:
    """A folder name for a search query: ``from:NASA filter:media`` gives ``from_NASA_filter_media``."""
    name = re.sub(r"[^\w#@-]+", "_", query, flags=re.UNICODE).strip("_.")
    return name[:max_length].rstrip("_") or "search"


async def with_media(tweets: AsyncIterator[Tweet], limit: int | None = None) -> AsyncIterator[Tweet]:
    """The tweets that have files (of their own, or of the tweet they retweet), up to ``limit`` of them."""
    count = 0
    async for tweet in tweets:
        if (tweet.retweeted or tweet).media:
            count += 1
            yield tweet
            if limit is not None and count >= limit:
                return


async def jobs_from(tweets: AsyncIterator[Tweet], directory: Path) -> AsyncIterator[DownloadJob]:
    async for tweet in tweets:
        for job in jobs_for(tweet, directory):
            yield job


class Downloader:
    """Downloads jobs with ``concurrency`` parallel workers, through ``client`` (its fingerprint and proxies).

    A file that exists is skipped unless ``overwrite``. Each file is written to ``<name>.part`` and renamed when
    complete. A failed url is tried ``attempts`` times before the next candidate url, then the job is reported failed.
    """

    def __init__(
        self,
        client: XClient,
        *,
        concurrency: int = 4,
        overwrite: bool = False,
        attempts: int = 2,
        progress: Progress | None = None,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be >= 1")
        self.client = client
        self.concurrency = concurrency
        self.overwrite = overwrite
        self.attempts = max(1, attempts)
        self.progress = progress

    async def run(self, jobs: AsyncIterator[DownloadJob]) -> DownloadStats:
        stats = DownloadStats()
        queue: asyncio.Queue[DownloadJob | None] = asyncio.Queue(maxsize=self.concurrency * 2)

        async def produce() -> None:
            error: Exception | None = None
            try:
                async for job in jobs:
                    await queue.put(job)
            except Exception as exc:  # the job source failed: let the workers finish what is queued
                error = exc
            for _ in range(self.concurrency):
                await queue.put(None)
            if error:
                raise error

        async def work() -> None:
            while (job := await queue.get()) is not None:
                await self._handle(job, stats)

        producer = asyncio.create_task(produce())
        workers = [asyncio.create_task(work()) for _ in range(self.concurrency)]
        tasks = [producer, *workers]
        try:
            await asyncio.gather(*workers)  # they stop once the producer queued its sentinels
            await producer  # re-raises a failure of the job source, after the queue was drained
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        return stats

    # ------------------------------------------------------------------ one job
    def _log(self, message: str) -> None:
        if self.progress:
            self.progress.console.print(message)

    async def _handle(self, job: DownloadJob, stats: DownloadStats) -> None:
        path = job.path
        if not self.overwrite and path.exists() and path.stat().st_size > 0:
            stats.skipped += 1
            self._log(f"[dim]= {path.name} (already there)[/]")
            return
        try:
            size = await self._fetch(job)
        except Exception as exc:
            stats.failed.append((path, str(exc)))
            self._log(f"[red]✗ {path.name}: {exc}[/]")
        else:
            # not `stats.bytes += await ...`: that reads the total before the await, and parallel workers lose bytes
            stats.bytes += size
            stats.downloaded += 1
            self._log(f"[green]✓[/] {path.name}")

    async def _fetch(self, job: DownloadJob) -> int:
        job.path.parent.mkdir(parents=True, exist_ok=True)
        part = job.path.with_name(job.path.name + ".part")
        task = self.progress.add_task(job.path.name, total=None) if self.progress else None
        last = "no url"
        try:
            for url in job.urls:
                for _ in range(self.attempts):
                    try:
                        size = await self._stream(url, part, task)
                    except Exception as exc:
                        last = f"{type(exc).__name__}: {exc}"
                        part.unlink(missing_ok=True)
                        continue
                    part.replace(job.path)
                    return size
            raise OSError(f"all {len(job.urls)} url(s) failed (last: {last})")
        finally:
            if self.progress and task is not None:
                self.progress.remove_task(task)

    async def _stream(self, url: str, part: Path, task: TaskID | None) -> int:
        async with self.client.stream(url) as response:
            if response.status_code != 200:
                raise OSError(f"HTTP {response.status_code}")
            expected = int(response.headers.get("content-length") or 0) or None
            if self.progress and task is not None:
                self.progress.update(task, total=expected)
            written = 0
            async with aiofiles.open(part, "wb") as out:
                async for chunk in response.aiter_content():
                    await out.write(chunk)
                    written += len(chunk)
                    if self.progress and task is not None:
                        self.progress.update(task, completed=written)
        if expected and written != expected:
            raise OSError(f"truncated download ({written}/{expected} bytes)")
        if not written:
            raise OSError("empty response")
        return written
