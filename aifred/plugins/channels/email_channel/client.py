"""E-Mail client for IMAP (read) and SMTP (send).

All operations are synchronous (imaplib/smtplib) — wrapped in
asyncio.to_thread() by the tool executors.

Credentials are accessed exclusively through the CredentialBroker.

Two mailboxes: AIfred's own (service ``email``) and a read-only second one
(service ``email_readonly``). check_inbox, read_email and search_emails take the
account as a required argument and work through _ReadOnlyMailbox; everything
that sends or changes mail has no account parameter and reaches only AIfred's own
mailbox through _imap_connect.
"""

import email
import email.header
import email.utils
import hashlib
import imaplib
import re
import smtplib
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from lxml import etree, html

from ....lib.config import LIST_DEFAULT
from ....lib.credential_broker import broker
from ....lib.document_store import PARSERS, document_text
from ....lib.logging_utils import log_message
from ....lib.lxml_thread import run_in_lxml_thread
from ....lib.security import extract_sender_email
from .config import (
    EMAIL_IMAP_PORT_DEFAULT,
    EMAIL_SENT_FOLDER_DEFAULT,
    MAIL_INDEX_DIR,
)
from .mail_index import MailIndex, MailText


@dataclass
class EmailSummary:
    """Compact email representation for inbox listing."""

    msg_id: str
    subject: str
    sender: str
    date: str
    is_read: bool = True
    # Set where a list spans folders: a msg_id only means something within its folder.
    folder: str = ""
    sent_at: float = 0.0


@dataclass
class EmailMessage:
    """Full email with body text."""

    msg_id: str
    subject: str
    sender: str
    to: str
    date: str
    body: str
    auth_results: str  # SPF/DKIM/DMARC verdict: pass / fail / none
    attachments: list[str] = field(default_factory=list)  # Attachment filenames


@dataclass(frozen=True)
class ImapAccount:
    """Where and as whom to log in."""

    host: str
    port: int
    user: str
    password: str = field(repr=False)


# Broker service of the read-only second mailbox
_READONLY_SERVICE = "email_readonly"

# Fields the read-only mailbox cannot work without; the port has a default.
_READONLY_REQUIRED_KEYS = ("imap_host", "user", "password")

# PEEK leaves \Seen alone, so reading never marks a mail as read. These are the
# only FETCH forms of the read functions (see _ReadOnlyMailbox).
_FETCH_HEADERS = "(FLAGS BODY.PEEK[HEADER])"
_FETCH_MESSAGE = "(BODY.PEEK[])"

# HTML elements whose content is nobody's text, and those that end a line.
_HTML_WITHOUT_TEXT = ("script", "style", "head")
_HTML_LINE_BREAKS = ("br", "p", "div", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6")

# IMAP socket timeout (seconds) for tool operations. Without it a hung/slow
# server blocks a to_thread worker indefinitely and can exhaust the pool.
_IMAP_TIMEOUT_SECONDS = 30


def _safe_decode(payload: bytes, charset: str | None) -> str:
    """Decode bytes with a charset, tolerant of unknown/bogus charset names.

    ``bytes.decode(errors="replace")`` only replaces undecodable *bytes* — an
    unknown codec name (e.g. a crafted ``charset=nonsense``) still raises
    ``LookupError``. We catch that and fall back to utf-8 so a single malformed
    mail cannot crash the listener (which would retry the same UID forever).
    """
    try:
        return payload.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _reject_imap_arg(value: str, field_name: str) -> str:
    """Reject CR/LF in an IMAP command argument (msg_id, folder names).

    imaplib appends arguments to the command line terminated by CRLF without
    escaping, so an embedded ``\\r\\n`` from an LLM-generated tool arg would
    inject raw IMAP commands into the stream. Fail loudly instead.
    """
    if any(ch in value for ch in "\r\n"):
        raise ValueError(f"Illegal newline in IMAP argument {field_name!r}")
    return value


def _decode_header(raw: str | None) -> str:
    """Decode RFC2047 encoded header."""
    if not raw:
        return ""
    decoded = ""
    previous_charset = None
    for part, charset in email.header.decode_header(raw):
        text = _safe_decode(part, charset) if isinstance(part, bytes) else part
        # Adjacent encoded words join directly (RFC 2047). decode_header keeps the
        # space next to plain text, except at a folded line, where it strips it.
        at_plain_boundary = (charset is None) != (previous_charset is None)
        if decoded and at_plain_boundary and not decoded[-1].isspace() and not text[:1].isspace():
            decoded += " "
        decoded += text
        previous_charset = charset
    return decoded


def _decode_sender(raw: str | None) -> str:
    """From header as ``"Name" <address>``, the form the allowlist reads.

    The address comes from the raw header and only the name is decoded: decoding
    the whole header first would turn ``=?utf-8?q?owner=40x.de?=`` into an address
    no one sent from. The name stays quoted, so a decoded ``<`` or comma cannot
    pass for a second address, and on one line, since parseaddr stops at a line
    break even inside quotes. A header without one address stays as it is, for
    display: extract_sender_email finds nothing in it.
    """
    header = str(raw or "")
    name, address = email.utils.parseaddr(header)
    if not address:
        return header
    decoded_name = " ".join(_decode_header(name).split())
    return f'"{email.utils.quote(decoded_name)}" <{address}>' if decoded_name else address


def _html_text(source: str) -> str:
    """The text of an HTML mail, without markup. A plain walk over the document, no
    article extractor: those drop short mails and whatever looks like boilerplate. The
    bytes go to the parser because a str with an encoding declaration is refused. Parsed and
    read out in the lxml thread (see lxml_thread)."""
    return run_in_lxml_thread(_html_text_in_lxml_thread, source)


def _html_text_in_lxml_thread(source: str) -> str:
    parser = html.HTMLParser(encoding="utf-8")
    try:
        document = html.fromstring(source.encode("utf-8"), parser=parser)
    except etree.ParserError:  # Nothing but whitespace or comments
        return ""
    etree.strip_elements(document, *_HTML_WITHOUT_TEXT, etree.Comment, with_tail=False)
    for element in document.iter(*_HTML_LINE_BREAKS):
        element.tail = "\n" + (element.tail or "")
    # The text serialization, not HtmlElement.text_content: the same text (every text node; comments and processing
    # instructions left out), typed as str, where fromstring is typed to return a plain _Element without text_content.
    content = etree.tostring(document, method="text", encoding="unicode", with_tail=False)
    text = re.sub(r"[ \t]+", " ", content.replace("\xa0", " "))
    return re.sub(r"\s*\n\s*", "\n", text).strip()


def _extract_body(msg: email.message.Message) -> str:
    """Extract plain text body from email message."""
    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition", ""))
            if content_type == "text/plain" and "attachment" not in disposition:
                payload = part.get_payload(decode=True)
                # An empty text part beside the HTML says nothing about the mail
                if isinstance(payload, bytes) and payload.strip():
                    return _safe_decode(payload, part.get_content_charset())
        # No text part with content: the HTML one
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes):
                    return _html_text(_safe_decode(payload, part.get_content_charset()))
    else:
        payload = msg.get_payload(decode=True)
        if isinstance(payload, bytes):
            text = _safe_decode(payload, msg.get_content_charset())
            return _html_text(text) if msg.get_content_type() == "text/html" else text
    return ""


def _attachment_parts(msg: email.message.Message) -> Iterator[tuple[str, email.message.Message]]:
    """The attachments of a mail with their filenames."""
    if msg.is_multipart():
        for part in msg.walk():
            filename = part.get_filename()
            if filename and "attachment" in str(part.get("Content-Disposition", "")):
                yield _decode_header(filename), part


def _get_attachments(msg: email.message.Message) -> list[str]:
    """Get list of attachment filenames."""
    return [name for name, _part in _attachment_parts(msg)]


def _safe_parsedate(date_raw: str) -> datetime | None:
    """Parse an RFC 2822 Date header, tolerant of malformed values.

    ``parsedate_to_datetime`` raises on a broken Date header; a crafted mail
    must not abort a tool call. Returns None when unparseable.
    """
    if not date_raw:
        return None
    try:
        return email.utils.parsedate_to_datetime(date_raw)
    except (ValueError, TypeError):
        return None


def _broker_account(service: str) -> ImapAccount:
    """The account stored under one broker service."""
    return ImapAccount(
        host=broker.get(service, "imap_host"),
        port=int(broker.get(service, "imap_port") or EMAIL_IMAP_PORT_DEFAULT),
        user=broker.get(service, "user"),
        password=broker.get(service, "password"),
    )


def agent_mailbox_account() -> ImapAccount:
    """AIfred's own mailbox."""
    return _broker_account("email")


def readonly_mailbox_configured() -> bool:
    """Whether the second mailbox has its own credentials. Only its own fields
    count: the fields of AIfred's mailbox never stand in for missing ones."""
    return all(broker.is_set(_READONLY_SERVICE, key) for key in _READONLY_REQUIRED_KEYS)


def readonly_mailbox_account() -> ImapAccount:
    """The read-only second mailbox."""
    return _broker_account(_READONLY_SERVICE)


def _open_imap(account: ImapAccount, timeout: float = _IMAP_TIMEOUT_SECONDS) -> imaplib.IMAP4_SSL:
    """Authenticated TLS connection to ``account``."""
    ctx = ssl.create_default_context()
    imap = imaplib.IMAP4_SSL(account.host, account.port, ssl_context=ctx, timeout=timeout)
    imap.login(account.user, account.password)
    return imap


def _imap_connect(timeout: float = _IMAP_TIMEOUT_SECONDS) -> imaplib.IMAP4_SSL:
    """Connection to AIfred's own mailbox, the only one that may be changed:
    listener and every writing function. It takes no account on purpose.

    ``timeout``: Tools nutzen den 30-s-Default; der IDLE-Listener übergibt
    sein längeres Fenster (IDLE-Phase ist legitim minutenlang still).
    """
    return _open_imap(agent_mailbox_account(), timeout)


def _folder_names(imap: imaplib.IMAP4_SSL) -> list[str]:
    """The folders of a connection that hold mails."""
    status, folder_data = imap.list()
    if status != "OK":
        raise ValueError(f"Cannot list IMAP folders: {folder_data}")
    folders = []
    for item in folder_data:
        if isinstance(item, bytes):
            # Format: (\\flags) "delimiter" "name"
            parts = item.decode("utf-8", errors="replace")
            if "\\noselect" in parts.partition(")")[0].lower():
                continue
            # Extract folder name (last quoted string or last word)
            if '"' in parts:
                name = parts.rstrip('"').rsplit('"', 1)[-1].strip()
                if not name:
                    # Try second-to-last quoted segment
                    segments = parts.split('"')
                    name = segments[-2] if len(segments) >= 2 else parts.split()[-1]
            else:
                name = parts.split()[-1]
            folders.append(name)
    return folders


def _quoted(text: str) -> str:
    """An IMAP quoted string. imaplib sends arguments as they are, so a folder with
    a space would break the command and a quote could rewrite it."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class _ReadOnlyMailbox:
    """A folder opened with EXAMINE, the whole IMAP surface of the read functions.

    They hold this object, never the connection: STORE, COPY, APPEND, EXPUNGE and
    a FETCH without PEEK do not exist for them, on any account. EXAMINE lets the
    server refuse flag changes on top, but it would still allow COPY and APPEND,
    so it cannot carry the guarantee alone.
    """

    def __init__(self, imap: imaplib.IMAP4_SSL, folder: str) -> None:
        self._imap = imap
        self.open(folder)

    def open(self, folder: str) -> None:
        """Go on in ``folder``, on the same connection."""
        status, detail = self._imap.select(_quoted(folder), readonly=True)
        # Refused, imaplib stays connected but unselected: without this check the
        # next command would fail with a state error that hides the real reason.
        if status != "OK":
            raise ValueError(f"Cannot open IMAP folder {folder!r}: {detail}")

    def folders(self) -> list[str]:
        """All folders of this mailbox that hold mails."""
        return _folder_names(self._imap)

    def uid_validity(self) -> int:
        """UIDVALIDITY of the open folder, reported when it was opened."""
        _, data = self._imap.response("UIDVALIDITY")
        return int(data[0])

    def search(self, criteria: str) -> list[bytes]:
        """UIDs matching ASCII search criteria, ascending."""
        _, data = self._imap.uid("SEARCH", None, criteria)  # type: ignore[arg-type]
        return data[0].split() if data and data[0] else []

    def fetch_headers(self, uid: str) -> list:
        """Flags and headers."""
        return self._imap.uid("FETCH", uid, _FETCH_HEADERS)[1]

    def fetch_message(self, uid: str) -> list:
        """The complete message."""
        return self._imap.uid("FETCH", uid, _FETCH_MESSAGE)[1]


@contextmanager
def _examine(account: ImapAccount, folder: str) -> Iterator[_ReadOnlyMailbox]:
    """Open ``folder`` of ``account`` for reading, for the length of the block."""
    with _open_imap(account) as imap:
        yield _ReadOnlyMailbox(imap, folder)


def _summary(msg_id: str, fetched: list) -> EmailSummary | None:
    """List entry from a FETCH of flags and headers."""
    flags = b" ".join(part[0] if isinstance(part, tuple) else part for part in fetched if part)
    for part in fetched:
        if isinstance(part, tuple) and b"HEADER" in part[0]:
            msg = email.message_from_bytes(part[1])
            date = msg.get("Date", "")
            parsed_date = _safe_parsedate(date)
            return EmailSummary(
                msg_id=msg_id,
                subject=_decode_header(msg.get("Subject", "")),
                sender=_decode_sender(msg.get("From", "")),
                date=parsed_date.strftime("%d.%m.%Y %H:%M") if parsed_date else date,
                is_read=b"\\Seen" in flags,
                sent_at=parsed_date.timestamp() if parsed_date else 0.0,
            )
    return None


def _summaries(mailbox: _ReadOnlyMailbox, uids: list[str], n: int | None) -> list[EmailSummary]:
    """List entries of the newest ``n`` of ``uids`` (ascending), newest first; all with None."""
    # n <= 0 would slice to the ENTIRE list (uids[-0:] == all)
    chosen = uids if n is None else uids[-max(1, n):]
    entries = (_summary(uid, mailbox.fetch_headers(uid)) for uid in reversed(chosen))
    return [entry for entry in entries if entry is not None]


def check_inbox(
    account: ImapAccount, n: int | None = LIST_DEFAULT, folder: str = "INBOX", unread_only: bool = False
) -> tuple[list[EmailSummary], int]:
    """The newest mails of a folder and how many there are in all.

    Returned ``msg_id`` values are IMAP UIDs — stable across connections
    (unlike sequence numbers, which shift on every expunge), so a later
    read/delete/move on a separate connection hits the same mail.
    """
    _reject_imap_arg(folder, "folder")
    with _examine(account, folder) as mailbox:
        uids = [u.decode() for u in mailbox.search("UNSEEN" if unread_only else "ALL")]
        results = _summaries(mailbox, uids, n)
    log_message(f"📧 Email: fetched {len(results)} of {len(uids)} from {folder}")
    return results, len(uids)


def read_emails(account: ImapAccount, msg_ids: list[str], folder: str = "INBOX") -> tuple[list[EmailMessage], list[str]]:
    """Full emails by UID, in the order asked for, and the UIDs that do not exist."""
    for msg_id in msg_ids:
        _reject_imap_arg(msg_id, "msg_id")
    _reject_imap_arg(folder, "folder")
    from . import _parse_auth_results

    mails: list[EmailMessage] = []
    missing: list[str] = []
    with _examine(account, folder) as mailbox:
        for msg_id in msg_ids:
            msg_data = mailbox.fetch_message(msg_id)
            if not msg_data or not msg_data[0] or not isinstance(msg_data[0], tuple):
                missing.append(msg_id)
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            date = msg.get("Date", "")
            parsed_date = _safe_parsedate(date)
            mails.append(EmailMessage(
                msg_id=msg_id,
                subject=_decode_header(msg.get("Subject", "")),
                sender=_decode_sender(msg.get("From", "")),
                to=_decode_header(msg.get("To", "")),
                date=parsed_date.strftime("%d.%m.%Y %H:%M") if parsed_date else date,
                body=_extract_body(msg),
                auth_results=_parse_auth_results(msg),
                attachments=_get_attachments(msg),
            ))
    log_message(f"📧 Email: read {len(mails)} of {len(msg_ids)} from {folder}")
    return mails, missing


def read_attachment(account: ImapAccount, msg_id: str, name: str, folder: str = "INBOX") -> bytes:
    """One attachment of a mail, by the filename the mail lists."""
    _reject_imap_arg(msg_id, "msg_id")
    _reject_imap_arg(folder, "folder")
    with _examine(account, folder) as mailbox:
        msg_data = mailbox.fetch_message(msg_id)
    if not msg_data or not msg_data[0] or not isinstance(msg_data[0], tuple):
        raise ValueError(f"Email {msg_id} not found")
    msg = email.message_from_bytes(msg_data[0][1])
    for filename, part in _attachment_parts(msg):
        payload = part.get_payload(decode=True)
        if filename == name and isinstance(payload, bytes):
            return payload
    raise ValueError(f"Email {msg_id} has no attachment {name!r}, it has: {', '.join(_get_attachments(msg)) or 'none'}")


def _mail_text(raw: bytes) -> MailText:
    """What the mail index holds of a mail: headers, text, attachment names, and the
    text of attachments the document parsers can read. A scan has none."""
    msg = email.message_from_bytes(raw)
    attachments: list[str] = []
    for name, part in _attachment_parts(msg):
        attachments.append(name)
        payload = part.get_payload(decode=True)
        if isinstance(payload, bytes) and Path(name).suffix.lower() in PARSERS:
            try:
                attachments.append(document_text(payload, name))
            except Exception as exc:  # noqa: BLE001 — the mail stays findable by everything else
                log_message(f"📧 Mail index: attachment {name!r} is unreadable: {exc}", "warning")
    sent = _safe_parsedate(msg.get("Date", ""))
    return MailText(
        subject=_decode_header(msg.get("Subject", "")),
        sender=_decode_sender(msg.get("From", "")),
        recipients=" ".join(_decode_header(msg.get(header, "")) for header in ("To", "Cc")),
        body=_extract_body(msg),
        attachments="\n".join(attachments),
        sent_at=sent.timestamp() if sent else 0.0,
    )


_mail_indexes: dict[Path, MailIndex] = {}


def _mail_index(account: ImapAccount) -> MailIndex:
    """The index of ``account``, one file per mailbox."""
    name = hashlib.sha256(f"{account.host}\0{account.user}".encode()).hexdigest()[:16]
    path = MAIL_INDEX_DIR / f"{name}.sqlite"
    return _mail_indexes.setdefault(path, MailIndex(path))


def search_emails(
    account: ImapAccount, query: str, folder: str | None = None, n: int | None = LIST_DEFAULT
) -> tuple[list[EmailSummary], int, int]:
    """Mails holding every word of ``query`` or a part of it, in headers, text or
    attachments, by the local index: the newest hits, how many there are in all, and
    how many mails the index has not read yet. Without ``folder`` it covers every
    folder. Returned ``msg_id`` values are UIDs of the folder each hit names."""
    index = _mail_index(account)
    index.refresh(lambda: _examine(account, "INBOX"), _mail_text)
    found = index.find(query, folder)
    chosen = found if n is None else found[:max(1, n)]

    uids_by_folder: dict[str, list[str]] = {}
    for name, uid in chosen:
        uids_by_folder.setdefault(name, []).append(str(uid))
    hits: list[EmailSummary] = []
    # Flags and headers come from the mailbox: the read state changes, the index knows none.
    if uids_by_folder:
        with _examine(account, "INBOX") as mailbox:
            for name, uids in uids_by_folder.items():
                mailbox.open(name)
                hits += [replace(entry, folder=name) for entry in _summaries(mailbox, sorted(uids, key=int), None)]
    hits.sort(key=lambda entry: entry.sent_at, reverse=True)

    log_message(f"📧 Email: search '{query}' → {len(hits)} of {len(found)} results, {index.pending} mails not indexed yet")
    return hits, len(found), index.pending


def _file_part(path: str, disposition: str, content_id: str | None = None) -> email.message.Message:
    """A MIME part for a local file; ``content_id`` makes it addressable as ``cid:``."""
    import mimetypes
    from email import encoders as _encoders
    from email.mime.base import MIMEBase

    ctype, _enc = mimetypes.guess_type(path)
    maintype, _, subtype = (ctype or "application/octet-stream").partition("/")
    part = MIMEBase(maintype, subtype or "octet-stream")
    with open(path, "rb") as fh:
        part.set_payload(fh.read())
    _encoders.encode_base64(part)
    if content_id:
        part.add_header("Content-ID", f"<{content_id}>")
    # Path(...).name strips any directory — the recipient sees just the
    # filename, never a server path.
    part.add_header("Content-Disposition", disposition, filename=Path(path).name)
    return part


def _own_sender() -> str:
    """The From header of AIfred's mails."""
    email_user = broker.get("email", "user")
    email_from = broker.get("email", "from") or email_user
    # If EMAIL_FROM is a display name without address, combine with EMAIL_USER
    if email_from and "@" not in email_from:
        return f'"{email_from}" <{email_user}>'
    return email_from


def own_address() -> str:
    """The address AIfred writes from. A display name proves nothing, anyone can use it."""
    return extract_sender_email(_own_sender())


def send_email(
    to: str,
    subject: str,
    body: str,
    reply_to_id: str | None = None,
    session_id: str | None = None,
    html: str | None = None,
    attachments: list[str] | None = None,
    inline_images: list[tuple[str, str]] | None = None,
) -> str:
    """Send an email via SMTP. Returns confirmation string.

    If session_id is provided, registers the outgoing Message-ID in the
    routing table so replies land in the same session.

    When ``html`` is given, a multipart/alternative message is built
    with both the plain-text body (``body``) and the HTML version, so
    rich-text mail clients render the HTML and lite clients fall back
    to the plain version. Without ``html``, a plain-text-only message
    is sent (no multipart wrapping).

    ``inline_images`` are ``(content_id, local path)`` pairs the HTML refers
    to as ``cid:<content_id>``: the body becomes a multipart/related with the
    images as inline parts (needs ``html``). ``attachments`` are local file
    paths: the message above becomes the first part of a multipart/mixed
    container with the files attached. The caller is responsible for
    resolving/validating the paths (see resolve_outbound_attachment).
    """
    # Reject control characters in header values (CR/LF would otherwise raise
    # an opaque HeaderParseError deep in smtplib). to/subject come from
    # LLM-generated tool args — fail loudly and early with a clear message.
    for field_name, value in (("to", to), ("subject", subject)):
        if any(ch in value for ch in "\r\n"):
            raise ValueError(f"Illegal newline in email {field_name!r}")
    # reply_to_id comes from an attacker-controlled inbound Message-ID; a CRLF
    # would otherwise raise deep in the email flattener and abort the reply.
    if reply_to_id and any(ch in reply_to_id for ch in "\r\n"):
        raise ValueError("Illegal newline in reply_to_id")

    email_user = broker.get("email", "user")
    sender = _own_sender()

    body_part: email.message.Message
    if html:
        # multipart/alternative: text first, then html — RFC 2046 says
        # the most-faithful representation comes last, so the mail client
        # picks html when it can render it, falls back to text otherwise.
        body_part = MIMEMultipart("alternative")
        body_part.attach(MIMEText(body, "plain", "utf-8"))
        body_part.attach(MIMEText(html, "html", "utf-8"))
    else:
        body_part = MIMEText(body, "plain", "utf-8")

    msg: email.message.Message
    if inline_images:
        if not html:
            raise ValueError("Inline images need an HTML body")
        # multipart/related: the body first, the images it refers to by cid.
        related = MIMEMultipart("related")
        related.attach(body_part)
        for content_id, image_path in inline_images:
            related.attach(_file_part(image_path, "inline", content_id))
        body_part = related

    if attachments:
        # multipart/mixed: the body (text, alternative or related) as the
        # first part, the files as attachment parts.
        mixed = MIMEMultipart("mixed")
        mixed.attach(body_part)
        for attachment_path in attachments:
            mixed.attach(_file_part(attachment_path, "attachment"))
        msg = mixed
    else:
        msg = body_part
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    # Generate Message-ID so replies can be routed back
    message_id = email.utils.make_msgid(domain=email_user.split("@")[-1] if "@" in email_user else "local")
    msg["Message-ID"] = message_id
    if reply_to_id:
        msg["In-Reply-To"] = reply_to_id
        msg["References"] = reply_to_id
    # RFC 3834: AIfred-Mails sind maschinell erzeugt — der Header hält
    # wohlerzogene Autoresponder (Out-of-Office etc.) davon ab, auf unsere
    # Antworten wieder zu antworten (Loop-Schutz, Gegenstück zum
    # Inbound-Skip in _process_uid).
    msg["Auto-Submitted"] = "auto-replied" if reply_to_id else "auto-generated"

    smtp_host = broker.get("email", "smtp_host")
    smtp_port = int(broker.get("email", "smtp_port") or "587")
    ctx = ssl.create_default_context()
    # Port 465 = implizites TLS (SMTPS). Sonst STARTTLS — smtplib wirft
    # SMTPNotSupportedError, wenn ein MITM die STARTTLS-Capability strippt;
    # es gibt keinen stillen Klartext-Fallback (Login erst nach TLS).
    with (
        smtplib.SMTP_SSL(smtp_host, smtp_port, context=ctx)
        if smtp_port == 465
        else smtplib.SMTP(smtp_host, smtp_port)
    ) as smtp:
        if smtp_port != 465:
            smtp.starttls(context=ctx)
        smtp.login(email_user, broker.get("email", "password"))
        smtp.send_message(msg)

    # Copy to Sent folder (like any normal mail client). Folder name is
    # configurable (EMAIL_SENT_FOLDER, provider-specific) — no guessing chain.
    sent_folder = broker.get("email", "sent_folder") or EMAIL_SENT_FOLDER_DEFAULT
    try:
        with _imap_connect() as imap:
            status, _ = imap.select(sent_folder)
            if status == "OK":
                import time
                imap.append(sent_folder, "\\Seen", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            else:
                log_message(
                    f"📧 Email: Sent folder '{sent_folder}' not found — copy skipped "
                    f"(set EMAIL_SENT_FOLDER in the credentials dialog)", "warning"
                )
    except Exception as exc:  # noqa: BLE001 — the mail is out, only its copy failed
        log_message(f"📧 Email: could not copy to Sent folder '{sent_folder}': {exc}", "warning")

    # Register outgoing Message-ID for session routing (single source of truth)
    if session_id:
        from ....lib.routing_table import routing_table
        routing_table.set_route("email", message_id, session_id)

    log_message(f"📧 Email: sent to {to} — {subject} (Message-ID: {message_id})")
    return f"Email sent to {to}: {subject} [msg_id:{message_id}]"


def delete_email(msg_id: str, folder: str = "INBOX") -> str:
    """Delete an email by UID.

    UID commands — sequence numbers shift when any client expunges between
    the listing and this call, which would delete the WRONG mail.
    """
    _reject_imap_arg(msg_id, "msg_id")
    _reject_imap_arg(folder, "folder")
    with _imap_connect() as imap:
        imap.select(folder)
        imap.uid("STORE", msg_id, "+FLAGS", "\\Deleted")
        imap.expunge()

    log_message(f"📧 Email: deleted msg {msg_id} from {folder}")
    return f"Email {msg_id} deleted from {folder}"


def move_email(msg_id: str, target_folder: str, source_folder: str = "INBOX") -> str:
    """Move an email to a different folder via IMAP COPY + DELETE."""
    _reject_imap_arg(msg_id, "msg_id")
    _reject_imap_arg(target_folder, "target_folder")
    _reject_imap_arg(source_folder, "source_folder")
    with _imap_connect() as imap:
        imap.select(source_folder)
        # UID COPY to target, then delete from source (UIDs are stable
        # across connections, sequence numbers are not)
        status, _ = imap.uid("COPY", msg_id, target_folder)
        if status != "OK":
            raise ValueError(f"COPY failed: {status}")
        imap.uid("STORE", msg_id, "+FLAGS", "\\Deleted")
        imap.expunge()

    log_message(f"📧 Email: moved msg {msg_id} from {source_folder} to {target_folder}")
    return f"Email {msg_id} moved to {target_folder}"


def list_folders() -> list[str]:
    """List all IMAP folders/mailboxes."""
    with _imap_connect() as imap:
        folders = _folder_names(imap)

    log_message(f"📧 Email: listed {len(folders)} folders")
    return folders


def create_folder(folder_name: str) -> str:
    """Create a new IMAP folder/mailbox."""
    _reject_imap_arg(folder_name, "folder_name")
    with _imap_connect() as imap:
        status, response = imap.create(folder_name)
        if status != "OK":
            raise ValueError(f"CREATE failed: {status} — {response}")

    log_message(f"📧 Email: created folder '{folder_name}'")
    return f"Folder '{folder_name}' created"


def mark_email(msg_id: str, flag: str, folder: str = "INBOX") -> str:
    """Set or remove a flag on an email.

    flag: "read", "unread", "flagged", "unflagged"
    """
    flag_map = {
        "read": ("+FLAGS", "\\Seen"),
        "unread": ("-FLAGS", "\\Seen"),
        "flagged": ("+FLAGS", "\\Flagged"),
        "unflagged": ("-FLAGS", "\\Flagged"),
    }
    if flag not in flag_map:
        raise ValueError(f"Unknown flag: {flag}. Use: {list(flag_map.keys())}")

    action, imap_flag = flag_map[flag]

    _reject_imap_arg(msg_id, "msg_id")
    _reject_imap_arg(folder, "folder")
    with _imap_connect() as imap:
        imap.select(folder)
        imap.uid("STORE", msg_id, action, imap_flag)

    log_message(f"📧 Email: marked msg {msg_id} as {flag}")
    return f"Email {msg_id} marked as {flag}"
