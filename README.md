# x-cli

[![CI](https://github.com/AntoinePaix/x-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/AntoinePaix/x-cli/actions/workflows/ci.yml)

`x-cli` is a Python package and command-line tool that scrapes tweets and profiles from the x.com (Twitter) web
app, with the session of your browser.

- No API key: it calls the same GraphQL API as x.com's web app (`/i/api/graphql`), with your session cookies
- Requests with [curl_cffi](https://github.com/lexiforest/curl_cffi), impersonating a real browser's TLS fingerprint
- The GraphQL operations (query ids, feature flags) are imported from requests copied out of the browser, so a new
  x.com release needs no code change
- Waits for the end of the rate-limit window on HTTP 429; retries on network errors and 5xx
- HTTP(S) and SOCKS proxies with failover
- Command `x-cli`, or `python -m x_cli`, or use it as a library

Requires Python 3.11 or later.

> **Status: structure only.** The session, the GraphQL client, the request import and the `raw` command work. The
> scraping commands (search, user tweets, tweet details…) and the parser of the answers come next, from captured
> requests.

## Installation

Pick one of the options below. They all install the `x-cli` command.

### With uv

```bash
# As a tool, available everywhere:
uv tool install git+https://github.com/AntoinePaix/x-cli

# Or from a clone (runs from the project's own virtual environment):
git clone https://github.com/AntoinePaix/x-cli
cd x-cli
uv sync
uv run x-cli --help
```

### With pip

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install git+https://github.com/AntoinePaix/x-cli
```

## Usage

### Configuration

x-cli needs a logged-in x.com session: the `auth_token` and `ct0` cookies. It takes them, in this order:

1. from `X_CLI_COOKIES`, in the environment or a `.env` file (`$X_CLI_ENV_FILE`, `./.env`, then
   `~/.config/x-cli/.env`);
2. otherwise from the cookies of your browser (`--browser`, Firefox by default).

The simplest way to fill the `.env` file: in the browser, open the developer tools on x.com, find a request to
`/i/api/graphql/…` in the Network tab (for example `SearchTimeline` while searching), *Copy as cURL (POSIX)*, save
it to a file and run:

```bash
x-cli config import-curl request.curl   # session -> ./.env, GraphQL operation -> ~/.config/x-cli/operations.json
x-cli config show                       # where the session comes from, known operations (no secret shown)
```

| Variable | Description |
| --- | --- |
| `X_CLI_COOKIES` | Cookies of the session, as `name=value; name2=value2` (`auth_token` and `ct0` at least) |
| `X_CLI_BEARER` | Bearer token of the web app; without it, it is read from x.com's main script |
| `X_CLI_USER_AGENT` | User agent sent with the requests; default: the impersonated browser's |
| `X_CLI_ENV_FILE` | Path of a `.env` file to load first |

Real environment variables take precedence over the `.env` file. **Never commit `.env` or `*.curl` files**: they
hold your session. They are listed in `.gitignore`, and the pre-commit hooks refuse them.

### Commands

| Command | Description |
| --- | --- |
| `x-cli raw OPERATION [-V JSON] [-o FILE]` | Call an imported GraphQL operation and print its raw JSON answer |
| `x-cli config import-curl FILE` | Save the session and the GraphQL operation of a request copied as cURL |
| `x-cli config show` | Show where the session comes from and the known operations |

```bash
x-cli raw SearchTimeline                                   # with the variables of the imported request
x-cli raw SearchTimeline -V '{"rawQuery":"python","count":20,"querySource":"typed_query","product":"Latest"}' -o search.json
```

From a clone installed with `uv sync`, prefix the commands with `uv run`. The exit code is `1` on an error, `2` on a
usage error and `130` on Ctrl-C.

### Common options

Same options, with the same names, as in the other scraper repos:

| Option | Default | Description |
| --- | --- | --- |
| `-o`, `--output` | | `raw`: file to write the answer to |
| `-x`, `--proxy` | | Proxy to use; repeat for several (see [Proxies](#proxies)) |
| `--proxy-file` | | File with one proxy per line |
| `--impersonate` | `chrome` | curl_cffi browser fingerprint |
| `--timeout` | `30` | Timeout of each request, in seconds |
| `--retries` | `3` | Retries per request on network errors or 5xx responses |
| `-v`, `--verbose` | | Show debug logs (each request) |
| `-q`, `--quiet` | | Only show warnings and errors |
| `--version` | | Show the version and exit |

Options specific to x-cli:

| Option | Default | Description |
| --- | --- | --- |
| `--browser` | `firefox` | Browser whose x.com cookies are used when `X_CLI_COOKIES` is not set |
| `--wait / --no-wait` | `--wait` | On HTTP 429, wait for the end of the rate-limit window, or stop |
| `-V`, `--variables JSON` | the imported ones | `raw`: variables of the call |

## Proxies

```bash
x-cli raw SearchTimeline -x socks5h://user:pass@proxy.example:1080
x-cli raw SearchTimeline --proxy-file proxies.txt
```

- **Formats**: `scheme://[user:pass@]host:port` (`http`, `https`, `socks4`, `socks4a`, `socks5`, `socks5h`),
  `host:port`, or `host:port:user:pass`. The two short forms are treated as HTTP proxies.
- **Proxy file**: one proxy per line. Blank lines and `#` comments are ignored.
- **Environment variables**: `X_CLI_PROXY` (space-separated list) and `X_CLI_PROXY_FILE` set the same options as
  `--proxy` and `--proxy-file`. Without any proxy option, curl's own `HTTPS_PROXY` and `ALL_PROXY` variables still
  apply.
- **Rotation**: a logged-in session that changes address on every request looks suspicious, so the first working
  proxy is kept (`sticky` rotation). The next one is only used after a failure.
- **Failures**: if a request fails through a proxy (network error), the retry goes through a different proxy after
  a short pause. A proxy that fails 3 times in a row is skipped for 60 seconds. If every proxy is being skipped,
  they are all used anyway.
- **Logs**: proxy passwords are shown as `***`.

## Output

`raw` prints the `data` of the GraphQL answer as JSON, or writes it to `-o FILE`. The models of the scraped data
(`Tweet`, `User`, `Media` in `src/x_cli/models.py`) are defined; the commands that fill them come next.

## Library use

```python
import asyncio

from x_cli import Settings
from x_cli import XClient
from x_cli import operations


async def main():
    async with XClient(Settings.load("firefox")) as client:
        search = operations.get("SearchTimeline")
        data = await client.graphql(search, {**search.variables, "rawQuery": "python"})
        print(list(data))


asyncio.run(main())
```

`XClient` accepts `impersonate`, `timeout`, `retries`, `proxies` (a list of proxies or a `ProxyPool`),
`wait_on_rate_limit` and `language`. Errors raise `x_cli.XError` subclasses (`ConfigError`, `AuthError`,
`NotFoundError`, `RateLimitError`). The library logs with the `logging` module under the `x_cli` logger.

## How it works

- **Session.** The web app authenticates its API calls with the `auth_token` cookie, the `ct0` cookie echoed in the
  `x-csrf-token` header, and the bearer token of the web app (a constant of its main script, read from
  `abs.twimg.com/responsive-web/client-web/main.<hash>.js` when `X_CLI_BEARER` is not set).
- **GraphQL.** Each call is `/i/api/graphql/<query id>/<operation>` with `variables`, `features` and sometimes
  `fieldToggles` as JSON: a GET query string, or a POST body. x.com changes the query ids and the feature flags with
  its releases, so `config import-curl` saves those of a captured request to `~/.config/x-cli/operations.json`. A
  `404` or an error about features usually means it is time to import a fresh request.
- **Rate limits.** Each endpoint has a quota per 15-minute window. The answers give `x-rate-limit-remaining` and
  `x-rate-limit-reset`; on HTTP 429 the client waits until the reset (`--no-wait` to stop instead).

### Adding an operation

1. Capture a request of the web app that uses it and run `x-cli config import-curl FILE`.
2. Save a few answers with `x-cli raw NAME -V '…' -o tests/fixtures/NAME.json` (remove anything personal), then
   write the parser that turns them into `Tweet` / `User` models, tested offline against the fixtures.
3. Add the command in `cli.py`, and the operation to `BUILTIN` in `operations.py` if it should work without an
   import.

## Limitations

- A logged-in account is needed: x.com shows almost nothing to logged-out visitors.
- Timelines and searches end after a few hundred to a few thousand tweets, depending on the endpoint.
- Heavy use can get the account rate limited, locked or suspended. Keep the request rate reasonable and prefer a
  secondary account.
- This is unofficial and may break whenever x.com changes. Use it only for data you are allowed to collect, and
  respect X's Terms of Service and the privacy of the people whose posts you read.

## Development

The scraper repos (snapchat-cli, tiktok-scraper, vinted-api, scraping-classement-atout-france, tiktok-cli,
reddit-cli, ig-download, x-cli) share the same tooling: [uv](https://docs.astral.sh/uv/),
[ruff](https://docs.astral.sh/ruff/), [pytest](https://docs.pytest.org/), [pre-commit](https://pre-commit.com/) and
the same GitHub Actions pipeline.

```bash
uv sync --all-extras                # project + dev tools (pytest, ruff, pre-commit)
uv run pre-commit install           # once: run the hooks on every commit

uv run pytest                       # offline tests
uv run pytest -m live               # smoke tests against the real website
uv run ruff check --fix . && uv run ruff format .
uv run pre-commit run --all-files   # every hook, as the CI does
```

Without uv: `pip install -e . --group dev` (`--group` needs pip 25.1+), then run the same commands without
the `uv run` prefix.

- **Pre-commit hooks**: they block `.env` files, `.har` captures and `token.json` files, scan for secrets with
  gitleaks, refuse files over 1 MB, check YAML and TOML files, fix trailing whitespace and final newlines, run
  `ruff check --fix` and `ruff format`, and keep `uv.lock` in sync with `pyproject.toml`.
- **CI** (`.github/workflows/ci.yml`): on every push to `main` and every pull request, one job runs all the
  pre-commit hooks, and another runs the offline tests on Python 3.11, 3.12, 3.13 and 3.14.
- **Code style**: ruff with 120-character lines, one import per line and absolute imports only (see
  `pyproject.toml`).

This repo adds two hooks: captured `*.curl` requests are refused too, and so is any file holding an `auth_token=` or
`ct0=` cookie value. The live tests use your session and the imported operations, and are skipped without them.

### Repository layout

```
.github/workflows/ci.yml   lint (pre-commit) + tests on Python 3.11 to 3.14
src/x_cli/
├── cli.py          # command line (typer): raw, config import-curl, config show
├── client.py       # GraphQL client: curl_cffi, session headers, bearer token, retries, rate limits, proxies
├── config.py       # settings: .env / environment / browser cookies
├── operations.py   # GraphQL operations: query ids, feature flags, operations.json
├── curl_import.py  # session and operation from a request copied as cURL
├── proxies.py      # proxy parsing, rotation and failover
├── models.py       # Tweet / User / Media
└── errors.py       # error classes shown without a traceback
tests/              # pytest suite, live smoke tests
```

## License

[MIT](LICENSE)
