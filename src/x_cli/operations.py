"""The GraphQL operations of the x.com web app: name, query id and feature flags.

The web app calls ``/i/api/graphql/<query id>/<name>`` with ``variables`` (what to fetch), ``features`` and
sometimes ``fieldToggles`` (flags of its current build). X changes the query ids and the flags with each release,
so they are not only built in: ``x-cli config import-curl`` saves the ones of a captured request to
``~/.config/x-cli/operations.json``, which overrides the built-in ones.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any

from x_cli.config import CONFIG_DIR
from x_cli.errors import ConfigError

OPERATIONS_FILE = CONFIG_DIR / "operations.json"


@dataclass(frozen=True)
class Operation:
    name: str
    query_id: str
    method: str = "GET"
    features: dict[str, Any] = field(default_factory=dict)
    field_toggles: dict[str, Any] = field(default_factory=dict)
    #: variables of the captured request, as an example of what this operation takes
    variables: dict[str, Any] = field(default_factory=dict)

    @property
    def path(self) -> str:
        return f"/i/api/graphql/{self.query_id}/{self.name}"

    def payload(self, variables: dict[str, Any]) -> dict[str, str]:
        """The query string (GET) of a call, JSON-encoded the way the web app does."""
        params = {"variables": _dumps(variables), "features": _dumps(self.features)}
        if self.field_toggles:
            params["fieldToggles"] = _dumps(self.field_toggles)
        return params

    def body(self, variables: dict[str, Any]) -> dict[str, Any]:
        """The JSON body of a call (POST)."""
        body: dict[str, Any] = {"variables": variables, "features": self.features, "queryId": self.query_id}
        if self.field_toggles:
            body["fieldToggles"] = self.field_toggles
        return body


def _dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))


# Built-in operations, filled in from captured requests (see the README, "Adding an operation").
BUILTIN: dict[str, Operation] = {}


def load_saved(path: Path | None = None) -> dict[str, Operation]:
    path = path or OPERATIONS_FILE
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {name: Operation(**data) for name, data in raw.items()}
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"{path} is not a valid operations file: {exc}") from exc


def save(operation: Operation, path: Path | None = None) -> None:
    """Add or replace an operation in the operations file."""
    path = path or OPERATIONS_FILE
    saved = {name: asdict(op) for name, op in load_saved(path).items()}
    saved[operation.name] = asdict(operation)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def all_operations(path: Path | None = None) -> dict[str, Operation]:
    return {**BUILTIN, **load_saved(path)}


def get(name: str, path: Path | None = None) -> Operation:
    operations = all_operations(path)
    if name not in operations:
        known = ", ".join(sorted(operations)) or "none yet"
        raise ConfigError(
            f"Unknown GraphQL operation {name!r} (known: {known}). Copy a request of the web app that uses it "
            "as cURL and run `x-cli config import-curl FILE`.",
        )
    return operations[name]
