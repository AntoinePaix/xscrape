"""The ``x-client-transaction-id`` header: x.com answers HTTP 404 to some GraphQL calls (search...) without it.

The web app signs each request with a value computed from the method, the path, the time, a key of the home page
(``<meta name="twitter-site-verification">``), an animation drawn in the home page's SVGs, and indices read from
its ``ondemand.s`` script. The computation is done by the XClientTransaction library
(https://github.com/iSarabjitDhiman/XClientTransaction); x-cli only fetches its inputs, through its own session.
"""

from __future__ import annotations

import bs4
from x_client_transaction import ClientTransaction
from x_client_transaction.utils import get_ondemand_file_url

from x_cli.errors import XError


class TransactionIds:
    """Generates ``x-client-transaction-id`` values from x.com's home page and its ``ondemand.s`` script."""

    def __init__(self, home_html: str, ondemand_js: str) -> None:
        try:
            self._ct = ClientTransaction(_soup(home_html), ondemand_js)
        except Exception as exc:  # the library raises bare Exceptions, IndexErrors... when x.com changes
            raise XError(f"Cannot compute x-client-transaction-id from x.com's home page: {exc}") from exc

    @staticmethod
    def ondemand_url(home_html: str) -> str:
        """URL of the ``ondemand.s`` script named by the home page."""
        try:
            return get_ondemand_file_url(_soup(home_html))
        except (AttributeError, IndexError) as exc:  # a regex did not match
            raise XError("Cannot find the ondemand.s script in x.com's home page.") from exc

    def generate(self, method: str, path: str) -> str:
        return self._ct.generate_transaction_id(method=method.upper(), path=path)


def _soup(html: str) -> bs4.BeautifulSoup:
    return bs4.BeautifulSoup(html, "html.parser")
