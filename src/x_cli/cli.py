"""Command-line interface: ``x-cli raw|config ...``."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from typing import Any

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

from x_cli import __version__
from x_cli import operations
from x_cli.client import XClient
from x_cli.config import Settings
from x_cli.config import dotenv_candidates
from x_cli.config import load_env
from x_cli.config import parse_cookies
from x_cli.curl_import import credentials
from x_cli.curl_import import operation as curl_operation
from x_cli.curl_import import parse_curl
from x_cli.curl_import import update_env_file
from x_cli.errors import XError
from x_cli.proxies import ProxyPool
from x_cli.proxies import Rotation
from x_cli.proxies import load_proxy_file
from x_cli.proxies import mask_proxy

log = logging.getLogger("x_cli")
console = Console(stderr=True)
app = typer.Typer(
    help="Scrape tweets and profiles from the x.com (Twitter) web app with your browser session.",
    no_args_is_help=True,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)
config_app = typer.Typer(help="Credentials and GraphQL operations, from requests copied out of the browser.")
app.add_typer(config_app, name="config")


class Browser(StrEnum):
    firefox = "firefox"
    chrome = "chrome"
    chromium = "chromium"
    brave = "brave"
    edge = "edge"
    opera = "opera"
    vivaldi = "vivaldi"
    librewolf = "librewolf"
    safari = "safari"


# Options shared by every command that talks to x.com.
BrowserOpt = Annotated[
    Browser,
    typer.Option("--browser", help="Browser whose x.com cookies are used (when X_CLI_COOKIES is not set)."),
]
ProxyOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--proxy",
        "-x",
        envvar="X_CLI_PROXY",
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
        envvar="X_CLI_PROXY_FILE",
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
    browser: str = "firefox"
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


def _run(net: Network, work) -> None:
    """Build the client, run ``work(client)``, and turn known errors into clean messages and exit codes."""
    _setup_logging(net.verbose, net.quiet)
    pool = net.proxy_pool()

    async def main() -> None:
        settings = Settings.load(net.browser)
        async with XClient(
            settings,
            impersonate=net.impersonate,
            timeout=net.timeout,
            retries=net.retries,
            proxies=pool,
            wait_on_rate_limit=net.wait,
        ) as client:
            await work(client)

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
    name: Annotated[str, typer.Argument(help="GraphQL operation, e.g. SearchTimeline (see `x-cli config show`).")],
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
    browser: BrowserOpt = Browser.firefox,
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

    async def work(client: XClient) -> None:
        data = await client.graphql(op, values)
        text = json.dumps(data, indent=2, ensure_ascii=False)
        if output:
            output.write_text(text + "\n", encoding="utf-8")
            log.info("%s -> %s", name, output)
        else:
            typer.echo(text)

    _run(net, work)


@config_app.command("import-curl")
def config_import_curl(
    curl_file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="File with a curl command.")],
    env_file: Annotated[Path, typer.Option("--env-file", help="`.env` file to update.")] = Path(".env"),
) -> None:
    """Save the session (cookies, bearer token) and the GraphQL operation of a request copied as cURL."""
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
    names = ", ".join(sorted(parse_cookies(found["X_CLI_COOKIES"])))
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
    env = load_env()
    files = [str(p) for p in dotenv_candidates() if p.is_file()]
    console.print(f"[bold].env files:[/] {', '.join(files) or 'none'}")
    if env.get("X_CLI_COOKIES"):
        console.print(f"[bold]Cookies:[/] X_CLI_COOKIES ({', '.join(sorted(parse_cookies(env['X_CLI_COOKIES'])))})")
    else:
        console.print("[bold]Cookies:[/] read from the browser (--browser)")
    bearer = "X_CLI_BEARER" if env.get("X_CLI_BEARER") else "read from x.com's main script"
    console.print(f"[bold]Bearer token:[/] {bearer}")
    table = Table(title="GraphQL operations")
    for column in ("Name", "Method", "Query id", "Features"):
        table.add_column(column)
    for op in operations.all_operations().values():
        table.add_row(op.name, op.method, op.query_id, str(len(op.features)))
    console.print(table)


def _version(value: bool) -> None:
    if value:
        typer.echo(f"x-cli {__version__}")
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
