"""Scrape tweets and profiles from the x.com (Twitter) web app with your browser session."""

import logging
from importlib.metadata import version

from xscrape.cache import Cache
from xscrape.client import XClient
from xscrape.communities import community_members
from xscrape.communities import community_tweets
from xscrape.communities import get_community
from xscrape.config import Settings
from xscrape.downloader import Downloader
from xscrape.downloader import DownloadJob
from xscrape.downloader import DownloadStats
from xscrape.downloader import folder_name
from xscrape.downloader import jobs_for
from xscrape.downloader import jobs_from
from xscrape.downloader import with_media
from xscrape.errors import AuthError
from xscrape.errors import ConfigError
from xscrape.errors import NotFoundError
from xscrape.errors import RateLimitError
from xscrape.errors import XError
from xscrape.lists import list_members
from xscrape.lists import list_subscribers
from xscrape.lists import list_tweets
from xscrape.models import AccountAbout
from xscrape.models import Community
from xscrape.models import CommunityNote
from xscrape.models import Media
from xscrape.models import Tweet
from xscrape.models import TwitterList
from xscrape.models import User
from xscrape.operations import Operation
from xscrape.parser import Page
from xscrape.parser import parse_about
from xscrape.parser import parse_list
from xscrape.parser import parse_timeline
from xscrape.parser import parse_tweet
from xscrape.parser import parse_user
from xscrape.proxies import ProxyPool
from xscrape.proxies import Rotation
from xscrape.search import Product
from xscrape.search import search
from xscrape.search import search_lists
from xscrape.search import search_users
from xscrape.transaction import OndemandCache
from xscrape.tweets import ReplySort
from xscrape.tweets import get_tweet
from xscrape.tweets import get_tweets
from xscrape.tweets import tweet_edits
from xscrape.tweets import tweet_notes
from xscrape.tweets import tweet_replies
from xscrape.tweets import tweet_retweeters
from xscrape.users import Relation
from xscrape.users import Tab
from xscrape.users import affiliates
from xscrape.users import followers
from xscrape.users import following
from xscrape.users import get_about
from xscrape.users import get_user
from xscrape.users import get_users
from xscrape.users import resolve_user
from xscrape.users import user_id_of
from xscrape.users import user_media
from xscrape.users import user_relations
from xscrape.users import user_tweets

__version__ = version("xscrape")

# A library stays silent unless the application configures logging.
logging.getLogger(__name__).addHandler(logging.NullHandler())

__all__ = [
    "AccountAbout",
    "AuthError",
    "Cache",
    "Community",
    "CommunityNote",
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
    "affiliates",
    "community_members",
    "community_tweets",
    "folder_name",
    "followers",
    "following",
    "get_about",
    "get_community",
    "get_tweet",
    "get_tweets",
    "get_user",
    "get_users",
    "jobs_for",
    "jobs_from",
    "list_members",
    "list_subscribers",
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
    "tweet_edits",
    "tweet_notes",
    "tweet_replies",
    "tweet_retweeters",
    "user_id_of",
    "user_media",
    "user_relations",
    "user_tweets",
    "with_media",
]
