"""Scrape tweets and profiles from the x.com (Twitter) web app with your browser session."""

import logging
from importlib.metadata import version

from x_cli.client import XClient
from x_cli.config import Settings
from x_cli.errors import AuthError
from x_cli.errors import ConfigError
from x_cli.errors import NotFoundError
from x_cli.errors import RateLimitError
from x_cli.errors import XError
from x_cli.models import Media
from x_cli.models import Tweet
from x_cli.models import User
from x_cli.operations import Operation
from x_cli.proxies import ProxyPool
from x_cli.proxies import Rotation

__version__ = version("x-cli")

# A library stays silent unless the application configures logging.
logging.getLogger(__name__).addHandler(logging.NullHandler())

__all__ = [
    "AuthError",
    "ConfigError",
    "Media",
    "NotFoundError",
    "Operation",
    "ProxyPool",
    "RateLimitError",
    "Rotation",
    "Settings",
    "Tweet",
    "User",
    "XClient",
    "XError",
    "__version__",
]
