"""Scrape tweets and profiles from the x.com (Twitter) web app with your browser session."""

import logging
from importlib.metadata import version

from x_cli.cache import Cache
from x_cli.client import XClient
from x_cli.config import Settings
from x_cli.downloader import Downloader
from x_cli.downloader import DownloadJob
from x_cli.downloader import DownloadStats
from x_cli.downloader import folder_name
from x_cli.downloader import jobs_for
from x_cli.downloader import jobs_from
from x_cli.downloader import with_media
from x_cli.errors import AuthError
from x_cli.errors import ConfigError
from x_cli.errors import NotFoundError
from x_cli.errors import RateLimitError
from x_cli.errors import XError
from x_cli.lists import list_tweets
from x_cli.models import AccountAbout
from x_cli.models import Media
from x_cli.models import Tweet
from x_cli.models import TwitterList
from x_cli.models import User
from x_cli.operations import Operation
from x_cli.parser import Page
from x_cli.parser import parse_about
from x_cli.parser import parse_list
from x_cli.parser import parse_timeline
from x_cli.parser import parse_tweet
from x_cli.parser import parse_user
from x_cli.proxies import ProxyPool
from x_cli.proxies import Rotation
from x_cli.search import Product
from x_cli.search import search
from x_cli.search import search_lists
from x_cli.search import search_users
from x_cli.transaction import OndemandCache
from x_cli.tweets import ReplySort
from x_cli.tweets import get_tweet
from x_cli.tweets import get_tweets
from x_cli.tweets import tweet_replies
from x_cli.tweets import tweet_retweeters
from x_cli.users import Relation
from x_cli.users import Tab
from x_cli.users import followers
from x_cli.users import following
from x_cli.users import get_about
from x_cli.users import get_user
from x_cli.users import get_users
from x_cli.users import resolve_user
from x_cli.users import user_id_of
from x_cli.users import user_media
from x_cli.users import user_relations
from x_cli.users import user_tweets

__version__ = version("x-cli")

# A library stays silent unless the application configures logging.
logging.getLogger(__name__).addHandler(logging.NullHandler())

__all__ = [
    "AccountAbout",
    "AuthError",
    "Cache",
    "ConfigError",
    "DownloadJob",
    "DownloadStats",
    "Downloader",
    "Media",
    "NotFoundError",
    "OndemandCache",
    "Operation",
    "Page",
    "Product",
    "ProxyPool",
    "RateLimitError",
    "Relation",
    "ReplySort",
    "Rotation",
    "Settings",
    "Tab",
    "Tweet",
    "TwitterList",
    "User",
    "XClient",
    "XError",
    "__version__",
    "folder_name",
    "followers",
    "following",
    "get_about",
    "get_tweet",
    "get_tweets",
    "get_user",
    "get_users",
    "jobs_for",
    "jobs_from",
    "list_tweets",
    "parse_about",
    "parse_list",
    "parse_timeline",
    "parse_tweet",
    "parse_user",
    "resolve_user",
    "search",
    "search_lists",
    "search_users",
    "tweet_replies",
    "tweet_retweeters",
    "user_id_of",
    "user_media",
    "user_relations",
    "user_tweets",
    "with_media",
]
