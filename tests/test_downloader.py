import asyncio
from contextlib import asynccontextmanager
from datetime import UTC
from datetime import datetime
from pathlib import Path

import pytest

from xscrape.downloader import Downloader
from xscrape.downloader import DownloadJob
from xscrape.downloader import jobs_for
from xscrape.downloader import jobs_from
from xscrape.models import Media
from xscrape.models import Tweet

PHOTO = Media(kind="photo", url="https://pbs.twimg.com/media/P.jpg?name=orig")
VIDEO = Media(kind="video", url="https://video.twimg.com/amplify_video/1/vid/720x1280/V.mp4?tag=14")
GIF = Media(kind="animated_gif", url="https://video.twimg.com/tweet_video/G.mp4")
DATE = datetime(2026, 11, 23, 17, 0, tzinfo=UTC)


class FakeResponse:
    def __init__(self, status: int, body: bytes, length: int | None = None):
        self.status_code = status
        self.body = body
        self.headers = {"content-length": str(len(body) if length is None else length)}

    async def aiter_content(self):
        for i in range(0, len(self.body), 4):
            await asyncio.sleep(0)  # let the other workers run
            yield self.body[i : i + 4]


class FakeClient:
    """``stream(url)`` answers from ``files`` (url -> response, or an exception), and records the urls."""

    def __init__(self, files: dict):
        self.files = files
        self.urls: list[str] = []

    @asynccontextmanager
    async def stream(self, url: str):
        self.urls.append(url)
        answer = self.files.get(url, FakeResponse(404, b""))
        if isinstance(answer, Exception):
            raise answer
        yield answer


def test_jobs_names_and_retweets(tmp_path):
    tweet = Tweet(id="2001", created_at=DATE, media=[PHOTO, VIDEO])
    assert jobs_for(tweet, tmp_path) == [
        DownloadJob(
            ("https://pbs.twimg.com/media/P.jpg?name=orig", "https://pbs.twimg.com/media/P.jpg"),
            tmp_path / "20261123_2001_1.jpg",
        ),
        DownloadJob((VIDEO.url,), tmp_path / "20261123_2001_2.mp4"),
    ]
    retweet = Tweet(id="2002", created_at=DATE, retweeted=Tweet(id="1998", media=[GIF]))
    assert jobs_for(retweet, tmp_path) == [DownloadJob((GIF.url,), tmp_path / "undated_1998_1.mp4")]
    assert jobs_for(Tweet(id="3"), tmp_path) == []


async def tweets(*items: Tweet):
    for item in items:
        yield item


def download(client, jobs, **options):
    return asyncio.run(Downloader(client, **options).run(jobs))


def test_downloads_in_parallel_and_skips_existing(tmp_path):
    files = {
        PHOTO.url: FakeResponse(200, b"photo-bytes"),
        VIDEO.url: FakeResponse(200, b"video-bytes-longer"),
        GIF.url: FakeResponse(200, b"gif"),
    }
    items = [Tweet(id="1", created_at=DATE, media=[PHOTO, VIDEO]), Tweet(id="2", created_at=DATE, media=[GIF])]
    stats = download(FakeClient(files), jobs_from(tweets(*items), tmp_path), concurrency=3)
    assert (stats.downloaded, stats.skipped, stats.failed) == (3, 0, [])
    assert stats.bytes == len(b"photo-bytes") + len(b"video-bytes-longer") + len(b"gif")  # no update lost
    assert (tmp_path / "20261123_1_2.mp4").read_bytes() == b"video-bytes-longer"
    assert not list(tmp_path.glob("*.part"))

    client = FakeClient(files)
    stats = download(client, jobs_from(tweets(*items), tmp_path))
    assert (stats.downloaded, stats.skipped, client.urls) == (0, 3, [])


def test_falls_back_to_the_next_url_and_reports_failures(tmp_path):
    plain = "https://pbs.twimg.com/media/P.jpg"
    files = {
        PHOTO.url: FakeResponse(403, b""),
        plain: FakeResponse(200, b"smaller"),
        VIDEO.url: FakeResponse(200, b"cut", length=10),  # truncated
        GIF.url: OSError("connection reset"),
    }
    client = FakeClient(files)
    items = [Tweet(id="1", created_at=DATE, media=[PHOTO, VIDEO, GIF])]
    stats = download(client, jobs_from(tweets(*items), tmp_path), concurrency=1)
    assert stats.downloaded == 1 and (tmp_path / "20261123_1_1.jpg").read_bytes() == b"smaller"
    assert client.urls.count(PHOTO.url) == 2  # tried twice, then the plain url
    reasons = {path.name: reason for path, reason in stats.failed}
    assert "truncated" in reasons["20261123_1_2.mp4"] and "connection reset" in reasons["20261123_1_3.mp4"]
    assert not (tmp_path / "20261123_1_2.mp4").exists() and not list(tmp_path.glob("*.part"))


def test_a_failing_source_is_raised_after_the_queued_jobs(tmp_path):
    async def broken():
        yield DownloadJob((GIF.url,), tmp_path / "a.mp4")
        raise RuntimeError("page 2 failed")

    with pytest.raises(RuntimeError, match="page 2 failed"):
        download(FakeClient({GIF.url: FakeResponse(200, b"gif")}), broken())
    assert Path(tmp_path / "a.mp4").read_bytes() == b"gif"


def test_concurrency_must_be_positive():
    with pytest.raises(ValueError):
        Downloader(FakeClient({}), concurrency=0)


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("from:NASA filter:media", "from_NASA_filter_media"),
        ("#eclipse lang:en", "#eclipse_lang_en"),
        ("  ../../etc  ", "etc"),
        ("éclipse totale", "éclipse_totale"),
        ("?!", "search"),
        ("x" * 200, "x" * 80),
    ],
)
def test_folder_name(query, name):
    from xscrape.downloader import folder_name

    assert folder_name(query) == name


def test_with_media_keeps_tweets_with_files_up_to_the_limit():
    from xscrape.downloader import with_media

    items = [
        Tweet(id="1"),
        Tweet(id="2", media=[PHOTO]),
        Tweet(id="3", retweeted=Tweet(id="30", media=[GIF])),  # the retweeted tweet's files
        Tweet(id="4"),
        Tweet(id="5", media=[VIDEO]),
    ]

    async def collect(limit):
        return [t.id async for t in with_media(tweets(*items), limit)]

    assert asyncio.run(collect(None)) == ["2", "3", "5"]
    assert asyncio.run(collect(2)) == ["2", "3"]
