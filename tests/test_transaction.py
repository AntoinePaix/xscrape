"""x-client-transaction-id: the library runs on a made-up home page and ondemand.s script of the same shape."""

import base64
import time

import pytest

from x_cli.errors import XError
from x_cli.transaction import TransactionIds

KEY = bytes(range(10, 58))  # the 48 bytes of twitter-site-verification
ONDEMAND_URL = "https://abs.twimg.com/responsive-web/client-web/ondemand.s.0a1b2ca.js"
ONDEMAND_JS = "x=(a[2], 16),y=(b[12], 16),z=(c[14], 16),w=(d[7], 16)"  # row index, then the key bytes of the frame time


def frame(n: int) -> str:
    # 16 rows of 11 numbers: 3 + 3 colour values, a rotation, 4 cubic-bezier values
    rows = "C".join(" ".join(str((n * 7 + r * 11 + i * 23) % 256) for i in range(11)) for r in range(16))
    return f'<svg id="loading-x-anim-{n}"><g><path d="M0"/><path d="M 10,30 C{rows}"/></g></svg>'


HOME = (
    f'<html><head><meta name="twitter-site-verification" content="{base64.b64encode(KEY).decode()}"/></head><body>'
    + "".join(frame(n) for n in range(4))
    + '<script>e={,20:"main",77:"ondemand.s",88:"vendor"};h={,20:"aaaa",77:"0a1b2c",88:"bbbb"}</script></body></html>'
)


def test_ondemand_url_comes_from_the_home_page():
    assert TransactionIds.ondemand_url(HOME) == ONDEMAND_URL


def test_generated_id_carries_the_key_time_and_request_hash():
    ids = TransactionIds(HOME, ONDEMAND_JS)
    value = ids.generate("get", "/i/api/graphql/Q1/SearchTimeline")
    raw = base64.b64decode(value + "=" * (-len(value) % 4))
    payload = bytes(b ^ raw[0] for b in raw[1:])  # the first byte is the random XOR mask
    assert len(payload) == 48 + 4 + 16 + 1
    assert payload[:48] == KEY
    seconds = int.from_bytes(payload[48:52], "little")
    assert abs(seconds - (time.time() - 1682924400)) < 5
    assert payload[-1] == 3
    other = ids.generate("GET", "/i/api/graphql/Q2/UserTweets")
    assert other != value  # the path is part of the hash


def test_unusable_pages_are_clean_errors():
    with pytest.raises(XError, match=r"ondemand\.s"):
        TransactionIds.ondemand_url("<html></html>")
    with pytest.raises(XError, match="x-client-transaction-id"):
        TransactionIds("<html></html>", ONDEMAND_JS)
