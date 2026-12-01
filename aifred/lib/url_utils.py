"""The identity of a web address: one spelling for the same page (``normalize_url``), for the sources of a turn and
the pages a tool reports as read."""

import re
from urllib.parse import urlparse

from .config import READER_PROXY_HOST

# Reading proxy whose prefix is no part of the page's identity.
_READER_PROXY_PREFIX = re.compile(rf"^https?://{re.escape(READER_PROXY_HOST)}/", re.IGNORECASE)


def strip_reader_proxy(url: str) -> str:
    """The address a reader-proxy URL (https://r.jina.ai/<address>) stands for; any other URL unchanged."""
    return _READER_PROXY_PREFIX.sub("", url.strip())


def normalize_url(url: str) -> str:
    """
    Normalize URL for deduplication and for comparing read addresses

    Handles:
    - reader proxy prefix (https://r.jina.ai/<address>): the embedded address counts
    - http vs https
    - host case and a leading www.
    - Trailing slashes
    - URL fragments (#)
    - Query parameters stay (can be important, e.g., ?id=123)

    Args:
        url: URL to normalize

    Returns:
        Normalized URL (without scheme)

    Raises:
        ValueError: the address cannot be split (e.g. an unclosed IPv6 bracket)
    """
    address = strip_reader_proxy(url)
    if "://" not in address:
        address = f"https://{address}"
    parsed = urlparse(address)
    host = parsed.netloc.lower().removeprefix("www.")
    normalized = f"{host}{parsed.path.rstrip('/')}"
    if parsed.query:
        normalized += f"?{parsed.query}"
    return normalized
