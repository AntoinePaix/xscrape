"""Errors shown to the user without a traceback."""


class XError(Exception):
    """Base class: x.com refused a request, or answered something unusable."""


class ConfigError(XError):
    """Missing or invalid credentials or settings."""


class AuthError(XError):
    """The session is not accepted (HTTP 401/403): the cookies have expired or were logged out."""


class NotFoundError(XError):
    """The requested tweet or user does not exist (or is not visible to this session)."""


class RateLimitError(XError):
    """The rate limit of an endpoint is used up and waiting was not allowed."""


class WebAppError(XError):
    """A page or a script of x.com's web app does not have the expected content: x.com changed it."""
