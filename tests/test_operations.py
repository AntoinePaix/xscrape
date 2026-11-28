import json

import pytest

from xscrape import operations
from xscrape.errors import ConfigError
from xscrape.operations import Operation

OP = Operation("SearchTimeline", "Q1", features={"f": True}, variables={"count": 20})


def test_payload_is_compact_json():
    params = OP.payload({"rawQuery": "a b", "count": 20})
    assert params == {"variables": '{"rawQuery":"a b","count":20}', "features": '{"f":true}'}
    assert "fieldToggles" in Operation("X", "Q", field_toggles={"t": 1}).payload({})
    assert OP.path == "/i/api/graphql/Q1/SearchTimeline"


def test_body():
    assert OP.body({"a": 1}) == {"variables": {"a": 1}, "features": {"f": True}, "queryId": "Q1"}


def test_saved_operations_override_and_round_trip():
    operations.save(OP)
    operations.save(Operation("UserTweets", "Q2"))
    assert operations.get("SearchTimeline") == OP
    assert set(operations.all_operations()) == {*operations.BUILTIN, "UserTweets"}
    assert json.loads(operations.OPERATIONS_FILE.read_text())["UserTweets"]["query_id"] == "Q2"


def test_unknown_operation():
    with pytest.raises(ConfigError, match="import-curl"):
        operations.get("Nope")
