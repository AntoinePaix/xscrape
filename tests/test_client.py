import asyncio
import json
import re
import time
from typing import Any

import pytest
from curl_cffi.requests.exceptions import RequestException

from test_transaction import HOME
from test_transaction import ONDEMAND_JS
from test_transaction import ONDEMAND_URL
from xscrape.client import XClient
from xscrape.config import Settings
from xscrape.errors import AuthError
from xscrape.errors import NotFoundError
from xscrape.errors import RateLimitError
from xscrape.errors import XError
from xscrape.operations import Operation

SETTINGS = Settings(cookies={"auth_token": "a1", "ct0": "c0"}, bearer="B1")
SEARCH = Operation("SearchTimeline", "Q1", features={"f": True})


class FakeResponse:
    def __init__(self, status: int = 200, body: Any = None, text: str | None = None, headers: dict | None = None):
        self.status_code = status
        self.text = text if text is not None else json.dumps(body)
        self.headers = headers or {}

    def json(self) -> Any:
        return json.loads(self.text)


class FakeSession:
    """Answers each request with the next answer; an exception is raised instead of returned."""

    def __init__(self, *answers: Any):
        self.answers = list(answers)
        self.requests: list[tuple[str, str, dict[str, Any]]] = []

    async def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.requests.append((method, url, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def close(self) -> None:
        pass


def call(*answers: Any, settings: Settings = SETTINGS, operation: Operation = SEARCH, **options: Any):
    session = FakeSession(*answers)
    options.setdefault("transaction_ids", False)  # tested on their own below
    client = XClient(settings, session=session, **options)
    client.retry_pause = 0
    return asyncio.run(client.graphql(operation, {"rawQuery": "python"})), session


def ok(data: dict) -> FakeResponse:
    return FakeResponse(200, {"data": data})


def test_get_sends_the_session_headers_and_json_params():
    data, session = call(ok({"x": 1}))
    assert data == {"x": 1}
    method, url, kwargs = session.requests[0]
    assert (method, url) == ("GET", "https://x.com/i/api/graphql/Q1/SearchTimeline")
    assert kwargs["params"] == {"variables": '{"rawQuery":"python"}', "features": '{"f":true}'}
    headers = kwargs["headers"]
    assert headers["authorization"] == "Bearer B1"
    assert headers["x-csrf-token"] == "c0"
    assert headers["x-twitter-auth-type"] == "OAuth2Session"
    assert "proxy" not in kwargs


def test_post_sends_a_json_body():
    _, session = call(ok({}), operation=Operation("CreateTweet", "Q2", method="POST"))
    method, _, kwargs = session.requests[0]
    assert method == "POST"
    assert kwargs["json"] == {"variables": {"rawQuery": "python"}, "features": {}, "queryId": "Q2"}


def test_5xx_and_network_errors_are_retried():
    data, session = call(FakeResponse(503, {}), RequestException("reset"), ok({"y": 2}))
    assert data == {"y": 2} and len(session.requests) == 3


def test_gives_up_after_the_retries():
    with pytest.raises(XError, match="Network error"):
        call(*[RequestException("reset")] * 3, retries=2)


def test_rate_limit_waits_for_the_window(monkeypatch):
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("xscrape.client.asyncio.sleep", sleep)
    reset = str(int(time.time()) + 30)
    data, _ = call(FakeResponse(429, {}, headers={"x-rate-limit-reset": reset}), ok({}))
    assert data == {} and 29 <= waits[0] <= 32


def test_rate_limit_without_waiting():
    with pytest.raises(RateLimitError):
        call(FakeResponse(429, {}), wait_on_rate_limit=False)


@pytest.mark.parametrize(("status", "error"), [(401, AuthError), (403, AuthError), (404, NotFoundError)])
def test_error_statuses(status, error):
    with pytest.raises(error):
        call(FakeResponse(status, {}))


def test_graphql_errors():
    with pytest.raises(XError, match="Bad query"):
        call(FakeResponse(200, {"errors": [{"message": "Bad query"}]}))
    data, _ = call(FakeResponse(200, {"data": {"a": 1}, "errors": [{"message": "one field failed"}]}))
    assert data == {"a": 1}


def test_bearer_is_read_from_the_main_script():
    script = "https://abs.twimg.com/responsive-web/client-web/main.0123abcd.js"
    token = "AAAAAAAAAAAAAAAAAAAAA" + "x" * 70
    home = FakeResponse(200, text=f'<script src="{script}"></script>')
    main = FakeResponse(200, text=f'a="{token}",b=1')
    _, session = call(home, main, ok({}), settings=Settings(cookies=SETTINGS.cookies))
    assert [url for _, url, _ in session.requests][:2] == ["https://x.com/i/jf/", script]
    assert session.requests[2][2]["headers"]["authorization"] == f"Bearer {token}"


def test_network_error_switches_proxy():
    _, session = call(RequestException("refused"), ok({}), proxies=["a:1", "b:2"])
    assert [kw["proxy"] for _, _, kw in session.requests] == ["http://a:1", "http://b:2"]


def test_transaction_id_header():
    _, session = call(
        FakeResponse(200, text=HOME), FakeResponse(200, text=ONDEMAND_JS), ok({}), ok({}), transaction_ids=True
    )
    assert [url for _, url, _ in session.requests[:2]] == ["https://x.com/i/jf/", ONDEMAND_URL]
    assert len(session.requests[2][2]["headers"]["x-client-transaction-id"]) > 80


def test_home_page_is_fetched_once_for_the_bearer_and_the_transaction_id():
    script = "https://abs.twimg.com/responsive-web/client-web/main.0123abcd.js"
    token = "AAAAAAAAAAAAAAAAAAAAA" + "x" * 70
    home = FakeResponse(200, text=HOME.replace("</body>", f'<script src="{script}"></script></body>'))
    main = FakeResponse(200, text=f'a="{token}"')
    _, session = call(
        home,
        main,
        FakeResponse(200, text=ONDEMAND_JS),
        ok({}),
        settings=Settings(cookies=SETTINGS.cookies),
        transaction_ids=True,
    )
    assert [url for _, url, _ in session.requests] == [
        "https://x.com/i/jf/",
        script,
        ONDEMAND_URL,
        "https://x.com/i/api/graphql/Q1/SearchTimeline",
    ]


def test_404_reloads_the_transaction_key_once():
    home, ondemand = FakeResponse(200, text=HOME), FakeResponse(200, text=ONDEMAND_JS)
    data, session = call(home, ondemand, FakeResponse(404, {}), home, ondemand, ok({"z": 1}), transaction_ids=True)
    assert data == {"z": 1} and len(session.requests) == 6
    with pytest.raises(NotFoundError, match="x-client-transaction-id"):
        call(home, ondemand, FakeResponse(404, {}), home, ondemand, FakeResponse(404, {}), transaction_ids=True)


def test_ondemand_script_is_reused_from_disk(tmp_path):
    from xscrape.transaction import OndemandCache

    cache = OndemandCache(tmp_path)
    home, ondemand = FakeResponse(200, text=HOME), FakeResponse(200, text=ONDEMAND_JS)
    _, first = call(home, ondemand, ok({}), transaction_ids=True, ondemand_cache=cache)
    assert [url for _, url, _ in first.requests][:2] == ["https://x.com/i/jf/", ONDEMAND_URL]

    _, second = call(home, ok({}), transaction_ids=True, ondemand_cache=cache)  # another run
    assert [url for _, url, _ in second.requests] == [
        "https://x.com/i/jf/",
        "https://x.com/i/api/graphql/Q1/SearchTimeline",
    ]
    assert second.requests[1][2]["headers"]["x-client-transaction-id"]


def test_unusable_saved_script_and_404_download_it_again(tmp_path):
    from xscrape.transaction import OndemandCache

    cache = OndemandCache(tmp_path)
    cache.directory.mkdir(exist_ok=True)
    cache.path(ONDEMAND_URL).write_text("not the script")
    home, ondemand = FakeResponse(200, text=HOME), FakeResponse(200, text=ONDEMAND_JS)
    _, session = call(home, ondemand, ok({}), transaction_ids=True, ondemand_cache=cache)
    assert [url for _, url, _ in session.requests][:2] == ["https://x.com/i/jf/", ONDEMAND_URL]
    assert cache.path(ONDEMAND_URL).read_text() == ONDEMAND_JS  # replaced

    # a 404 with a good saved copy: the retry downloads home and the script again, not the saved copy
    data, session = call(
        home, FakeResponse(404, {}), home, ondemand, ok({"z": 1}), transaction_ids=True, ondemand_cache=cache
    )
    assert data == {"z": 1}
    assert [url for _, url, _ in session.requests][2:4] == ["https://x.com/i/jf/", ONDEMAND_URL]


NEW_APP = '<html><meta name="twitter-site-verification" content="a2V5"/><script src="/x-web/entry.js"></script></html>'


def test_home_page_falls_back_when_a_page_serves_the_new_app():
    new_app, home = FakeResponse(200, text=NEW_APP), FakeResponse(200, text=HOME)
    _, session = call(new_app, home, FakeResponse(200, text=ONDEMAND_JS), ok({}), transaction_ids=True)
    assert [url for _, url, _ in session.requests][:3] == ["https://x.com/i/jf/", "https://x.com/home", ONDEMAND_URL]


def test_no_page_with_the_ondemand_script_is_a_clean_error():
    new_app = FakeResponse(200, text=NEW_APP)
    with pytest.raises(XError, match=r"x\.com has probably changed its web app"):
        call(new_app, new_app, transaction_ids=True)


# ---------------------------------------- x.com's new web app, when /i/jf/ no longer serves the former one
WEB = "https://abs.twimg.com/x-web/x-web"
ENTRY_URL = f"{WEB}/entry-client-c1acf086b7639.js"
PAGE_TOKEN = "AAAAAAAAAAAAAAAAAAAAA" + "y" * 70
NEW_HOME = re.sub(r"<script>.*?</script>", "", HOME).replace(
    "</body>",
    '<style id="loading-x-anim-css"></style><div id="loading-x-anim-svgs"></div>'
    f'<script src="{ENTRY_URL}"></script><script>h={{"Authorization":"Bearer {PAGE_TOKEN}"}}</script></body>',
)
ENTRY_JS = 'const d=["assets/ce11fd5967b8a.js","assets/startup-dynamic-c40a2ff89a901.js"]'
STARTUP_JS = "import(`./cother.js`).then(e=>e.x);yc??=R(()=>import(`./ccd75439ae229.js`).then(e=>e.default()),m([0]))"
NEW_APP_SCRIPTS = [ENTRY_URL, f"{WEB}/assets/startup-dynamic-c40a2ff89a901.js", f"{WEB}/assets/ccd75439ae229.js"]


def new_app_answers() -> list[FakeResponse]:
    return [FakeResponse(200, text=text) for text in (NEW_HOME, ENTRY_JS, STARTUP_JS, ONDEMAND_JS)]


GONE = FakeResponse(404, text="<html>Nothing to see here</html>")


def urls(session: FakeSession) -> list[str]:
    return [url for _, url, _ in session.requests]


def test_new_web_app_when_the_former_one_is_gone(tmp_path):
    from xscrape.transaction import OndemandCache

    cache = OndemandCache(tmp_path)
    no_bearer = Settings(cookies=SETTINGS.cookies)
    data, first = call(
        GONE, *new_app_answers(), ok({"a": 1}), settings=no_bearer, transaction_ids=True, ondemand_cache=cache
    )
    assert data == {"a": 1}
    assert urls(first)[:-1] == ["https://x.com/i/jf/", "https://x.com/home", *NEW_APP_SCRIPTS]
    headers = first.requests[-1][2]["headers"]
    assert headers["authorization"] == f"Bearer {PAGE_TOKEN}"  # read from the page: no main script any more
    assert len(headers["x-client-transaction-id"]) > 80
    assert [path.name for path in cache.files()] == ["entry-client-c1acf086b7639.js"]

    # another run: the script comes from the cache, only the pages are fetched
    _, second = call(GONE, FakeResponse(200, text=NEW_HOME), ok({}), transaction_ids=True, ondemand_cache=cache)
    assert urls(second)[:-1] == ["https://x.com/i/jf/", "https://x.com/home"]
    assert cache.clear() == 1


def test_new_web_app_when_the_former_one_is_half_removed():
    home = FakeResponse(200, text=HOME)  # the page is there, its ondemand.s script is not
    _, session = call(home, GONE, *new_app_answers(), ok({}), transaction_ids=True)
    assert urls(session)[:-1] == ["https://x.com/i/jf/", ONDEMAND_URL, "https://x.com/home", *NEW_APP_SCRIPTS]


@pytest.mark.parametrize(
    ("entry", "startup", "message"),
    [("nothing", None, "startup script"), (ENTRY_JS, "nothing", "transaction-id script")],
)
def test_new_web_app_changed_again_is_a_clean_error(entry, startup, message):
    answers = [FakeResponse(200, text=text) for text in (NEW_HOME, entry, startup) if text]
    with pytest.raises(XError, match=message):
        call(GONE, *answers, transaction_ids=True)


def test_a_network_error_does_not_try_the_other_page():
    with pytest.raises(XError, match="Network error"):
        call(RequestException("reset"), retries=0, transaction_ids=True)


def test_no_bearer_anywhere_is_a_clean_error():
    with pytest.raises(XError, match="XSCRAPE_BEARER"):
        call(GONE, GONE, settings=Settings(cookies=SETTINGS.cookies))
