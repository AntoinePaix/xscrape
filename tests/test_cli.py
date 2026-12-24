"""Smoke tests of the command-line interface (same tests in every repo with a CLI)."""

import json
import logging
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from xscrape import __version__
from xscrape import cli
from xscrape import operations
from xscrape.cli import app
from xscrape.operations import Operation

runner = CliRunner()

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


def plain_output(result) -> str:
    """Output without colour codes: Typer forces coloured help when GITHUB_ACTIONS is set."""
    return ANSI_ESCAPE.sub("", result.output)


@pytest.fixture(autouse=True)
def restore_logging():
    """The commands configure logging; undo it so later tests see a silent library again."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], logging.getLogger("xscrape").level
    yield
    root.handlers[:] = handlers
    logging.getLogger("xscrape").setLevel(level)


@pytest.fixture
def session(monkeypatch):
    """A session in the environment, and GraphQL calls answered without the network."""
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    operations.save(Operation("SearchTimeline", "Q1", variables={"rawQuery": "default"}))
    calls = []

    async def graphql(self, operation, variables, referer="https://x.com"):
        calls.append((operation.name, variables))
        return {"echo": variables}

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    return calls


def test_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert plain_output(result).strip() == f"xscrape {__version__}"


def test_help_lists_commands():
    result = runner.invoke(app, ["-h"])
    assert result.exit_code == 0
    commands = ("search", "user", "about", "tweets", "followers", "following", "tweet", "replies", "retweeters")
    for command in (*commands, "list-tweets", "download", "cache", "raw", "config"):
        assert command in plain_output(result)


@pytest.mark.parametrize(
    "command",
    [[name] for name in ("raw", "search", "user", "tweets", "followers", "following", "tweet", "replies")]
    + [["list-tweets"], ["download"], ["about"], ["retweeters"]]
    + [["list-members"], ["list-subscribers"], ["affiliates"], ["community"], ["community-tweets"]]
    + [["community-members"], ["notes"], ["edits"]],
)
def test_command_help(command):
    result = runner.invoke(app, [*command, "--help"])
    assert result.exit_code == 0
    for option in ("--proxy", "--proxy-file", "--impersonate", "--timeout", "--retries", "--verbose", "--quiet"):
        assert option in plain_output(result)


def test_raw_uses_the_imported_variables(session, tmp_path):
    result = runner.invoke(app, ["raw", "SearchTimeline", "-o", "out.json"])
    assert result.exit_code == 0, plain_output(result)
    assert session == [("SearchTimeline", {"rawQuery": "default"})]
    assert json.loads((tmp_path / "out.json").read_text()) == {"echo": {"rawQuery": "default"}}

    result = runner.invoke(app, ["raw", "SearchTimeline", "-V", '{"rawQuery": "python"}'])
    assert result.exit_code == 0
    assert json.loads(plain_output(result)) == {"echo": {"rawQuery": "python"}}


def test_raw_usage_errors(session):
    result = runner.invoke(app, ["raw", "SearchTimeline", "-V", "{not json"])
    assert result.exit_code == 2 and "not valid JSON" in plain_output(result)
    result = runner.invoke(app, ["raw", "Nope"])
    assert result.exit_code == 2 and "Unknown GraphQL operation" in plain_output(result)
    result = runner.invoke(app, ["raw", "SearchTimeline", "-x", "ftp://host:21"])
    assert result.exit_code == 2 and "Invalid proxy scheme" in plain_output(result)


def test_missing_session_is_a_clean_error(monkeypatch):
    operations.save(Operation("SearchTimeline", "Q1"))
    monkeypatch.setenv("XSCRAPE_COOKIES", "lang=en")
    result = runner.invoke(app, ["raw", "SearchTimeline"])
    assert result.exit_code == 1
    assert "missing cookie(s): auth_token, ct0" in plain_output(result)


def test_import_curl_then_show(tmp_path):
    (tmp_path / "req.curl").write_text(
        "curl 'https://x.com/i/api/graphql/Q9/UserTweets?variables=%7B%22userId%22%3A%2212%22%7D&features=%7B%7D' "
        "-H 'authorization: Bearer B9' -b 'auth_token=secret-a1; ct0=c0'",
    )
    result = runner.invoke(app, ["config", "import-curl", "req.curl"])
    assert result.exit_code == 0, plain_output(result)
    assert 'XSCRAPE_BEARER="B9"' in (tmp_path / ".env").read_text()
    assert operations.get("UserTweets").variables == {"userId": "12"}
    assert "secret-a1" not in plain_output(result)  # cookie names only, never values

    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert "UserTweets" in plain_output(result) and "Q9" in plain_output(result)
    assert "secret-a1" not in plain_output(result)


@pytest.fixture
def search_pages(monkeypatch):
    """GraphQL calls answered with the search fixtures, page after page."""
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    fixtures = Path(__file__).parent / "fixtures"
    pages = [json.loads((fixtures / f"search_page{n}.json").read_text()) for n in (1, 2, 3)]
    calls = []

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        calls.append(variables)
        return pages[len(calls) - 1]

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    return calls


def test_search_prints_json_lines(search_pages):
    result = runner.invoke(app, ["search", "python", "-n", "3", "-q"])
    assert result.exit_code == 0, plain_output(result)
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    assert [r["id"] for r in rows] == ["2001", "2002", "2003"]
    assert rows[0]["author"]["username"] == "user1" and "views" not in rows[1]  # None values are left out


def test_search_to_a_file_with_a_product(search_pages, tmp_path):
    result = runner.invoke(app, ["search", "from:user1", "-p", "top", "-o", "tweets.jsonl"])
    assert result.exit_code == 0, plain_output(result)
    assert len((tmp_path / "tweets.jsonl").read_text().splitlines()) == 8
    assert search_pages[0]["product"] == "Top" and search_pages[0]["rawQuery"] == "from:user1"
    assert "8 tweet(s)" in plain_output(result)


def test_search_people_and_lists(monkeypatch):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    fixtures = Path(__file__).parent / "fixtures"

    for product, name, expected in [
        ("people", "search_people_page1", "user1"),
        ("lists", "search_lists_page1", "Space news"),
    ]:
        answer = json.loads((fixtures / f"{name}.json").read_text())

        async def graphql(self, operation, variables, *, referer="https://x.com", answer=answer):
            return answer

        monkeypatch.setattr(cli.XClient, "graphql", graphql)
        result = runner.invoke(app, ["search", "data", "-p", product, "-n", "1", "-q"])
        assert result.exit_code == 0, plain_output(result)
        [row] = [json.loads(line) for line in result.stdout.splitlines()]
        assert expected in (row.get("username"), row.get("name"))


def test_user_and_tweets(monkeypatch, tmp_path):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    fixtures = Path(__file__).parent / "fixtures"
    names = ["user_by_screen_name", "user_tweets_page1", "user_tweets_page2", "user_tweets_page3"]
    answers = {name: json.loads((fixtures / f"{name}.json").read_text()) for name in names}
    calls = []

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        calls.append(operation.name)
        if operation.name == "UserByScreenName":
            return answers["user_by_screen_name"]
        return answers[f"user_tweets_page{calls.count('UserOriginalsTimeline')}"]

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    result = runner.invoke(app, ["user", "@user1", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert json.loads(result.stdout)["website"] == "https://example.com/"

    result = runner.invoke(app, ["tweets", "user1", "-o", "tweets.jsonl"])
    assert result.exit_code == 0, plain_output(result)
    rows = [json.loads(line) for line in (tmp_path / "tweets.jsonl").read_text().splitlines()]
    assert [r["id"] for r in rows] == ["3000", "3001", "3002", "3003", "3004", "3005"]
    assert "6 tweet(s)" in plain_output(result)


def test_download_and_cache_commands(monkeypatch, tmp_path):
    from contextlib import asynccontextmanager

    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    fixtures = Path(__file__).parent / "fixtures"
    profile = json.loads((fixtures / "user_by_screen_name.json").read_text())
    page = json.loads((fixtures / "search_page1.json").read_text())  # tweets with media, by user1 and others
    timeline = {
        "user": {"result": {"timeline": {"timeline": page["search_by_raw_query"]["search_timeline"]["timeline"]}}}
    }
    timeline["user"]["result"]["timeline"]["timeline"]["instructions"][0]["entries"][-1]["content"]["value"] = "END"
    calls = []

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        calls.append(operation.name)
        if operation.name == "UserByScreenName":
            return profile
        return timeline if variables.get("cursor") != "END" else {}

    class Body:
        def __init__(self):
            self.status_code = 200
            self.headers = {"content-length": "4"}

        async def aiter_content(self):
            yield b"data"

    @asynccontextmanager
    async def stream(self, url):
        yield Body()

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    monkeypatch.setattr(cli.XClient, "stream", stream)
    result = runner.invoke(app, ["download", "@user1", "-d", "out", "-q"])
    assert result.exit_code == 0, plain_output(result)
    files = sorted(p.name for p in (tmp_path / "out" / "user1").iterdir())
    # user1's tweets only: 2001 (photo), 2005 (retweet of 1998: its GIF); not user2's video
    assert files == ["20261123_1998_1.mp4", "20261123_2001_1.jpg"]
    assert "2 downloaded" in plain_output(result)
    assert calls == ["UserByScreenName", "UserOriginalsTimeline", "UserOriginalsTimeline"]  # posts tab by default

    calls.clear()
    result = runner.invoke(app, ["tweets", "user1", "-t", "reposts", "-n", "1", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert calls == ["UserRepostsTimeline"]  # the user id came from the cache

    result = runner.invoke(app, ["cache", "stats"])
    assert result.exit_code == 0 and "user(s)" in plain_output(result)
    result = runner.invoke(app, ["cache", "users", "-s", "user", "-o", "users.jsonl"])
    assert result.exit_code == 0, plain_output(result)
    usernames = {json.loads(line)["username"] for line in (tmp_path / "users.jsonl").read_text().splitlines()}
    assert usernames == {"user1", "user3"}  # user1's tweets, and the author of the retweeted tweet
    result = runner.invoke(app, ["cache", "users"])
    assert result.exit_code == 0 and "user3" in plain_output(result)
    from xscrape.config import ondemand_dir

    ondemand_dir().mkdir(parents=True)
    (ondemand_dir() / "ondemand.s.abc123a.js").write_text("script")
    result = runner.invoke(app, ["cache", "stats"])
    assert "ondemand.s.abc123a.js" in plain_output(result).replace("\n", "")
    result = runner.invoke(app, ["cache", "clear", "-y"])
    assert result.exit_code == 0 and not list(ondemand_dir().iterdir())
    result = runner.invoke(app, ["cache", "stats"])
    assert ": 0 user(s)" in " ".join(plain_output(result).split())  # Rich wraps the path wherever it is long


def test_download_from_a_search(monkeypatch, tmp_path):
    from contextlib import asynccontextmanager

    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    fixtures = Path(__file__).parent / "fixtures"
    pages = [json.loads((fixtures / f"search_page{n}.json").read_text()) for n in (1, 2, 3)]
    calls = []

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        calls.append((operation.name, variables["product"], variables["rawQuery"]))
        return pages[len(calls) - 1]

    class Body:
        def __init__(self):
            self.status_code = 200
            self.headers = {}

        async def aiter_content(self):
            yield b"data"

    @asynccontextmanager
    async def stream(self, url):
        yield Body()

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    monkeypatch.setattr(cli.XClient, "stream", stream)
    result = runner.invoke(app, ["download", "--search", "from:user1 filter:media", "-d", "out", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert calls[0] == ("SearchTimeline", "Media", "from:user1 filter:media")
    folder = tmp_path / "out" / "search" / "from_user1_filter_media"
    # every result's files, whoever the author: 2001 photo, 2002 video, 1998 GIF (retweeted by 2005)
    assert sorted(p.name for p in folder.iterdir()) == [
        "20261123_1998_1.mp4",
        "20261123_2001_1.jpg",
        "20261123_2002_1.mp4",
    ]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([], "give one of USERNAME, --search"),
        (["user1", "--search", "x"], "give one of USERNAME, --search"),
        (["--search", "x", "-p", "people"], "only top, latest and media"),
    ],
)
def test_download_usage_errors(args, message):
    result = runner.invoke(app, ["download", *args])
    assert result.exit_code == 2 and message in " ".join(plain_output(result).replace("│", " ").split())


def test_followers_and_following_commands(monkeypatch, tmp_path):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    fixtures = Path(__file__).parent / "fixtures"
    answers = {
        name: json.loads((fixtures / f"{name}.json").read_text())
        for name in ("user_by_screen_name", "relations_page1", "relations_page2")
    }
    calls = []

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        calls.append(operation.name)
        if operation.name == "UserByScreenName":
            return answers["user_by_screen_name"]
        return answers["relations_page2" if variables.get("cursor") else "relations_page1"]

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    result = runner.invoke(app, ["followers", "user1", "--verified", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert [json.loads(line)["username"] for line in result.stdout.splitlines()] == ["user1", "user2"]
    assert calls == ["UserByScreenName", "BlueVerifiedFollowers", "BlueVerifiedFollowers"]

    calls.clear()
    result = runner.invoke(app, ["following", "@user1", "-n", "1", "-o", "following.jsonl"])
    assert result.exit_code == 0, plain_output(result)
    assert len((tmp_path / "following.jsonl").read_text().splitlines()) == 1
    assert calls == ["Following"]  # user1 is in the cache now
    assert "1 account(s)" in plain_output(result)

    result = runner.invoke(app, ["cache", "users", "-o", "users.jsonl"])
    usernames = {json.loads(line)["username"] for line in (tmp_path / "users.jsonl").read_text().splitlines()}
    assert usernames == {"user1", "user2"}  # the listed accounts are cached


def test_tweet_replies_and_list_commands(monkeypatch, tmp_path):
    from contextlib import asynccontextmanager

    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    fixtures = Path(__file__).parent / "fixtures"

    def load(name):
        return json.loads((fixtures / f"{name}.json").read_text())

    pages = {
        "TweetDetail": [load(f"tweet_detail_page{n}") for n in (1, 2, 3)],
        "ListLatestTweetsTimeline": [load("list_tweets_page1"), load("list_tweets_page2")],
    }
    calls = []

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        calls.append((operation.name, variables.get("rankingMode")))
        if operation.name == "TweetResultByRestId":
            return load("tweet_result")
        return pages[operation.name][0 if not variables.get("cursor") else int(variables["cursor"][-1]) - 1]

    class Body:
        def __init__(self):
            self.status_code = 200
            self.headers = {}

        async def aiter_content(self):
            yield b"data"

    @asynccontextmanager
    async def stream(self, url):
        yield Body()

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    monkeypatch.setattr(cli.XClient, "stream", stream)

    result = runner.invoke(app, ["tweet", "https://x.com/user1/status/4001", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert json.loads(result.stdout)["id"] == "4001"

    result = runner.invoke(app, ["replies", "4001", "--sort", "likes", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert [json.loads(line)["id"] for line in result.stdout.splitlines()] == ["4002", "4003", "4004", "4005"]
    assert ("TweetDetail", "Likes") in calls

    result = runner.invoke(app, ["list-tweets", "https://x.com/i/lists/77", "-n", "2", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert [json.loads(line)["id"] for line in result.stdout.splitlines()] == ["5001", "5002"]

    result = runner.invoke(app, ["download", "--list", "77", "-d", "out", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert [p.name for p in (tmp_path / "out" / "list" / "77").iterdir()] == ["20261123_5001_1.jpg"]  # media only

    result = runner.invoke(app, ["download", "--tweet", "https://x.com/user1/status/4001", "-d", "out", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert [p.name for p in (tmp_path / "out" / "user1").iterdir()] == ["20261123_4001_1.jpg"]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["tweet", "https://x.com/NASA"], "not a tweet id or URL"),
        (["replies", "nope"], "not a tweet id or URL"),
        (["list-tweets", "nasa"], "not a list id or URL"),
        (["download", "--list", "nasa"], "not a list id or URL"),
        (["download", "NASA", "--tweet", "1"], "give one of USERNAME"),
    ],
)
def test_bad_tweet_and_list_references(args, message):
    result = runner.invoke(app, args)
    assert result.exit_code == 2 and message in " ".join(plain_output(result).replace("│", " ").split())


def test_about_command(monkeypatch, tmp_path):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    answer = json.loads((Path(__file__).parent / "fixtures" / "about_account.json").read_text())

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        assert operation.name == "AboutAccountQuery"
        return answer

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    result = runner.invoke(app, ["about", "@user1", "-q"])
    assert result.exit_code == 0, plain_output(result)
    data = json.loads(result.stdout)
    assert (data["country"], data["username_changes"], data["last_username_change"]) == (
        "France",
        2,
        "2023-07-26T02:56:42.387000Z",
    )
    assert "description" not in data["user"] and "location" not in data["user"]  # not sent: not shown empty

    result = runner.invoke(app, ["about", "user1", "-o", "about.json"])
    assert result.exit_code == 0 and json.loads((tmp_path / "about.json").read_text())["source"] == "Web"
    result = runner.invoke(app, ["cache", "users", "-o", "users.jsonl"])
    assert json.loads((tmp_path / "users.jsonl").read_text())["username"] == "user1"  # cached


def test_user_by_id(monkeypatch):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    answer = json.loads((Path(__file__).parent / "fixtures" / "user_by_screen_name.json").read_text())
    calls = []

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        calls.append((operation.name, variables))
        return answer

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    result = runner.invoke(app, ["user", "id:101", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert json.loads(result.stdout)["username"] == "user1"
    assert calls == [("UserByRestId", {"userId": "101"})]


def test_many_tweets_and_users(monkeypatch, tmp_path):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    fixtures = Path(__file__).parent / "fixtures"
    tweet = json.loads((fixtures / "tweet_result.json").read_text())["tweetResult"]["result"]
    profile = json.loads((fixtures / "user_by_screen_name.json").read_text())["user"]["result"]
    calls = []

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        calls.append(operation.name)
        if operation.name == "TweetResultsByRestIds":
            return {"tweetResult": [None if tid == "9" else {"result": tweet} for tid in variables["tweetIds"]]}
        return {"users": [{"result": profile} for _ in variables["screen_names"]]}

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    (tmp_path / "ids.txt").write_text("# my tweets\n4001\n\nhttps://x.com/user1/status/4001\n")
    result = runner.invoke(app, ["tweet", "-i", "ids.txt", "-q"])
    assert result.exit_code == 0, plain_output(result)
    assert [json.loads(line)["id"] for line in result.stdout.splitlines()] == ["4001"]  # one id, once
    assert calls == ["TweetResultsByRestIds"]

    result = runner.invoke(app, ["tweet", "4001", "9", "-o", "out.jsonl"])
    assert result.exit_code == 1  # one is missing
    assert len((tmp_path / "out.jsonl").read_text().splitlines()) == 1
    assert "1 tweet(s) not found" in plain_output(result)

    calls.clear()
    result = runner.invoke(app, ["user", "-i", "-", "-q"], input="user1\n@user1\n")
    assert result.exit_code == 0, plain_output(result)
    assert len(result.stdout.splitlines()) == 2 and calls == ["UsersByScreenNames"]

    result = runner.invoke(app, ["tweet"])
    assert result.exit_code == 2 and "give at least one TWEET" in " ".join(plain_output(result).split())
    result = runner.invoke(app, ["tweet", "4001", "nope"])
    assert result.exit_code == 2 and "not a tweet id or URL" in " ".join(plain_output(result).replace("│", " ").split())


def test_retweeters_command(monkeypatch, tmp_path):
    monkeypatch.setenv("XSCRAPE_COOKIES", "auth_token=a1; ct0=c0")
    monkeypatch.setenv("XSCRAPE_BEARER", "B1")
    fixtures = Path(__file__).parent / "fixtures"
    pages = [json.loads((fixtures / f"retweeters_page{n}.json").read_text()) for n in (1, 2)]

    async def graphql(self, operation, variables, *, referer="https://x.com"):
        assert operation.name == "Retweeters"
        return pages[1 if variables.get("cursor") else 0]

    monkeypatch.setattr(cli.XClient, "graphql", graphql)
    result = runner.invoke(app, ["retweeters", "https://x.com/user1/status/4001", "-o", "rt.jsonl"])
    assert result.exit_code == 0, plain_output(result)
    rows = [json.loads(line) for line in (tmp_path / "rt.jsonl").read_text().splitlines()]
    assert [r["username"] for r in rows] == ["user1", "user2"] and "2 account(s)" in plain_output(result)
    result = runner.invoke(app, ["retweeters", "nope"])
    assert result.exit_code == 2


def test_browser_defaults_to_auto(monkeypatch):
    seen = []

    def load(browser="auto"):
        seen.append(browser)
        raise cli.XError("stop here")

    monkeypatch.setattr(cli.Settings, "load", staticmethod(load))
    operations.save(Operation("SearchTimeline", "Q1"))
    runner.invoke(app, ["raw", "SearchTimeline"])
    runner.invoke(app, ["raw", "SearchTimeline", "--browser", "firefox"])
    assert seen == ["auto", "firefox"]


@pytest.mark.parametrize(
    ("value", "expected"), [("crome", "did you mean chrome?"), ("netscape", "one of: chrome, edge")]
)
def test_unknown_browser_is_a_usage_error(session, value, expected):
    result = runner.invoke(app, ["raw", "SearchTimeline", "--browser", value])
    text = " ".join(plain_output(result).replace("│", " ").split())
    assert result.exit_code == 2 and f"Unknown browser '{value}'" in text and expected in text
    assert session == []  # nothing was sent
