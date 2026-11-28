import json
from urllib.parse import quote

import pytest

from xscrape.config import Settings
from xscrape.config import parse_cookies
from xscrape.curl_import import credentials
from xscrape.curl_import import operation
from xscrape.curl_import import parse_curl
from xscrape.curl_import import update_env_file
from xscrape.errors import ConfigError

VARIABLES = {"rawQuery": "python", "count": 20, "product": "Latest"}
FEATURES = {"rweb_video_screen_enabled": False, "view_counts_everywhere_api_enabled": True}


def get_curl() -> str:
    query = f"variables={quote(json.dumps(VARIABLES))}&features={quote(json.dumps(FEATURES))}"
    return (
        f"curl 'https://x.com/i/api/graphql/AbC-12_x/SearchTimeline?{query}' \\\n"
        "  -H 'authorization: Bearer BEARER123' \\\n"
        "  -H 'x-csrf-token: c0' \\\n"
        "  -b 'auth_token=a1; ct0=c0; lang=en' \\\n"
        "  -H 'user-agent: UA 1'"
    )


def test_get_request():
    request = parse_curl(get_curl())
    assert request.method == "GET"
    assert credentials(request) == {
        "XSCRAPE_COOKIES": "auth_token=a1; ct0=c0; lang=en",
        "XSCRAPE_BEARER": "BEARER123",
        "XSCRAPE_USER_AGENT": "UA 1",
    }
    op = operation(request)
    assert op is not None
    assert (op.name, op.query_id, op.method) == ("SearchTimeline", "AbC-12_x", "GET")
    assert (op.variables, op.features, op.field_toggles) == (VARIABLES, FEATURES, {})


def test_post_request():
    body = {"variables": {"tweet_text": "hi"}, "features": FEATURES, "queryId": "Q1"}
    curl = (
        "curl 'https://x.com/i/api/graphql/Q1/CreateTweet' -H 'cookie: auth_token=a1' "
        f"-H 'cookie: ct0=c0' --data-raw '{json.dumps(body)}'"
    )
    request = parse_curl(curl)
    op = operation(request)
    assert request.method == "POST" and op is not None
    assert (op.name, op.method, op.variables) == ("CreateTweet", "POST", {"tweet_text": "hi"})
    assert credentials(request)["XSCRAPE_COOKIES"] == "auth_token=a1; ct0=c0"


def test_not_graphql_and_errors():
    assert operation(parse_curl("curl 'https://x.com/home' -b 'a=1'")) is None
    with pytest.raises(ConfigError, match="No cookie"):
        credentials(parse_curl("curl 'https://x.com/home'"))
    with pytest.raises(ConfigError, match="No URL"):
        parse_curl("curl -H 'a: b'")


def test_env_file_round_trip(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("XSCRAPE_BEARER=old\nOTHER=1\n")
    update_env_file(env, credentials(parse_curl(get_curl())))
    assert "OTHER=1" in env.read_text()
    assert env.stat().st_mode & 0o777 == 0o600
    monkeypatch.setenv("XSCRAPE_ENV_FILE", str(env))
    settings = Settings.load()
    assert settings.cookies["auth_token"] == "a1" and settings.csrf_token == "c0"
    assert (settings.bearer, settings.user_agent) == ("BEARER123", "UA 1")


def test_cookies_after_a_json_cookie_are_kept():
    """x.com sets g_state={"i_l":1,...}: SimpleCookie stopped there and lost auth_token and ct0."""
    raw = 'guest_id=v1%3A1; g_state={"i_l":1,"i_ll":17}; auth_token=a1; ct0=c0; lang=en'
    assert parse_cookies(raw) == {
        "guest_id": "v1%3A1",
        "g_state": '{"i_l":1,"i_ll":17}',
        "auth_token": "a1",
        "ct0": "c0",
        "lang": "en",
    }
