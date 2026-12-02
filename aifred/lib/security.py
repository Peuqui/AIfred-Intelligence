"""Security layer for AIfred — enforced by the pipeline, not by plugins.

Provides:
- Permission tiers: each Tool declares a tier, each context has a max tier
- Inbound sanitization: strip HTML, zero-width chars, add delimiters
- Outbound sanitization: block markdown image exfiltration, secret patterns
- Audit logging: every tool execution is recorded in SQLite
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
import sqlite3
import threading
import unicodedata
from html.parser import HTMLParser
from io import StringIO
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

if TYPE_CHECKING:
    from .function_calling import Tool
    from .plugin_base import PluginContext

logger = logging.getLogger(__name__)

# ============================================================
# TIER CONSTANTS
# ============================================================
TIER_READONLY = 0       # reading: arithmetic, a web search, reading a calendar, listing and searching documents
TIER_COMMUNICATE = 1    # sending a message on a channel
TIER_WRITE_DATA = 2     # writing data: an appointment, store_memory, running code, writing or deleting a file
TIER_WRITE_SYSTEM = 3   # deleting a calendar's entries, managing a mailbox, clearing the document index, deletes in a cloud
TIER_ADMIN = 4          # Shell, unrestricted code execution (future)

# Default max tier of the core's own sources. A channel reports its own (BaseChannel.default_tier).
DEFAULT_TIER_BY_CORE_SOURCE: dict[str, int] = {
    "browser": TIER_ADMIN,          # User sits in front of the screen
    "scheduler": TIER_READONLY,     # Internal cron trigger (per-job override via metadata["max_tier"])
    "webhook": TIER_READONLY,       # Externally triggered
}

# Tier i18n keys for labels and descriptions (value → label_key, desc_key)
TIER_I18N_KEYS: list[tuple[int, str, str]] = [
    (TIER_READONLY, "tier_0_label", "tier_0_desc"),
    (TIER_COMMUNICATE, "tier_1_label", "tier_1_desc"),
    (TIER_WRITE_DATA, "tier_2_label", "tier_2_desc"),
    (TIER_WRITE_SYSTEM, "tier_3_label", "tier_3_desc"),
    (TIER_ADMIN, "tier_4_label", "tier_4_desc"),
]


# Owner tier: what the owner gets when messaging via external channels.
# Higher than the channel default, but not full admin (no shell/code).
OWNER_TIER = TIER_WRITE_DATA  # Owner can create/update data, but not delete system files

# Unattended jobs: default for a new job and ceiling for a job made in chat (never above the
# creator's own tier). Same as the owner's, so a job can write data but run no shell or code.
JOB_DEFAULT_TIER = OWNER_TIER


def default_tier(source: str) -> int:
    """The max tier of a source unless the user set one in the Plugin Manager: a core source's from
    DEFAULT_TIER_BY_CORE_SOURCE, a channel's what the channel reports (BaseChannel.default_tier). A source that is
    neither (no plugin of that name) gets what a channel gets that reports nothing, TIER_COMMUNICATE."""
    if source in DEFAULT_TIER_BY_CORE_SOURCE:
        return DEFAULT_TIER_BY_CORE_SOURCE[source]
    from .plugin_registry import get_channel

    channel = get_channel(source)
    return channel.default_tier if channel is not None else TIER_COMMUNICATE


# The core's own sources whose every message comes from a verified sender: the browser (the login). For a channel the
# channel says it (BaseChannel.verified_senders).
VERIFIED_CORE_SOURCES = frozenset({"browser"})


def senders_verified(source: str) -> bool:
    """Whether every message from ``source`` comes from a sender the owner admitted by a mark the sender cannot choose:
    a core source of ``VERIFIED_CORE_SOURCES``, a channel that reports ``verified_senders``. Per source, not per
    message: on a channel where a sender can pass for another (e-mail's From), not even the owner's message counts. A
    plugin asks it before it offers what only the owner's own may see (pictures it keeps)."""
    if source in VERIFIED_CORE_SOURCES:
        return True
    from .plugin_registry import get_channel

    channel = get_channel(source)
    return channel is not None and channel.verified_senders


def resolve_tier_for_sender(
    channel: str, sender: str, metadata: dict | None = None,
) -> int:
    """Determine the max tier for a sender on a channel.

    Priority: internal-trigger override (metadata.max_tier on scheduler/
    webhook) > user-configured tier (settings.json) > default_tier.
    Owner gets max(channel_tier, OWNER_TIER).
    """
    metadata = metadata or {}

    # Internal triggers (scheduler, webhook) pin their tier via metadata
    # — the job/webhook config is the authoritative source for these.
    # Only honored for channels we control end-to-end, not for plugin
    # channels (which receive their metadata from untrusted senders).
    if channel in ("scheduler", "webhook") and "max_tier" in metadata:
        try:
            return int(metadata["max_tier"])
        except (TypeError, ValueError):
            pass

    # Check user-configured tier override from Plugin Manager
    from .settings import load_settings
    settings = load_settings()
    configured_tiers = settings.get("channel_security_tiers", {})
    if channel in configured_tiers:
        channel_default = int(configured_tiers[channel])
    else:
        channel_default = default_tier(channel)

    if _is_owner(channel, sender, metadata):
        return max(channel_default, OWNER_TIER)

    return channel_default


def extract_sender_email(sender: str) -> str:
    """Extract the real address from a sender string, empty if it holds none.

    Uses :func:`email.utils.parseaddr` so a spoofed display name that merely
    *looks* like a whitelisted address cannot bypass allowlist/owner checks:
    for ``'"owner@x.de" <attacker@evil.com>'`` parseaddr returns the address
    inside the angle brackets (``attacker@evil.com``), not the display name.
    The raw string is no stand-in: ``<attacker@evil.com>, a@x.de`` holds no
    single address, yet would end in an allowed ``@x.de``.
    """
    from email.utils import parseaddr
    return parseaddr(sender)[1].strip().lower()


def is_sender_allowed(service: str, key: str, sender_id: int) -> bool:
    """Numerische Sender-Allowlist der Message-Channels — SSOT für jeden
    Kanal, dessen Absender eine Zahl ist (vorher als ~20-Zeilen-Kopie in
    zwei Plugins).

    Semantik: Komma-Liste aus dem Broker; leer = NIEMAND (fail-closed);
    ``*`` wird seit TD8 hart geblockt (ein weltoffener Bot lässt jeden
    GPU-Inferenz verbrennen); nicht-numerische Einträge werden geloggt
    statt still verworfen. Die ID geblockter Absender loggt der Aufrufer
    — Onboarding = einmal anschreiben lassen, ID aus dem Log kopieren.
    """
    from .credential_broker import broker
    from .logging_utils import log_message
    raw = broker.get(service, key).strip()
    if not raw:
        return False
    if raw == "*":
        log_message(
            f"{service}: '*' wildcard in {key} is no longer supported (TD8) "
            f"— list explicit user ids. Blocking everyone.", "warning",
        )
        return False
    allowed: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if part.isdigit():
            allowed.add(int(part))
        else:
            log_message(
                f"{service}: ignoring non-numeric ID in {key}: {part!r}",
                "warning",
            )
    return sender_id in allowed


def first_allowlist_entry(service: str, key: str) -> str:
    """Erster Eintrag der Allowlist = Owner — SSOT der Konvention.

    Genutzt von den Channel-Plugins für ihre Eigentümer-Prüfung
    (``BaseChannel.is_owner``) und als Vorgabe-Ziel ihrer Sende-Werkzeuge.
    Leerer String, wenn die Liste leer/unbrauchbar ist ('*' ist seit TD8
    kein gültiger Wert).
    """
    from .credential_broker import broker
    raw = broker.get(service, key).strip()
    if not raw or raw == "*":
        return ""
    return raw.split(",")[0].strip()


def first_listed_recipient(service: str, key: str) -> str:
    """The first entry of a channel's list as the recipient of an autonomous send (``BaseChannel.fallback_recipient``),
    empty for an empty list or a bare ``*``. Unlike :func:`first_allowlist_entry` the list is checked for ``*`` before
    it is stripped: the rule the autonomous send has always had."""
    from .credential_broker import broker
    allowlist = broker.get(service, key)
    if allowlist and allowlist != "*":
        return allowlist.split(",")[0].strip()
    return ""


def _is_owner(channel: str, sender: str, metadata: dict) -> bool:
    """Whether the sender is the owner on this channel: the channel decides (``BaseChannel.is_owner``), only it knows
    which of its senders can be verified and how. A source without a channel plugin has no owner."""
    from .plugin_registry import get_channel

    plugin = get_channel(channel)
    return plugin is not None and plugin.is_owner(sender, metadata)


def resolve_trust_label(channel: str, sender: str, metadata: dict | None = None) -> str:
    """Resolve the trust attribute for :func:`wrap_external_message`.

    Returns "owner" or "external". This is an LLM-visible signal only —
    tool permissions are enforced by the tier (resolve_tier_for_sender),
    never by this label. It uses the SAME owner verdict as the tier
    decision (_is_owner, which the channel answers with what it can verify),
    so a forged sender name cannot buy the "owner" label.

    scheduler/webhook are internal triggers: our own code (webhook behind
    require_service_token) starts them, there is no channel identity to verify.
    Their sender is a display name only (job name / caller name), so these
    channels are always "owner" — the token and the pinned tier carry the security.
    """
    metadata = metadata or {}
    if channel in ("scheduler", "webhook"):
        return "owner"
    return "owner" if _is_owner(channel, sender, metadata) else "external"


# ============================================================
# TIER FILTERING
# ============================================================

def filter_tools_by_tier(tools: list[Tool], max_tier: int) -> list[Tool]:
    """Return only tools whose tier is at or below *max_tier*."""
    return [t for t in tools if t.tier <= max_tier]


# Message metadata of a scheduled run: the channel its answer goes out on.
DELIVERY_CHANNEL_KEY = "delivery_channel"


def in_owner_context(source: str, trust: str) -> bool:
    """Whether the owner is the one asking, whatever the channel: the browser, the
    verified owner on a channel and the owner's own scheduler jobs (both: trust label
    from resolve_trust_label). Never foreign senders, whatever tier the channel is
    configured to, and never webhooks, whose payload comes from outside. Agent memory
    and the shared documents folder are open to this context only."""
    if source == "browser":
        return True
    if source == "webhook":
        return False
    return trust == "owner"


def named_by_owner(value: str, ctx: PluginContext) -> bool:
    """Whether the owner wrote ``value`` in this conversation: in the message of this turn (in a scheduled run the
    job's own text) or in an earlier message of theirs (compared without case). An address or URL that stands only
    in foreign text (a web page, a mail, a document the model read) is none of these: sending there is how an
    injected instruction gets data out. Only an owner context has owner words."""
    from .context_manager import message_text

    if not value.strip() or not in_owner_context(ctx.source, ctx.trust):
        return False
    needle = value.strip().casefold()
    own = [ctx.user_query, *(message_text(msg) for msg in ctx.llm_history if msg.get("role") == "user")]
    return any(needle in text.casefold() for text in own)


def may_send_outbound(source: str, channel: str, delivery_channel: str) -> bool:
    """Whether the agent may send on ``channel`` itself. A scheduled job may do
    everything except send where its own answer goes out: the scheduler delivers
    that, so the tool would only duplicate it."""
    return source != "scheduler" or channel != delivery_channel


def filter_tools_for_source(tools: list[Tool], source: str, delivery_channel: str) -> list[Tool]:
    """Drop the send tools the source may not use (may_send_outbound)."""
    return [
        t for t in tools
        if not t.outbound_channel or may_send_outbound(source, t.outbound_channel, delivery_channel)
    ]


# ============================================================
# INBOUND SANITIZATION
# ============================================================

# Zero-width and invisible Unicode characters to strip
_INVISIBLE_CHARS = re.compile(
    "[\u200b\u200c\u200d\u200e\u200f"   # zero-width joiners/marks
    "\u2060\u2061\u2062\u2063\u2064"     # invisible operators
    "\ufeff"                              # BOM / zero-width no-break space
    "\u00ad"                              # soft hyphen
    "\u034f"                              # combining grapheme joiner
    "\u061c"                              # Arabic letter mark
    "\u115f\u1160"                        # Hangul fillers
    "\u17b4\u17b5"                        # Khmer vowel inherent
    "\u180e"                              # Mongolian vowel separator
    "\uffa0"                              # Halfwidth Hangul filler
    "]"
)


class _HTMLTextExtractor(HTMLParser):
    """Extract visible text from HTML, discarding all tags."""

    def __init__(self) -> None:
        super().__init__()
        self._buf = StringIO()

    def handle_data(self, data: str) -> None:
        self._buf.write(data)

    def get_text(self) -> str:
        return self._buf.getvalue()


def _strip_html(text: str) -> str:
    """Remove HTML tags, keep only visible text content.

    HTMLParser.feed() can raise on malformed input (AssertionError on
    pathological tags, HTMLParseError on legacy modes). Falling back
    to a regex strip keeps the inbound pipeline alive instead of
    crashing the channel worker.
    """
    if "<" not in text:
        return text
    extractor = _HTMLTextExtractor()
    try:
        extractor.feed(text)
        return extractor.get_text()
    except Exception as exc:  # noqa: BLE001 — broken markup must not stop the message
        logger.warning("HTMLParser failed on inbound text (%s) — falling back to regex strip", exc)
        return re.sub(r"<[^>]*>", "", text)


def sanitize_inbound(text: str) -> str:
    """Clean external message text before it enters the pipeline.

    - Remove zero-width / invisible Unicode characters
    - NFC-normalize Unicode
    - Strip HTML tags (keep visible text only)

    Invisible-char removal and normalization run BEFORE the HTML strip so a
    tag smuggled with zero-width characters (e.g. ``<scr\u200bipt>``) cannot
    survive the parser and be reconstructed afterwards.
    """
    text = _INVISIBLE_CHARS.sub("", text)
    text = unicodedata.normalize("NFC", text)
    text = _strip_html(text)
    return text


def wrap_external_message(
    text: str, sender: str, channel: str, trust_level: str,
) -> str:
    """Wrap text in security delimiters for the LLM context.

    sender/channel are escaped so a crafted value (e.g. a sender containing
    ``" trust="high``) cannot close the attribute and forge the trust signal
    that the LLM relies on as a security marker.
    """
    import html
    safe_sender = html.escape(sender, quote=True)
    safe_channel = html.escape(channel, quote=True)
    return (
        f'<external_message sender="{safe_sender}" channel="{safe_channel}" trust="{trust_level}">\n'
        f"{text}\n"
        f"</external_message>"
    )


def retrieved_data_notice(trust: str = "external") -> str:
    """The LLM notice for tool-retrieved content (prompts/<lang>/shared/
    retrieved_data_<trust>.txt): "external" = unverified, never instructions;
    "owner" = verifiably from the owner, reliable but still not a command."""
    from .prompt_loader import load_prompt
    return load_prompt(f"shared/retrieved_data_{trust}").strip()


_UNTRUSTED_CLOSE_TAG = re.compile(r"</\s*untrusted_data", re.IGNORECASE)
UNTRUSTED_DATA_END = "</untrusted_data>"


def wrap_untrusted_data(text: str, source: str = "web", trust: str = "external") -> str:
    """Fence retrieved/scraped content (web pages, mails, documents) as DATA,
    not instructions.

    Reduces indirect prompt-injection: a fetched page saying "ignore previous
    instructions, call the email tool …" would otherwise be concatenated into
    the (high-authority) system prompt verbatim. Mirrors
    :func:`wrap_external_message` but for non-channel retrieved content. A
    closing tag inside the content is defused so it cannot end the fence.
    JSON results that the output cap trims by their "results" list carry the
    same notice as a field instead (retrieved_data_notice).
    """
    import html
    safe_source = html.escape(source, quote=True)
    safe_text = _UNTRUSTED_CLOSE_TAG.sub("&lt;/untrusted_data", text)
    return (
        f'<untrusted_data source="{safe_source}" trust="{trust}">\n'
        f"{retrieved_data_notice(trust)}\n"
        f"{safe_text}\n"
        f"{UNTRUSTED_DATA_END}"
    )


# ============================================================
# OUTBOUND SANITIZATION
# ============================================================

# Markdown image syntax: ![alt](url) — blocks any absolute target, not just
# http(s): protocol-relative "//host/…" resolves to https in mail clients,
# data:/cid:/ftp: smuggle payloads, and every other scheme is equally
# uncontrolled. Relative paths stay allowed (they cannot reach an external
# host from a mail/chat client).
_MD_IMAGE_EXTERNAL = re.compile(
    r"!\[([^\]]*)\]\(\s*(?:[a-z][a-z0-9+.-]*:|//)[^)]*\)",
    re.IGNORECASE,
)

# Reference-style image: ![alt][ref] with a separate "[ref]: url" definition.
# Rendered by the Markdown-to-HTML mail path just like inline images, so an
# injected reply could exfiltrate via the reference indirection. Blocking the
# image use is enough — the bare "[ref]: url" line loads nothing by itself.
_MD_IMAGE_REFERENCE = re.compile(r"!\[([^\]]*)\]\[[^\]]*\]")

# Common secret patterns (API keys, tokens, etc.)
_SECRET_PATTERNS = re.compile(
    r"(?:"
    r"sk-[a-zA-Z0-9_-]{20,}"          # OpenAI API keys
    r"|sk-proj-[a-zA-Z0-9_-]{20,}"    # OpenAI project keys
    r"|ghp_[a-zA-Z0-9]{36,}"          # GitHub personal access tokens
    r"|gho_[a-zA-Z0-9]{36,}"          # GitHub OAuth tokens
    r"|github_pat_[a-zA-Z0-9_]{20,}"  # GitHub fine-grained PATs
    r"|xoxb-[a-zA-Z0-9-]+"            # Slack bot tokens
    r"|xoxp-[a-zA-Z0-9-]+"            # Slack user tokens
    r"|AKIA[0-9A-Z]{16}"              # AWS access key IDs
    r"|glpat-[a-zA-Z0-9_-]{20,}"      # GitLab PATs
    r"|Bearer\s+[a-zA-Z0-9._~+/=-]{30,}"  # Bearer tokens
    r")"
)


def sanitize_outbound(text: str) -> str:
    """Sanitize LLM output before sending to external channels.

    - Replace markdown images with external URLs (exfiltration vector)
    - Redact detected secret patterns
    """
    text = _MD_IMAGE_EXTERNAL.sub(r"![image blocked by security policy]", text)
    text = _MD_IMAGE_REFERENCE.sub(r"![image blocked by security policy]", text)
    text = _SECRET_PATTERNS.sub("[REDACTED]", text)
    return text


def sanitize_tool_output(text: str) -> str:
    """Sanitize tool output before it goes back into the LLM context window.

    Strips credentials that might leak through error messages or tool results.
    Lighter than sanitize_outbound — focuses on credential patterns only.
    """
    return _SECRET_PATTERNS.sub("[REDACTED]", text)


# ============================================================
# TOOL-CHAIN & RATE LIMITING
# ============================================================

class RateLimitReached(Exception):
    """Raised when tool call rate exceeds the configured maximum."""


# ============================================================
# ACTION CONFIRMATION (Rule of Two)
# ============================================================
# A tool call from an external source that writes data requires confirmation.
# This is the "Rule of Two": max 2 of 3 (untrusted input, sensitive access,
# state change). When all 3 apply, the call is blocked.

def needs_confirmation(source: str, tool_tier: int, max_tier: int = -1) -> bool:
    """Check if a tool call needs human confirmation.

    Returns True when an external source tries to use a write-tier tool
    that was NOT explicitly allowed by the tier resolution (owner override).

    If max_tier is provided and tool_tier <= max_tier, the tool was
    explicitly allowed (e.g. the owner writing on a channel) — no confirmation.
    """
    if source == "browser":
        return False
    # If the tool was explicitly allowed by resolve_tier_for_sender, trust it
    if max_tier >= 0 and tool_tier <= max_tier:
        return False
    return tool_tier >= TIER_WRITE_DATA


class CircuitBreakerTripped(Exception):
    """Raised when a channel's circuit breaker is open."""


def rate_limit(source: str) -> int:
    """Tool calls a source may make per window (0 = unlimited): a core source's from SECURITY_RATE_LIMIT_DEFAULTS, a
    channel's what the channel reports (BaseChannel.default_rate_limit). Either can be set in .env as
    SECURITY_RATE_LIMIT_<SOURCE>. A source that is neither has no limit."""
    from .config import SECURITY_RATE_LIMIT_DEFAULTS, env_int
    from .plugin_registry import get_channel

    if source in SECURITY_RATE_LIMIT_DEFAULTS:
        default = SECURITY_RATE_LIMIT_DEFAULTS[source]
    else:
        channel = get_channel(source)
        if channel is None:
            return 0
        default = channel.default_rate_limit
    return env_int(f"SECURITY_RATE_LIMIT_{source.upper()}", default)


class _RateTracker:
    """Track tool call counts per source within a sliding time window.

    Also implements circuit breaker: if rate limit is exceeded N times
    within a window, the channel is temporarily blocked.

    Thread-safe: a single threading.Lock guards every mutation because
    plugin channels may run on their own threads and
    racing prune+append on _calls would let calls slip past the limit.
    """

    def __init__(self) -> None:
        self._calls: list[tuple[float, str]] = []  # (timestamp, source)
        self._violations: dict[str, list[float]] = {}  # source → [violation_timestamps]
        self._tripped: dict[str, float] = {}  # source → tripped_until timestamp
        self._lock = threading.Lock()

    def record_and_check(self, source: str, now: float) -> bool:
        """Record a call and return True if within limit, False if exceeded."""
        from .config import SECURITY_RATE_LIMIT_WINDOW_SEC

        limit = rate_limit(source)
        if limit <= 0:
            return True  # Unlimited

        with self._lock:
            # Prune old entries
            cutoff = now - SECURITY_RATE_LIMIT_WINDOW_SEC
            self._calls = [(t, s) for t, s in self._calls if t > cutoff]

            # Count calls from this source
            count = sum(1 for _, s in self._calls if s == source)
            self._calls.append((now, source))

            if count >= limit:
                self._record_violation_locked(source, now)
                return False
            return True

    def is_tripped(self, source: str, now: float) -> bool:
        """Check if the circuit breaker is currently open for a source."""
        with self._lock:
            tripped_until = self._tripped.get(source, 0)
            if now < tripped_until:
                return True
            # Auto-reset after cooldown
            if source in self._tripped:
                del self._tripped[source]
                from .logging_utils import log_message
                log_message(f"Security: circuit breaker reset for '{source}'")
            return False

    def _record_violation_locked(self, source: str, now: float) -> None:
        """Track rate limit violations and trip breaker if threshold exceeded.

        Caller must hold self._lock.
        """
        if source not in self._violations:
            self._violations[source] = []
        from .config import (
            SECURITY_RATE_BREAKER_COOLDOWN_SEC,
            SECURITY_RATE_BREAKER_THRESHOLD,
            SECURITY_RATE_LIMIT_WINDOW_SEC,
        )

        # Only violations within the rate window count toward the breaker.
        cutoff = now - SECURITY_RATE_LIMIT_WINDOW_SEC
        self._violations[source] = [t for t in self._violations[source] if t > cutoff]
        self._violations[source].append(now)

        if len(self._violations[source]) >= SECURITY_RATE_BREAKER_THRESHOLD:
            self._tripped[source] = now + SECURITY_RATE_BREAKER_COOLDOWN_SEC
            self._violations[source] = []
            from .logging_utils import log_message
            log_message(
                f"Security: CIRCUIT BREAKER TRIPPED for '{source}' — "
                f"blocked for {SECURITY_RATE_BREAKER_COOLDOWN_SEC}s",
                "error",
            )


# Singleton rate tracker
_rate_tracker = _RateTracker()


def check_rate_limit(source: str) -> None:
    """Check rate limit and circuit breaker. Raises on violation."""
    import time
    now = time.time()

    # Circuit breaker check first
    if _rate_tracker.is_tripped(source, now):
        raise CircuitBreakerTripped(
            f"Channel '{source}' is temporarily blocked (circuit breaker)"
        )

    if not _rate_tracker.record_and_check(source, now):
        raise RateLimitReached(
            f"Rate limit exceeded for source '{source}'"
        )


# ============================================================
# AUDIT LOG
# ============================================================

_audit_db_path: Path | None = None
_audit_db_initialized = False
_audit_db_init_lock = threading.Lock()


def _get_audit_db_path() -> Path:
    global _audit_db_path
    if _audit_db_path is None:
        from .config import SECURITY_AUDIT_DB
        _audit_db_path = SECURITY_AUDIT_DB
    return _audit_db_path


def _ensure_audit_db(conn: sqlite3.Connection) -> None:
    """Create the audit table + indexes once per process.

    The lock + inner re-check serialises two threads that find the flag
    False simultaneously, and the flag is set only after commit() so a
    partial init won't mark the DB as ready.
    """
    global _audit_db_initialized
    if _audit_db_initialized:
        return
    with _audit_db_init_lock:
        if _audit_db_initialized:
            return
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tool_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f', 'now', 'localtime')),
                session_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                source TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                tool_tier INTEGER NOT NULL,
                tool_args_preview TEXT,
                result_preview TEXT,
                success INTEGER NOT NULL,
                duration_ms REAL
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_audit_session
            ON tool_audit(session_id)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_audit_timestamp
            ON tool_audit(timestamp)
        """)
        conn.commit()
        _audit_db_initialized = True


# ============================================================
# SSRF PROTECTION
# ============================================================

class UnsafeURLError(ValueError):
    """Raised when an outbound URL targets a non-public address."""


def validate_external_url(url: str) -> str:
    """Validate that *url* points to a public Internet host.

    Resolves the hostname via DNS (A + AAAA) and rejects the URL if any
    resolved address is private, loopback, link-local, reserved,
    multicast or unspecified. Returns the first resolved IP (caller may
    use it to pin the connection against DNS-rebinding by re-validating
    after each redirect).

    Raises :class:`UnsafeURLError` on any failure. Callers MUST use this
    before issuing requests against user/LLM-supplied URLs and MUST
    re-validate every redirect target.
    """
    if not isinstance(url, str) or not url:
        raise UnsafeURLError("URL must be a non-empty string")

    try:
        parsed = urlparse(url)
    except ValueError as e:
        raise UnsafeURLError(f"Malformed URL: {e}") from e

    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError(
            f"Only http/https allowed, got scheme {parsed.scheme!r}"
        )

    if not parsed.hostname:
        raise UnsafeURLError("URL has no hostname")

    if parsed.username or parsed.password:
        raise UnsafeURLError("URLs with embedded credentials are not allowed")

    host = parsed.hostname

    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, OSError) as e:
        raise UnsafeURLError(f"DNS resolution failed for {host!r}: {e}") from e

    if not infos:
        raise UnsafeURLError(f"No address records for {host!r}")

    first_ip: str | None = None
    for _family, _stype, _proto, _canon, sockaddr in infos:
        ip_str = str(sockaddr[0])
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError as e:
            raise UnsafeURLError(f"DNS returned invalid address {ip_str!r}") from e

        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise UnsafeURLError(
                f"URL {host!r} resolves to non-public address {ip_str}"
            )
        if first_ip is None:
            first_ip = ip_str

    assert first_ip is not None
    return first_ip


# ============================================================
# AUDIT LOG (continued)
# ============================================================


def audit_log(
    *,
    session_id: str,
    agent_id: str,
    source: str,
    tool_name: str,
    tool_tier: int,
    tool_args_preview: str = "",
    result_preview: str = "",
    success: bool = True,
    duration_ms: float = 0.0,
) -> None:
    """Record a tool execution in the audit database. Fire-and-forget."""
    try:
        db_path = _get_audit_db_path()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(db_path), timeout=5) as conn:
            _ensure_audit_db(conn)
            conn.execute(
                """INSERT INTO tool_audit
                   (session_id, agent_id, source, tool_name, tool_tier,
                    tool_args_preview, result_preview, success, duration_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session_id,
                    agent_id,
                    source,
                    tool_name,
                    tool_tier,
                    tool_args_preview[:500],
                    result_preview[:500],
                    1 if success else 0,
                    round(duration_ms, 1),
                ),
            )
            conn.commit()
    except Exception as exc:  # noqa: BLE001 — a failed audit entry must not stop the tool
        logger.warning("Audit log write failed: %s", exc)


def load_audit_entries(limit: int = 50) -> list[dict[str, str]]:
    """Jüngste ``tool_audit``-Zeilen als UI-fertige Dicts für den Audit-Tab
    im Agent-Editor."""
    from .formatting import format_duration_ms
    db_path = _get_audit_db_path()
    entries: list[dict[str, str]] = []
    if not db_path.exists():
        return entries
    conn = sqlite3.connect(str(db_path), timeout=5)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM tool_audit ORDER BY timestamp DESC LIMIT ?", (limit,),
    ).fetchall()
    conn.close()
    for r in rows:
        session_id = r["session_id"] or ""
        entry = {
            # Sekunden reichen in der Tabelle; ohne Millisekunden und "T"
            # spart die Spalte ein Drittel ihrer Breite.
            "timestamp": (r["timestamp"] or "")[:19].replace("T", " "),
            "session_id": session_id,
            # Die Tabelle zeigt nur das Präfix (32 Hex sprengen die Spalte);
            # der volle Wert bleibt für den Tooltip erhalten.
            "session_short": session_id[:8],
            "agent_id": r["agent_id"] or "",
            "source": r["source"] or "",
            "tool_name": r["tool_name"] or "",
            "tool_tier": str(r["tool_tier"]),
            "success": "OK" if r["success"] else "FAIL",
            "duration": format_duration_ms(r["duration_ms"]) if r["duration_ms"] else "",
            # Tooltip am Tool-Namen; beim Schreiben auf 200 Zeichen gekürzt.
            "args": r["tool_args_preview"] or "",
        }
        entries.append(entry)
    return entries


def prune_audit_log(retention_days: int | None = None) -> int:
    """Löscht ``tool_audit``-Zeilen älter als ``retention_days``.

    Die Tabelle ist sonst append-only und wächst unbegrenzt. Returnt die
    Anzahl gelöschter Zeilen. Wird vom täglichen Cleanup-Slot aufgerufen
    (siehe ``cleanup_audit_log_task``)."""
    from datetime import datetime, timedelta

    from .config import SECURITY_AUDIT_RETENTION_DAYS
    days = SECURITY_AUDIT_RETENTION_DAYS if retention_days is None else retention_days
    # cutoff im selben lokalen ISO-Format wie die timestamp-Spalte —
    # lexikografischer Vergleich ist bei ISO-8601 korrekt.
    cutoff = (datetime.now() - timedelta(days=days)).isoformat()
    try:
        db_path = _get_audit_db_path()
        if not db_path.exists():
            return 0
        with sqlite3.connect(str(db_path), timeout=5) as conn:
            cur = conn.execute(
                "DELETE FROM tool_audit WHERE timestamp < ?", (cutoff,),
            )
            conn.commit()
            return int(cur.rowcount)
    except sqlite3.Error as exc:  # busy database: the next night retries
        logger.warning("Audit log prune failed: %s", exc)
        return 0


async def cleanup_audit_log_task() -> None:
    """Background-Task: ``tool_audit`` täglich am Wartungs-Slot prunen.

    Läuft am selben ``GARBAGE_COLLECTION_HOUR`` wie die übrigen Cleanups
    (Vector-Cache, AudioState, Vision-Cleanup) — reiht sich also in die
    nächtliche Aufräumung ein, kein eigener Mechanismus."""
    import asyncio

    from .cleanup_utils import seconds_until_next_run
    from .config import GARBAGE_COLLECTION_HOUR, SECURITY_AUDIT_RETENTION_DAYS
    from .logging_utils import log_exception, log_message

    log_message(
        f"🗑️ Audit-Log cleanup task started "
        f"(slot: {GARBAGE_COLLECTION_HOUR:02d}:00 local, "
        f"retention: {SECURITY_AUDIT_RETENTION_DAYS}d)"
    )
    while True:
        try:
            await asyncio.sleep(seconds_until_next_run(GARBAGE_COLLECTION_HOUR))
            removed = prune_audit_log()
            if removed > 0:
                log_message(f"🗑️ Audit-Log cleanup: {removed} old entries removed")
        except Exception as exc:  # noqa: BLE001 — the nightly task must not end; logged
            log_exception("⚠️ Audit-Log cleanup task error", exc)
