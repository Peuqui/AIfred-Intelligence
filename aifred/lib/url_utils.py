"""The identity of a web address: one spelling for the same page (``normalize_url``), for the sources of a turn and
the pages a tool reports as read."""

import functools
import re
from urllib.parse import urlparse


@functools.cache
def _proxy_prefix(hosts: tuple[str, ...]) -> re.Pattern[str] | None:
    if not hosts:
        return None
    return re.compile(rf"^https?://(?:{'|'.join(map(re.escape, hosts))})/", re.IGNORECASE)


def strip_reader_proxy(url: str) -> str:
    """The address a reading-proxy URL (``https://<proxy host>/<address>``) stands for; any other URL unchanged. The
    proxies are the tool plugins' to name (``reading_proxy_hosts``, on or off: an address read through one stays the
    page it stands for); the core knows none."""
    from .plugin_registry import tool_plugins_on_or_off

    hosts = tuple(sorted({host for plugin in tool_plugins_on_or_off()
                          for host in getattr(plugin, "reading_proxy_hosts", ())}))
    prefix = _proxy_prefix(hosts)
    return url.strip() if prefix is None else prefix.sub("", url.strip())


def normalize_url(url: str) -> str:
    """
    Normalize URL for deduplication and for comparing read addresses

    Handles:
    - a reading proxy's prefix (``strip_reader_proxy``): the embedded address counts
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
