"""Command-line interface: ``xscrape search|user|about|tweets|followers|tweet|replies|list-tweets|download|...``."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from collections.abc import AsyncIterator
from collections.abc import Awaitable
from collections.abc import Callable
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from typing import Any
from typing import TypeVar

import typer
from pydantic import BaseModel
from rich.console import Console
from rich.logging import RichHandler
from rich.progress import BarColumn
from rich.progress import DownloadColumn
from rich.progress import Progress
from rich.progress import SpinnerColumn
from rich.progress import TextColumn
from rich.progress import TransferSpeedColumn
from rich.table import Table

from xscrape import __version__
from xscrape import operations
from xscrape.cache import Cache
from xscrape.client import XClient
from xscrape.communities import community_id
from xscrape.communities import community_members
from xscrape.communities import community_tweets
from xscrape.communities import get_community
from xscrape.config import BROWSERS
from xscrape.config import Settings
from xscrape.config import cache_path
from xscrape.config import check_browser
from xscrape.config import dotenv_candidates
from xscrape.config import load_env
from xscrape.config import ondemand_dir
from xscrape.config import parse_cookies
from xscrape.curl_import import credentials
from xscrape.curl_import import operation as curl_operation
from xscrape.curl_import import parse_curl
from xscrape.curl_import import update_env_file
from xscrape.downloader import Downloader
from xscrape.downloader import folder_name
from xscrape.downloader import jobs_from
from xscrape.downloader import with_media
from xscrape.errors import ConfigError
from xscrape.errors import XError
from xscrape.lists import list_id
from xscrape.lists import list_members
from xscrape.lists import list_subscribers
from xscrape.lists import list_tweets
from xscrape.proxies import ProxyPool
from xscrape.proxies import Rotation
from xscrape.proxies import load_proxy_file
from xscrape.proxies import mask_proxy
from xscrape.search import TWEET_PRODUCTS
from xscrape.search import Product
from xscrape.search import search
from xscrape.search import search_lists
from xscrape.search import search_users
from xscrape.timelines import T
from xscrape.transaction import OndemandCache
from xscrape.tweets import ReplySort
from xscrape.tweets import get_tweet
from xscrape.tweets import get_tweets
from xscrape.tweets import tweet_edits
from xscrape.tweets import tweet_id
from xscrape.tweets import tweet_notes
from xscrape.tweets import tweet_replies
from xscrape.tweets import tweet_retweeters
from xscrape.users import Tab
from xscrape.users import affiliates
from xscrape.users import followers
from xscrape.users import following
from xscrape.users import get_about
from xscrape.users import get_user
from xscrape.users import get_users
from xscrape.users import resolve_user
from xscrape.users import user_media
from xscrape.users import user_tweets

log = logging.getLogger("xscrape")
M = TypeVar("M", bound=BaseModel)
console = Console(stderr=True)
app = typer.Typer(
    help="Scrape tweets and profiles from the x.com (Twitter) web app with your browser session.",
    no_args_is_help=True,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)
config_app = typer.Typer(help="Credentials and GraphQL operations, from requests copied out of the browser.")
app.add_typer(config_app, name="config")
cache_app = typer.Typer(help="The local cache of the users seen while scraping.", no_args_is_help=True)
app.add_typer(cache_app, name="cache")


def _browser(value: str) -> str:
    """--browser: one of BROWSERS (any case, - or _), or auto; a usage error with the valid names otherwise."""
    try:
        return check_browser(value)
    except ConfigError as exc:
        raise typer.BadParameter(str(exc)) from exc


# Options shared by every command that talks to x.com.
BrowserOpt = Annotated[
    str,
    typer.Option(
        "--browser",
        callback=_browser,
        autocompletion=lambda: ["auto", *BROWSERS],
        metavar="BROWSER",
        help=(
            "Browser whose x.com cookies are used when XSCRAPE_COOKIES is not set: auto (the first one logged in to "
            f"x.com, the most used first) or one of {', '.join(BROWSERS)}."
        ),
    ),
]
ProxyOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--proxy",
        "-x",
        envvar="XSCRAPE_PROXY",
        help=(
            "Proxy to use; repeat for several (the first working one is kept). Formats: "
            "scheme://\\[user:pass@]host:port (http, https, socks4, socks5, socks5h), host:port or host:port:user:pass."
        ),
        rich_help_panel="Proxies",
    ),
]
ProxyFileOpt = Annotated[
    Path | None,
    typer.Option(
        "--proxy-file",
        envvar="XSCRAPE_PROXY_FILE",
        exists=True,
        dir_okay=False,
        readable=True,
        help="File with one proxy per line (# comments allowed).",
        rich_help_panel="Proxies",
    ),
]
ImpersonateOpt = Annotated[
    str,
    typer.Option("--impersonate", help="curl_cffi browser fingerprint.", rich_help_panel="Network"),
]
TimeoutOpt = Annotated[
    float,
    typer.Option("--timeout", min=1, help="Timeout of each request, in seconds.", rich_help_panel="Network"),
]
RetriesOpt = Annotated[
    int,
    typer.Option("--retries", min=0, help="Retries per request on network errors or 5xx.", rich_help_panel="Network"),
]
WaitOpt = Annotated[
    bool,
    typer.Option(
        "--wait/--no-wait",
        help="Wait for the end of the rate-limit window on HTTP 429 (--no-wait: stop).",
        rich_help_panel="Network",
    ),
]
VerboseOpt = Annotated[int, typer.Option("--verbose", "-v", count=True, help="Show debug logs (each request).")]
QuietOpt = Annotated[bool, typer.Option("--quiet", "-q", help="Only show warnings and errors.")]


@dataclass
class Network:
    browser: str = "auto"
    proxy: list[str] | None = None
    proxy_file: Path | None = None
    impersonate: str = "chrome"
    timeout: float = 30
    retries: int = 3
    wait: bool = True
    verbose: int = 0
    quiet: bool = False

    @classmethod
    def from_params(cls, params: dict[str, Any]) -> Network:
        """Build it from a command's parameters (its ``locals()``)."""
        values = {name: params[name] for name in cls.__dataclass_fields__}
        values["browser"] = str(values["browser"])
        return cls(**values)

    def proxy_pool(self) -> ProxyPool:
        values = list(self.proxy or [])
        if self.proxy_file:
            values += load_proxy_file(self.proxy_file)
        try:
            pool = ProxyPool(values, rotation=Rotation.sticky)
        except ValueError as exc:
            raise typer.BadParameter(str(exc), param_hint="--proxy/--proxy-file") from exc
        if pool:
            log.info("Using %d proxy(ies): %s", len(pool), ", ".join(mask_proxy(p) for p in pool.proxies[:3]))
        return pool


def _setup_logging(verbose: int, quiet: bool) -> None:
    level = logging.WARNING if quiet else logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=logging.WARNING,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_path=False, show_time=False)],
        force=True,
    )
    log.setLevel(level)


def _run(net: Network, work: Callable[[XClient, Cache], Awaitable[None]]) -> None:
    """Build the client and open the cache, run ``work(client, cache)``, and turn known errors into clean messages
    and exit codes."""
    _setup_logging(net.verbose, net.quiet)
    pool = net.proxy_pool()

    async def main() -> None:
        settings = Settings.load(net.browser)
        async with (
            XClient(
                settings,
                impersonate=net.impersonate,
                timeout=net.timeout,
                retries=net.retries,
                proxies=pool,
                wait_on_rate_limit=net.wait,
                ondemand_cache=OndemandCache(ondemand_dir()),
            ) as client,
            Cache(cache_path()) as cache,
        ):
            await work(client, cache)

    try:
        asyncio.run(main())
    except XError as exc:
        console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(1) from None
    except KeyboardInterrupt:
        console.print("[yellow]Interrupted[/]")
        raise typer.Exit(130) from None


@app.command()
def raw(
    name: Annotated[str, typer.Argument(help="GraphQL operation, e.g. SearchTimeline (see `xscrape config show`).")],
    variables: Annotated[
        str | None,
        typer.Option(
            "--variables",
            "-V",
            help="Variables as JSON (default: those of the imported request).",
        ),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the answer to this file instead of the terminal."),
    ] = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Call a GraphQL operation and print its raw JSON answer (to explore the API and save test fixtures)."""
    net = Network.from_params(locals())
    try:
        op = operations.get(name)
        values = json.loads(variables) if variables else op.variables
    except ValueError as exc:
        raise typer.BadParameter(f"not valid JSON: {exc}", param_hint="--variables") from exc
    except XError as exc:
        raise typer.BadParameter(str(exc), param_hint="NAME") from exc

    async def work(client: XClient, cache: Cache) -> None:
        data = await client.graphql(op, values)
        text = json.dumps(data, indent=2, ensure_ascii=False)
        if output:
            output.write_text(text + "\n", encoding="utf-8")
            log.info("%s -> %s", name, output)
        else:
            typer.echo(text)

    _run(net, work)


@app.command("search")
def search_command(
    query: Annotated[str, typer.Argument(help="Search query, with x.com's syntax: from:, since:, lang:, -filter:...")],
    product: Annotated[
        Product,
        typer.Option(
            "--product",
            "-p",
            case_sensitive=False,
            help="Tab of the search page: tweets (top, latest, media), accounts (people) or lists (lists).",
        ),
    ] = Product.latest,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, help="Maximum number of results.")] = 100,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the results to this file (JSON Lines) instead of the terminal."),
    ] = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Search tweets, people or lists and print them as JSON Lines (one result per line)."""
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        if product == Product.people:
            await _write_lines(_observed(cache, search_users(client, query, limit=limit)), output, "account")
        elif product == Product.lists:
            await _write_lines(_observed(cache, search_lists(client, query, limit=limit)), output, "list")
        else:
            await _write_lines(_observed(cache, search(client, query, product=product, limit=limit)), output, "tweet")

    _run(net, work)


InputOpt = Annotated[
    str | None,
    typer.Option(
        "--input",
        "-i",
        help="File with one value per line (blank lines and # comments ignored); - reads standard input.",
    ),
]


@app.command("user")
def user_command(
    usernames: Annotated[
        list[str] | None,
        typer.Argument(
            help="Usernames (with or without @), profile URLs, or user ids as id:11348282.", show_default=False
        ),
    ] = None,
    input_file: InputOpt = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the profile(s) to this file instead of the terminal."),
    ] = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Show the profile of an account as JSON, or of several accounts as JSON Lines (fetched in batches of 100).

    Profiles are always fetched from x.com, and saved in the cache.
    """
    refs = _read_refs(usernames, input_file, "USERNAME")
    net = Network.from_params(locals())

    async def many(client: XClient, cache: Cache) -> None:
        await _write_found(get_users(client, refs), cache, output, "account")

    if len(refs) > 1 or input_file is not None:
        _run(net, many)
        return
    username = refs[0]

    async def work(client: XClient, cache: Cache) -> None:
        user = await get_user(client, username)
        await cache.observe(user)
        text = user.model_dump_json(indent=2, exclude_none=True)
        if output:
            output.write_text(text + "\n", encoding="utf-8")
            log.info("@%s -> %s", user.username, output)
        else:
            typer.echo(text)

    _run(net, work)


@app.command("about")
def about_command(
    username: Annotated[
        str, typer.Argument(help="Username (with or without @), profile URL, or user id as id:11348282.")
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the result to this file (JSON) instead of the terminal."),
    ] = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Show the "About this account" panel of an account as JSON: country, creation source, username changes."""
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        about = await get_about(client, username)
        await cache.observe(about.user)
        data = about.model_dump(mode="json", exclude_none=True)
        # this answer has no bio nor location: leave them out rather than show them empty
        data["user"] = {key: value for key, value in data["user"].items() if value != ""}
        text = json.dumps(data, indent=2, ensure_ascii=False)
        if output:
            output.write_text(text + "\n", encoding="utf-8")
            log.info("@%s -> %s", about.user.username, output)
        else:
            typer.echo(text)

    _run(net, work)


TabOpt = Annotated[
    Tab,
    typer.Option(
        "--tab",
        "-t",
        case_sensitive=False,
        help="Tab of the profile: posts (own tweets and threads), replies, reposts or media.",
    ),
]


@app.command("tweets")
def tweets_command(
    username: Annotated[
        str, typer.Argument(help="Username (with or without @), profile URL, or user id as id:11348282.")
    ],
    tab: TabOpt = Tab.posts,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, help="Maximum number of tweets.")] = 100,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the tweets to this file (JSON Lines) instead of the terminal."),
    ] = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the tweets of an account from one tab of its profile, newest first, as JSON Lines.

    The user id is taken from the cache when the account was seen before (no profile request).
    """
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        tweets = user_tweets(client, username, tab=tab, limit=limit, cache=cache)
        await _write_lines(_observed(cache, tweets), output, "tweet")

    _run(net, work)


UsernameArg = Annotated[
    str, typer.Argument(help="Username (with or without @), profile URL, or user id as id:11348282.")
]
AccountLimitOpt = Annotated[int, typer.Option("--limit", "-n", min=1, help="Maximum number of accounts.")]
AccountOutputOpt = Annotated[
    Path | None,
    typer.Option("--output", "-o", help="Write the accounts to this file (JSON Lines) instead of the terminal."),
]


@app.command("followers")
def followers_command(
    username: UsernameArg,
    verified: Annotated[bool, typer.Option("--verified", help="Only the followers with a verified account.")] = False,
    limit: AccountLimitOpt = 100,
    output: AccountOutputOpt = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the followers of an account, most recent first, as JSON Lines (one account per line)."""
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        accounts = followers(client, username, verified=verified, limit=limit, cache=cache)
        await _write_lines(_observed(cache, accounts), output, "account")

    _run(net, work)


@app.command("following")
def following_command(
    username: UsernameArg,
    limit: AccountLimitOpt = 100,
    output: AccountOutputOpt = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the accounts an account follows, most recently followed first, as JSON Lines."""
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        accounts = following(client, username, limit=limit, cache=cache)
        await _write_lines(_observed(cache, accounts), output, "account")

    _run(net, work)


class SortOpt(StrEnum):
    """--sort of `replies`: the names of ReplySort."""

    relevance = "relevance"
    recent = "recent"
    likes = "likes"


@app.command("tweet")
def tweet_command(
    tweets: Annotated[
        list[str] | None,
        typer.Argument(help="Tweet ids or URLs (https://x.com/NASA/status/2124903027370774900).", show_default=False),
    ] = None,
    input_file: InputOpt = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the tweet(s) to this file instead of the terminal."),
    ] = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Show a tweet as JSON, or several tweets as JSON Lines (fetched in batches of 100, one request each)."""
    refs = _read_refs(tweets, input_file, "TWEET")
    for ref in refs:
        _check_ref(tweet_id, ref, "TWEET")
    net = Network.from_params(locals())

    async def many(client: XClient, cache: Cache) -> None:
        await _write_found(get_tweets(client, refs), cache, output, "tweet")

    if len(refs) > 1 or input_file is not None:
        _run(net, many)
        return
    tweet = refs[0]

    async def work(client: XClient, cache: Cache) -> None:
        found = await get_tweet(client, tweet)
        await cache.observe(found)
        text = found.model_dump_json(indent=2, exclude_none=True)
        if output:
            output.write_text(text + "\n", encoding="utf-8")
            log.info("Tweet %s -> %s", found.id, output)
        else:
            typer.echo(text)

    _run(net, work)


@app.command("replies")
def replies_command(
    tweet: Annotated[str, typer.Argument(help="Tweet id or URL.")],
    sort: Annotated[
        SortOpt,
        typer.Option("--sort", case_sensitive=False, help="Order of the replies, as on the page of the tweet."),
    ] = SortOpt.relevance,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, help="Maximum number of replies.")] = 100,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the replies to this file (JSON Lines) instead of the terminal."),
    ] = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the replies to a tweet (and the answers to them) as JSON Lines."""
    _check_ref(tweet_id, tweet, "TWEET")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        replies = tweet_replies(client, tweet, sort=ReplySort[sort.value], limit=limit)
        await _write_lines(_observed(cache, replies), output, "reply")

    _run(net, work)


@app.command("retweeters")
def retweeters_command(
    tweet: Annotated[str, typer.Argument(help="Tweet id or URL.")],
    limit: AccountLimitOpt = 100,
    output: AccountOutputOpt = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the accounts that retweeted a tweet as JSON Lines (x.com lists most of them, not all)."""
    _check_ref(tweet_id, tweet, "TWEET")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        await _write_lines(_observed(cache, tweet_retweeters(client, tweet, limit=limit)), output, "account")

    _run(net, work)


@app.command("list-tweets")
def list_tweets_command(
    twitter_list: Annotated[str, typer.Argument(help="List id or URL (https://x.com/i/lists/<id>).")],
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, help="Maximum number of tweets.")] = 100,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the tweets to this file (JSON Lines) instead of the terminal."),
    ] = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the tweets of a list, newest first, as JSON Lines (find lists with `search -p lists`)."""
    _check_ref(list_id, twitter_list, "LIST")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        await _write_lines(_observed(cache, list_tweets(client, twitter_list, limit=limit)), output, "tweet")

    _run(net, work)


def _read_refs(values: list[str] | None, input_file: str | None, hint: str) -> list[str]:
    """The values of the arguments, then those of ``--input`` (one per line); a usage error if there are none."""
    refs = [value.strip() for value in values or [] if value.strip()]
    if input_file is not None:
        try:
            text = sys.stdin.read() if input_file == "-" else Path(input_file).read_text(encoding="utf-8")
        except OSError as exc:
            raise typer.BadParameter(str(exc), param_hint="--input") from exc
        refs += [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not refs:
        raise typer.BadParameter(f"give at least one {hint}, or --input FILE.", param_hint=hint)
    return refs


async def _write_found(
    results: AsyncIterator[tuple[str, T | None]],
    cache: Cache,
    output: Path | None,
    kind: str,
) -> None:
    """Write the found items as JSON Lines, warn about the missing ones; exit code 1 if any is missing."""
    missing: list[str] = []

    async def found() -> AsyncIterator[T]:
        async for ref, item in results:
            if item is None:
                missing.append(ref)
            else:
                yield item

    await _write_lines(_observed(cache, found()), output, kind)
    if missing:
        shown = ", ".join(missing[:10]) + (f" and {len(missing) - 10} more" if len(missing) > 10 else "")
        log.warning("%d %s(s) not found (deleted, suspended or not visible): %s", len(missing), kind, shown)
        raise XError(f"{len(missing)} {kind}(s) not found.")


ListArg = Annotated[str, typer.Argument(help="List id or URL (https://x.com/i/lists/<id>).")]
CommunityArg = Annotated[str, typer.Argument(help="Community id or URL (https://x.com/i/communities/<id>).")]
TweetArg = Annotated[str, typer.Argument(help="Tweet id or URL.")]
TweetLimitOpt = Annotated[int, typer.Option("--limit", "-n", min=1, help="Maximum number of tweets.")]
LinesOutputOpt = Annotated[
    Path | None,
    typer.Option("--output", "-o", help="Write the results to this file (JSON Lines) instead of the terminal."),
]


@app.command("list-members")
def list_members_command(
    twitter_list: ListArg,
    limit: AccountLimitOpt = 100,
    output: AccountOutputOpt = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the members of a list (the accounts whose tweets it shows) as JSON Lines."""
    _check_ref(list_id, twitter_list, "LIST")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        await _write_lines(_observed(cache, list_members(client, twitter_list, limit=limit)), output, "account")

    _run(net, work)


@app.command("list-subscribers")
def list_subscribers_command(
    twitter_list: ListArg,
    limit: AccountLimitOpt = 100,
    output: AccountOutputOpt = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the accounts that follow a list as JSON Lines."""
    _check_ref(list_id, twitter_list, "LIST")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        await _write_lines(_observed(cache, list_subscribers(client, twitter_list, limit=limit)), output, "account")

    _run(net, work)


@app.command("affiliates")
def affiliates_command(
    username: UsernameArg,
    limit: AccountLimitOpt = 100,
    output: AccountOutputOpt = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the accounts affiliated with an organisation (none for most accounts) as JSON Lines."""
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        await _write_lines(_observed(cache, affiliates(client, username, limit=limit)), output, "account")

    _run(net, work)


@app.command("community")
def community_command(
    community: CommunityArg,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the community to this file (JSON) instead of the terminal."),
    ] = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Show a community as JSON: description, members, rules, creator."""
    _check_ref(community_id, community, "COMMUNITY")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        text = (await get_community(client, community)).model_dump_json(indent=2, exclude_none=True)
        if output:
            output.write_text(text + "\n", encoding="utf-8")
            log.info("Community %s -> %s", community_id(community), output)
        else:
            typer.echo(text)

    _run(net, work)


@app.command("community-tweets")
def community_tweets_command(
    community: CommunityArg,
    query: Annotated[str | None, typer.Option("--search", "-s", help="Only the tweets that match this search.")] = None,
    limit: TweetLimitOpt = 100,
    output: LinesOutputOpt = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the tweets of a community (all of them, or those that match --search) as JSON Lines."""
    _check_ref(community_id, community, "COMMUNITY")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        await _write_lines(
            _observed(cache, community_tweets(client, community, query=query, limit=limit)), output, "tweet"
        )

    _run(net, work)


@app.command("community-members")
def community_members_command(
    community: CommunityArg,
    limit: AccountLimitOpt = 100,
    output: AccountOutputOpt = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the members of a community as JSON Lines."""
    _check_ref(community_id, community, "COMMUNITY")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        await _write_lines(_observed(cache, community_members(client, community, limit=limit)), output, "account")

    _run(net, work)


@app.command("notes")
def notes_command(
    tweet: TweetArg,
    output: LinesOutputOpt = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the Community Notes proposed on a tweet, shown under it or not, as JSON Lines."""
    _check_ref(tweet_id, tweet, "TWEET")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        await _write_lines(_each(await tweet_notes(client, tweet)), output, "note")

    _run(net, work)


@app.command("edits")
def edits_command(
    tweet: TweetArg,
    output: LinesOutputOpt = None,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Print the versions of an edited tweet, newest first, as JSON Lines."""
    _check_ref(tweet_id, tweet, "TWEET")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        await _write_lines(_observed(cache, _each(await tweet_edits(client, tweet))), output, "version")

    _run(net, work)


def _check_ref(parse: Callable[[str], str], value: str, hint: str) -> None:
    """A usage error (exit code 2) for an id or URL that ``parse`` refuses."""
    try:
        parse(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint=hint) from exc


@app.command("download")
def download_command(
    username: Annotated[
        str | None,
        typer.Argument(help="Username, profile URL or id:USER_ID (or use --search, --list or --tweet)."),
    ] = None,
    query: Annotated[
        str | None,
        typer.Option("--search", "-s", help="Download from the results of this search instead of an account."),
    ] = None,
    list_ref: Annotated[
        str | None,
        typer.Option("--list", "-l", help="Download from the tweets of this list (id or URL) instead of an account."),
    ] = None,
    tweet_ref: Annotated[
        str | None,
        typer.Option("--tweet", help="Download the files of this one tweet (id or URL)."),
    ] = None,
    tab: TabOpt = Tab.posts,
    product: Annotated[
        Product,
        typer.Option(
            "--product",
            "-p",
            case_sensitive=False,
            help="With --search: tab of the search page, top, latest or media.",
        ),
    ] = Product.media,
    limit: Annotated[
        int | None,
        typer.Option(
            "--limit", "-n", min=1, help="Maximum number of tweets with media to download from (default: all)."
        ),
    ] = None,
    directory: Annotated[
        Path,
        typer.Option(
            "--dir",
            "-d",
            help="Download root folder: files go to DIR/USERNAME/, DIR/search/QUERY/ or DIR/list/LIST_ID/.",
        ),
    ] = Path("downloads"),
    concurrency: Annotated[
        int,
        typer.Option("--concurrency", "-c", min=1, max=32, help="Parallel downloads."),
    ] = 4,
    overwrite: Annotated[bool, typer.Option("--overwrite", help="Download again the files that exist.")] = False,
    browser: BrowserOpt = "auto",
    proxy: ProxyOpt = None,
    proxy_file: ProxyFileOpt = None,
    impersonate: ImpersonateOpt = "chrome",
    timeout: TimeoutOpt = 30,
    retries: RetriesOpt = 3,
    wait: WaitOpt = True,
    verbose: VerboseOpt = 0,
    quiet: QuietOpt = False,
) -> None:
    """Download the photos, videos and GIFs of an account (its posts tab by default) into DIR/USERNAME/, of the results
    of a search (--search, its media tab by default) into DIR/search/QUERY/, of the tweets of a list (--list) into
    DIR/list/LIST_ID/, or of one tweet (--tweet) into DIR/USERNAME/."""
    if sum(x is not None for x in (username, query, list_ref, tweet_ref)) != 1:
        raise typer.BadParameter(
            "give one of USERNAME, --search QUERY, --list LIST or --tweet TWEET.",
            param_hint="USERNAME / --search / --list / --tweet",
        )
    try:
        lid = list_id(list_ref) if list_ref is not None else None
        tid = tweet_id(tweet_ref) if tweet_ref is not None else None
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--list / --tweet") from exc
    if query is not None and product not in TWEET_PRODUCTS:
        raise typer.BadParameter("only top, latest and media hold tweets.", param_hint="--product")
    net = Network.from_params(locals())

    async def work(client: XClient, cache: Cache) -> None:
        if query is not None:
            target = directory / "search" / folder_name(query)
            tweets = _observed(cache, with_media(search(client, query, product=product), limit))
        elif lid is not None:
            target = directory / "list" / lid
            tweets = _observed(cache, with_media(list_tweets(client, lid), limit))
        elif tid is not None:
            tweet = await get_tweet(client, tid)
            source = tweet.retweeted or tweet
            target = directory / (source.author.username if source.author else "tweets")
            tweets = _observed(cache, _single(tweet))
        else:
            user = await resolve_user(client, username or "", cache)
            target = directory / user.username
            if tab == Tab.media:  # with the posts tab as a fallback, for the accounts marked as sensitive
                tweets = _observed(cache, user_media(client, user, limit=limit))
            else:
                tweets = _observed(cache, with_media(user_tweets(client, user, tab=tab), limit))
        progress = Progress(
            SpinnerColumn(),
            TextColumn("{task.description}"),
            BarColumn(),
            DownloadColumn(),
            TransferSpeedColumn(),
            console=console,
            transient=True,
            disable=quiet,
        )
        downloader = Downloader(client, concurrency=concurrency, overwrite=overwrite, progress=progress)
        with progress:
            stats = await downloader.run(jobs_from(tweets, target))
        console.print(
            f"[bold]{stats.downloaded}[/] downloaded ({stats.bytes / 1e6:.1f} MB), {stats.skipped} skipped, "
            f"{len(stats.failed)} failed -> {target}",
        )
        if stats.failed:
            raise typer.Exit(1)

    _run(net, work)


async def _single(item: T) -> AsyncIterator[T]:
    yield item


async def _each(items: Iterable[M]) -> AsyncIterator[M]:
    for item in items:
        yield item


async def _observed(cache: Cache, items: AsyncIterator[T]) -> AsyncIterator[T]:
    """Pass the items through, remembering their users in the cache."""
    async for item in items:
        await cache.observe(item)
        yield item


async def _write_lines(results: AsyncIterator[BaseModel], output: Path | None, kind: str) -> None:
    """Print each result as one JSON line, or write them to ``output``, as they come."""
    count = 0
    out = output.open("w", encoding="utf-8") if output else None
    try:
        async for result in results:
            line = result.model_dump_json(exclude_none=True)
            if out:
                out.write(line + "\n")
            else:
                typer.echo(line)
            count += 1
    finally:
        if out:
            out.close()
    log.info("%d %s(s)%s", count, kind, f" -> {output}" if output else "")


@config_app.command("import-curl")
def config_import_curl(
    curl_file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="File with a curl command.")],
    env_file: Annotated[Path, typer.Option("--env-file", help="`.env` file to update.")] = Path(".env"),
) -> None:
    """Save the session (cookies, bearer token) and the GraphQL operation of a request copied as cURL."""
    _setup_logging(0, False)
    try:
        request = parse_curl(curl_file.read_text(encoding="utf-8"))
        found = credentials(request)
        op = curl_operation(request)
        update_env_file(env_file, found)
        if op:
            operations.save(op)
    except XError as exc:
        console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(1) from None
    names = ", ".join(sorted(parse_cookies(found["XSCRAPE_COOKIES"])))
    console.print(f"[green]Updated {env_file}:[/] {', '.join(found)} (cookies: {names})")
    if op:
        console.print(
            f"[green]Saved operation[/] {op.name} ({op.method}, query id {op.query_id}) to {operations.OPERATIONS_FILE}"
        )
    else:
        console.print("[yellow]Not a GraphQL request:[/] only the session was saved.")


@config_app.command("show")
def config_show() -> None:
    """Show where the session comes from and which GraphQL operations are known (secrets are not shown)."""
    _setup_logging(0, False)
    env = load_env()
    files = [str(p) for p in dotenv_candidates() if p.is_file()]
    console.print(f"[bold].env files:[/] {', '.join(files) or 'none'}")
    if env.get("XSCRAPE_COOKIES"):
        console.print(f"[bold]Cookies:[/] XSCRAPE_COOKIES ({', '.join(sorted(parse_cookies(env['XSCRAPE_COOKIES'])))})")
    else:
        console.print("[bold]Cookies:[/] read from a browser (--browser; by default the first one logged in to x.com)")
    bearer = "XSCRAPE_BEARER" if env.get("XSCRAPE_BEARER") else "read from x.com's main script"
    console.print(f"[bold]Bearer token:[/] {bearer}")
    table = Table(title="GraphQL operations")
    for column in ("Name", "Method", "Query id", "Features"):
        table.add_column(column)
    for op in operations.all_operations().values():
        table.add_row(op.name, op.method, op.query_id, str(len(op.features)))
    console.print(table)


def _run_cache(work: Callable[[Cache], Awaitable[None]]) -> None:
    _setup_logging(0, False)

    async def main() -> None:
        async with Cache(cache_path()) as cache:
            await work(cache)

    asyncio.run(main())


@cache_app.command("users")
def cache_users(
    search_text: Annotated[
        str | None,
        typer.Option("--search", "-s", help="Only the users whose username or name contains this."),
    ] = None,
    limit: Annotated[int | None, typer.Option("--limit", "-n", min=1, help="Maximum number of users.")] = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the users to this file (JSON Lines) instead of a table."),
    ] = None,
) -> None:
    """List the cached users (every account seen while scraping), most recently seen first."""

    async def work(cache: Cache) -> None:
        rows = await cache.rows(search_text, limit)
        if output:
            with output.open("w", encoding="utf-8") as out:
                for row in rows:
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
            console.print(f"{len(rows)} user(s) -> {output}")
            return
        table = Table(title=f"Cached users ({len(rows)})")
        for column in ("Username", "Name", "Id", "Followers", "Last seen"):
            table.add_column(column, overflow="fold")
        for row in rows:
            followers = f"{row['followers']:,}" if row["followers"] is not None else ""
            table.add_row(row["username"] or "", row["name"] or "", row["user_id"], followers, row["last_seen"])
        Console().print(table)

    _run_cache(work)


@cache_app.command("stats")
def cache_stats() -> None:
    """Show where the cache is and how many users it holds."""

    async def work(cache: Cache) -> None:
        console.print(f"[bold]{cache.path}[/]: {await cache.count()} user(s)")
        scripts = OndemandCache(ondemand_dir()).files()
        for script in scripts:
            age = (time.time() - script.stat().st_mtime) / 3600
            console.print(f"[bold]{script}[/]: saved {age:.1f} h ago (downloaded again after 24 h)")
        if not scripts:
            console.print(f"[bold]{ondemand_dir()}[/]: no ondemand.s script saved")

    _run_cache(work)


@cache_app.command("clear")
def cache_clear(yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask.")] = False) -> None:
    """Delete every cached user, and the saved ondemand.s script."""
    if not yes:
        typer.confirm("Delete all cached users and the saved ondemand.s script?", abort=True)
    _run_cache(lambda cache: cache.clear())
    OndemandCache(ondemand_dir()).clear()
    console.print("[green]Cache cleared.[/]")


def _version(value: bool) -> None:
    if value:
        typer.echo(f"xscrape {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version, is_eager=True, help="Show version and exit."),
    ] = False,
) -> None:
    pass


def main() -> None:
    app()
