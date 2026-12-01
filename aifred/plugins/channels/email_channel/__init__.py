"""E-Mail Channel Plugin — IMAP IDLE listener + SMTP reply.

Drop-in plugin for the Message Hub channel system.
Monitors an IMAP inbox via IDLE and sends replies via SMTP.

A second mailbox can be read on an agent's request (tool ``email_readonly``).
It has no listener and triggers nothing; the channel is AIfred's own mailbox.
"""

from __future__ import annotations

import asyncio
import email as email_lib
import email.utils
import imaplib
import pathlib
import re
import socket
from datetime import datetime, timezone, UTC
from typing import TYPE_CHECKING

from .config import (
    EMAIL_IMAP_PORT_DEFAULT,
    EMAIL_READONLY_IMAP_HOST_DEFAULT,
    EMAIL_SENT_FOLDER_DEFAULT,
)
from ....lib.plugin_base import PORT_NUMBER, BaseChannel, CredentialField
from ....lib.logging_utils import log_message
from ....lib.security import TIER_COMMUNICATE
from ....lib.user_error import SystemFault

if TYPE_CHECKING:
    from ....lib.envelope import InboundMessage, OutboundMessage
    from ....lib.function_calling import Tool
    from ....lib.plugin_base import PluginContext

# How often to re-issue IDLE (RFC recommends max 29 min, we use 5 min)
_IDLE_TIMEOUT_SECONDS = 5 * 60

# After a connection error, wait before reconnecting
_RECONNECT_DELAY_SECONDS = 30

# Persistent tracking: last processed UID (survives worker restarts)
_CHECKPOINT_FILE = None  # Initialized lazily

# E3: per-UID failure counter (in-memory, keyed by UID string). Survives
# reconnects within the process so retries actually accumulate; a process
# restart resets it (then the UID gets a fresh set of attempts — harmless,
# it's rare). Not persisted on purpose: a restart is itself a state change
# that may fix the poison (e.g. new code).
_uid_failures: dict[str, int] = {}


def _get_checkpoint_file() -> pathlib.Path:
    """Get path to the IMAP checkpoint file."""
    global _CHECKPOINT_FILE
    if _CHECKPOINT_FILE is None:
        from ....lib.config import DATA_DIR
        _CHECKPOINT_FILE = DATA_DIR / "message_hub" / "imap_checkpoint.json"
        _CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    return _CHECKPOINT_FILE


def _load_checkpoint() -> tuple[int, int]:
    """Load last processed UID and UIDVALIDITY from disk.

    Returns (last_uid, uidvalidity). Both 0 if no checkpoint exists.
    """
    import json
    path = _get_checkpoint_file()
    if not path.exists():
        return 0, 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return int(data.get("last_uid", 0)), int(data.get("uidvalidity", 0))
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        # Korrupter Checkpoint = Recovery wird komplett übersprungen — das
        # darf nicht geräuschlos passieren.
        log_message(f"Email Plugin: corrupt checkpoint file, starting fresh: {exc}", "warning")
        return 0, 0


def _save_checkpoint(last_uid: int, uidvalidity: int) -> None:
    """Persist the last processed UID and UIDVALIDITY."""
    import json
    path = _get_checkpoint_file()
    path.write_text(
        json.dumps({"last_uid": last_uid, "uidvalidity": uidvalidity}),
        encoding="utf-8",
    )


def _close_connection(imap: imaplib.IMAP4_SSL) -> None:
    """Drop the listener's connection without a goodbye (no LOGOUT: in IDLE it never gets an answer).

    The socket goes down first: that ends a thread still blocked in a read on it. ``imap.shutdown()`` alone waits for
    that reader, because closing the buffered file takes the lock the reader holds. A dead connection reports
    ``ENOTCONN`` or ``EBADF``; the connection is gone either way.
    """
    try:
        imap.socket().shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        imap.shutdown()
    except OSError:
        pass


class EmailChannel(BaseChannel):
    """E-Mail channel via IMAP IDLE + SMTP."""

    # ── Identity ──────────────────────────────────────────────

    @property
    def name(self) -> str:
        return "email"

    @property
    def icon(self) -> str:
        return "mail"

    @property
    def emoji(self) -> str:
        return "📧"

    # ── Security ──────────────────────────────────────────────

    default_tier = TIER_COMMUNICATE     # an outside sender: may get an answer, not more
    default_rate_limit = 5

    def is_owner(self, sender: str, metadata: dict) -> bool:
        # A9: owner elevation grants WRITE_DATA — require the receiving
        # provider's explicit SPF/DKIM/DMARC "pass" verdict (stamped into
        # Authentication-Results, parsed by _parse_auth_results into
        # metadata["auth_results"]). "none" (provider without AR headers)
        # and "fail" never elevate: the From header alone is forgeable.
        from ....lib.security import extract_sender_email, first_allowlist_entry

        if metadata.get("auth_results") != "pass":
            return False
        first_entry = first_allowlist_entry("email", "allowed_senders").lower()
        if not first_entry:
            return False
        # Extract the real address from '"Name" <user@mail.de>' — parseaddr so
        # a spoofed display name cannot masquerade as the owner address.
        sender_email = extract_sender_email(sender)
        if sender_email == first_entry:
            return True
        # Domain whitelist: an entry written as "@example.com" matches any
        # address on that domain. A bare suffix is NOT accepted — otherwise
        # "attacker@evil-e.mail.de" would match a "e.mail.de" entry and an
        # attacker could spoof owner privileges (owner addresses are forgeable).
        return bool(first_entry.startswith("@") and sender_email.endswith(first_entry))

    def recipient_from_mapping(self, entry: dict) -> str:
        # "email_out" in user_mapping.json: where results go when it is not the address the user writes from.
        out = entry.get("email_out")
        if out:
            return out[0] if isinstance(out, list) else str(out)
        return super().recipient_from_mapping(entry)

    def fallback_recipient(self) -> str:
        from ....lib.security import first_listed_recipient
        return first_listed_recipient("email", "allowed_senders")

    # ── Credentials ───────────────────────────────────────────

    @property
    def credential_fields(self) -> list[CredentialField]:
        return [
            CredentialField(
                env_key="EMAIL_IMAP_HOST",
                label_key="email_cred_imap_host",
                placeholder="imap.example.com",
                group="imap",
                width_ratio=3,
            ),
            CredentialField(
                env_key="EMAIL_IMAP_PORT",
                label_key="email_cred_imap_port",
                default=EMAIL_IMAP_PORT_DEFAULT,
                number=PORT_NUMBER,
                group="imap",
                width_ratio=1,
            ),
            CredentialField(
                env_key="EMAIL_SMTP_HOST",
                label_key="email_cred_smtp_host",
                placeholder="smtp.example.com",
                group="smtp",
                width_ratio=3,
            ),
            CredentialField(
                env_key="EMAIL_SMTP_PORT",
                label_key="email_cred_smtp_port",
                default="587",
                number=PORT_NUMBER,
                group="smtp",
                width_ratio=1,
            ),
            CredentialField(
                env_key="EMAIL_USER",
                label_key="email_cred_user",
                placeholder="user@example.com",
            ),
            CredentialField(
                env_key="EMAIL_PASSWORD",
                label_key="email_cred_password",
                is_password=True,  # is_secret=True implied by is_password
            ),
            CredentialField(
                env_key="EMAIL_FROM",
                label_key="email_cred_from",
                placeholder="Display Name",
            ),
            CredentialField(
                env_key="EMAIL_ALLOWED_SENDERS",
                label_key="email_cred_allowed_senders",
                placeholder="user@example.com, @family.de",
            ),
            CredentialField(
                env_key="EMAIL_SENT_FOLDER",
                label_key="email_cred_sent_folder",
                default=EMAIL_SENT_FOLDER_DEFAULT,
            ),
            CredentialField(
                env_key="EMAIL_READONLY_IMAP_HOST",
                label_key="email_cred_readonly_imap_host",
                default=EMAIL_READONLY_IMAP_HOST_DEFAULT,
                group="imap_readonly",
                width_ratio=3,
            ),
            CredentialField(
                env_key="EMAIL_READONLY_IMAP_PORT",
                label_key="email_cred_readonly_imap_port",
                default=EMAIL_IMAP_PORT_DEFAULT,
                number=PORT_NUMBER,
                group="imap_readonly",
                width_ratio=1,
            ),
            # No placeholder: it would become the default and be saved as a value.
            # The login is a private address, so it goes to .env with the password.
            CredentialField(
                env_key="EMAIL_READONLY_USER",
                label_key="email_cred_readonly_user",
                is_secret=True,
            ),
            CredentialField(
                env_key="EMAIL_READONLY_PASSWORD",
                label_key="email_cred_readonly_password",
                is_password=True,  # is_secret=True implied by is_password
            ),
        ]

    def is_configured(self) -> bool:
        from ....lib.credential_broker import broker
        return (
            broker.get("email", "enabled").lower() == "true"
            and broker.is_set("email", "imap_host")
            and broker.is_set("email", "user")
            and broker.is_set("email", "password")
        )

    def apply_credentials(self, values: dict[str, str]) -> None:
        """Update runtime credentials via the broker."""
        from ....lib.credential_broker import broker

        broker.set_runtime("email", "enabled", "true")

        # Map UI field env_keys to broker (service, key) pairs
        _field_to_broker = {
            "EMAIL_IMAP_HOST": ("email", "imap_host"),
            "EMAIL_IMAP_PORT": ("email", "imap_port"),
            "EMAIL_SMTP_HOST": ("email", "smtp_host"),
            "EMAIL_SMTP_PORT": ("email", "smtp_port"),
            "EMAIL_USER": ("email", "user"),
            "EMAIL_PASSWORD": ("email", "password"),
            "EMAIL_FROM": ("email", "from"),
            "EMAIL_SENT_FOLDER": ("email", "sent_folder"),
            "EMAIL_ALLOWED_SENDERS": ("email", "allowed_senders"),
            "EMAIL_READONLY_IMAP_HOST": ("email_readonly", "imap_host"),
            "EMAIL_READONLY_IMAP_PORT": ("email_readonly", "imap_port"),
            "EMAIL_READONLY_USER": ("email_readonly", "user"),
            "EMAIL_READONLY_PASSWORD": ("email_readonly", "password"),
        }
        for env_key, (service, key) in _field_to_broker.items():
            val = values.get(env_key, "")
            if val:
                broker.set_runtime(service, key, val)

        # Default EMAIL_FROM to EMAIL_USER
        if not values.get("EMAIL_FROM"):
            broker.set_runtime("email", "from", values.get("EMAIL_USER", ""))

    # ── Listener ──────────────────────────────────────────────

    async def listener_loop(self) -> None:
        """IMAP IDLE loop — runs until cancelled."""
        from ....lib.credential_broker import broker

        if not self.is_configured():
            self.channel_log("Email Plugin: not configured, not starting", "warning")
            return

        self.channel_log("Email Plugin: starting IMAP IDLE listener...")

        while True:
            imap: imaplib.IMAP4_SSL | None = None
            try:
                imap, uidvalidity = await asyncio.to_thread(
                    _connect_imap,
                    broker.get("email", "imap_host"),
                    int(broker.get("email", "imap_port") or EMAIL_IMAP_PORT_DEFAULT),
                    broker.get("email", "user"),
                    broker.get("email", "password"),
                )
                # Typverengung: die to_thread-Inferenz lässt mypy sonst beim
                # deklarierten Optional (Cleanup in den except-Blöcken) stehen.
                assert imap is not None

                # ── Startup Recovery ─────────────────────────────
                # Check for emails that arrived while we were down.
                saved_uid, saved_uv = _load_checkpoint()
                all_uids = await asyncio.to_thread(_get_existing_uids, imap)
                max_uid = max(int(u) for u in all_uids) if all_uids else 0

                if saved_uv != 0 and saved_uv != uidvalidity:
                    self.channel_log("Email Plugin: UIDVALIDITY changed, skipping recovery")
                    missed_uids: set[bytes] = set()
                elif saved_uid > 0:
                    missed_uids = {u for u in all_uids if int(u) > saved_uid}
                else:
                    # First run ever — no checkpoint, treat all as known
                    missed_uids = set()

                # First run / UIDVALIDITY change: nothing to recover — write
                # the baseline checkpoint so only future mails count as new.
                # On the normal path the checkpoint advances per UID AFTER
                # processing (inside _process_uid), so a failed mail stays
                # above the checkpoint and is retried on the next reconnect
                # until EMAIL_MAX_PROCESS_ATTEMPTS quarantines it (E3).
                if saved_uid == 0 or (saved_uv != 0 and saved_uv != uidvalidity):
                    _save_checkpoint(max_uid, uidvalidity)

                if missed_uids:
                    self.channel_log(f"Email Plugin: recovering {len(missed_uids)} missed email(s)...")
                    for uid in sorted(missed_uids, key=lambda u: int(u)):
                        await self._process_uid(imap, uid)

                known_uids = all_uids
                self.channel_log(f"Email Plugin: connected, {len(known_uids)} existing messages"
                            f" (highest UID {max_uid})")

                while True:
                    # Wrap entire IDLE cycle in timeout — if ANY part hangs
                    # (dead socket, stale connection), we break out and reconnect.
                    try:
                        await asyncio.wait_for(
                            self._idle_cycle(imap),
                            timeout=_IDLE_TIMEOUT_SECONDS + 60,  # IDLE timeout + margin for DONE/drain
                        )
                    except TimeoutError:
                        self.channel_log("Email Plugin: IDLE cycle timeout, reconnecting...")
                        raise OSError("IDLE cycle timeout")  # triggers reconnect

                    # Check for new messages after IDLE wakeup. The checkpoint
                    # advances per UID inside _process_uid (single source of
                    # truth) — no batch advance here, so a failed mail is
                    # retried after reconnect instead of being skipped.
                    current_uids = await asyncio.to_thread(_get_existing_uids, imap)
                    new_uids = current_uids - known_uids

                    for uid in sorted(new_uids, key=lambda u: int(u)):
                        await self._process_uid(imap, uid)

                    known_uids = current_uids

            except asyncio.CancelledError:
                self.channel_log("Email Plugin: shutting down")
                if imap:
                    _close_connection(imap)
                return

            except OSError as exc:
                if "IDLE" in str(exc) and "timeout" in str(exc):
                    # Normal IDLE timeout — not an error, just reconnect immediately
                    if imap:
                        _close_connection(imap)
                    continue
                self.channel_log(f"Email Plugin: error — {exc}, reconnecting in {_RECONNECT_DELAY_SECONDS}s", "error")
                if imap:
                    _close_connection(imap)
                await asyncio.sleep(_RECONNECT_DELAY_SECONDS)
            except Exception as exc:  # noqa: BLE001 — the listener reconnects whatever went wrong
                self.channel_log(f"Email Plugin: error — {exc}, reconnecting in {_RECONNECT_DELAY_SECONDS}s", "error")
                if imap:
                    _close_connection(imap)
                await asyncio.sleep(_RECONNECT_DELAY_SECONDS)

    # ── IDLE cycle ────────────────────────────────────────────

    async def _idle_cycle(self, imap: imaplib.IMAP4_SSL) -> None:
        """Single IDLE enter → wait → exit cycle.

        Wrapped in asyncio.wait_for by the caller so a dead connection
        triggers a timeout instead of hanging forever.

        The thread reading the IDLE event is never abandoned: when the IDLE
        window passes without an event, DONE goes out and the server's answer
        to it is taken from that same read. An abandoned read (asyncio can give
        a thread up, not stop it) swallowed the answer to DONE, the drain
        waited in vain and every quiet window ended in a fresh login: about
        290 logins a day, which mail.de refused now and then for a minute or
        two (24./25.11.2026).
        """
        tag = b"A001"
        await asyncio.to_thread(imap.send, tag + b" IDLE\r\n")

        read = asyncio.ensure_future(asyncio.to_thread(_read_idle_response, imap))
        try:
            finished, _ = await asyncio.wait({read}, timeout=_IDLE_TIMEOUT_SECONDS)
            if not finished:
                self.channel_log("Email Plugin: IDLE timeout (no events), re-entering IDLE")

            # Exit IDLE — DONE + the answer can hang on dead connections.
            # Use a short timeout so we don't wait for the outer watchdog.
            await asyncio.wait_for(asyncio.to_thread(imap.send, b"DONE\r\n"), timeout=10)
            response = await asyncio.wait_for(read, timeout=10)
            if response.startswith(tag):
                return  # the answer to DONE: no event came
            self.channel_log(f"Email Plugin: IDLE wakeup — {response.strip().decode(errors='replace')}")
            await asyncio.wait_for(asyncio.to_thread(_drain_idle_response, imap, tag), timeout=10)
        except TimeoutError:
            # DONE/answer hung — connection is dead, let outer loop reconnect
            raise OSError("IDLE exit timeout")
        finally:
            # On cancellation the read is still pending; the listener closes the connection, which ends its thread.
            # Without this the read's error would surface later as "exception was never retrieved".
            read.cancel()

    # ── Single-mail processing ─────────────────────────────────

    async def _process_uid(self, imap: imaplib.IMAP4_SSL, uid: bytes) -> None:
        """Bounded-retry wrapper around :meth:`_process_uid_once` (E3).

        A UID whose processing raises is retried on the next reconnect
        cycle. After ``EMAIL_MAX_PROCESS_ATTEMPTS`` failures the mail is
        quarantined (server-side ``\\Flagged``) and skipped (checkpoint
        advances) so a single poison message can never block the queue
        forever. Transient errors (LLM backend down) simply retry and
        succeed later.
        """
        from .config import EMAIL_MAX_PROCESS_ATTEMPTS

        try:
            await self._process_uid_once(imap, uid)
            _uid_failures.pop(uid.decode(), None)  # success → clear counter
            return
        except SystemFault as exc:
            # Not the mail's fault: no attempt counts against it, it stays unprocessed and comes again after the repair.
            self.channel_log(f"Email Plugin: UID {uid.decode()} not processed, the system cannot work: {exc}", "error")
            raise
        except Exception as exc:
            key = uid.decode()
            attempts = _uid_failures.get(key, 0) + 1
            _uid_failures[key] = attempts
            if attempts < EMAIL_MAX_PROCESS_ATTEMPTS:
                self.channel_log(
                    f"Email Plugin: processing UID {key} failed "
                    f"(attempt {attempts}/{EMAIL_MAX_PROCESS_ATTEMPTS}), "
                    f"will retry — {exc}",
                    "warning",
                )
                raise  # let the outer loop reconnect + retry (30s backoff)
            # Give up: quarantine + skip so the queue unblocks.
            self.channel_log(
                f"Email Plugin: UID {key} failed {attempts}× — quarantining "
                f"(flagged on server) and skipping. Last error: {exc}",
                "error",
            )
            self._quarantine_uid(imap, uid)
            self._update_checkpoint(uid)
            _uid_failures.pop(key, None)

    async def _process_uid_once(self, imap: imaplib.IMAP4_SSL, uid: bytes) -> None:
        """Fetch, validate, and dispatch a single email by UID.

        Writes checkpoint after processing (including blocked mails)
        so no UID is retried endlessly. May raise on fetch/dispatch
        errors — the caller (:meth:`_process_uid`) applies bounded retry.
        """
        inbound = await asyncio.to_thread(_fetch_email_as_inbound, imap, uid)
        if not inbound:
            self._update_checkpoint(uid)
            return
        if not _is_sender_allowed(inbound.sender):
            self.channel_log(f"Email Plugin: blocked mail from {inbound.sender} (not in whitelist)")
            self._update_checkpoint(uid)
            return
        # A9: the From header is trivially forgeable — when the receiving
        # provider's own SPF/DKIM/DMARC check FAILED, drop the mail before
        # it reaches the pipeline. "none" (provider without AR headers)
        # passes through, but never grants owner elevation (security.py).
        # Which provider stamped the verdict shows whether the topmost header is really the own provider's.
        self.channel_log(
            f"Email Plugin: sender verdict {inbound.metadata.get('auth_results')} "
            f"(stamped by {inbound.metadata.get('auth_stamp') or 'nobody'})"
        )
        if inbound.metadata.get("auth_results") == "fail":
            self.channel_log(
                f"Email Plugin: dropped mail from {inbound.sender} — "
                f"provider authentication check failed (SPF/DKIM/DMARC), "
                f"sender is likely spoofed (A9)",
                "warning",
            )
            self._update_checkpoint(uid)
            return
        # Mail-Loop-Schutz (RFC 3834): maschinell erzeugte Post (Autoresponder,
        # Bounces, Listen) nie automatisch beantworten — Checkpoint trotzdem
        # setzen, damit die UID nicht erneut ansteht.
        auto_marker = inbound.metadata.get("auto_response_marker")
        if auto_marker:
            self.channel_log(
                f"Email Plugin: skipped auto-generated mail from {inbound.sender} ({auto_marker})"
            )
            self._update_checkpoint(uid)
            return
        self.channel_log(f"Email Plugin: new mail from {inbound.sender} — {inbound.metadata.get('subject', '?')}")
        from ....lib.message_processor import dispatch_inbound
        await dispatch_inbound(inbound, "Email Plugin")
        self._update_checkpoint(uid)

    def _quarantine_uid(self, imap: imaplib.IMAP4_SSL, uid: bytes) -> None:
        """Flag a poison mail on the server so the user can spot it (E3).

        Uses the standard ``\\Flagged`` marker — visible as a star/flag in
        every mail client. Best-effort: a failing STORE must not itself
        break the loop (the checkpoint advances regardless, so the mail is
        skipped either way)."""
        try:
            imap.uid("STORE", uid, "+FLAGS", r"(\Flagged)")  # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001 — a failing flag must not break the loop
            self.channel_log(
                f"Email Plugin: could not flag quarantined UID {uid.decode()}: {exc}",
                "warning",
            )

    @staticmethod
    def _update_checkpoint(uid: bytes) -> None:
        """Advance checkpoint to this UID — monotonic, never moves backward.

        This is the ONLY place the checkpoint advances during processing:
        each UID is checkpointed AFTER its terminal outcome (dispatched,
        blocked, dropped, or quarantined). A UID whose processing raised
        stays above the checkpoint and is picked up again by the startup
        recovery on the next reconnect (E3 bounded retry).
        """
        last_uid, uidvalidity = _load_checkpoint()
        _save_checkpoint(max(last_uid, int(uid)), uidvalidity)

    # ── Reply ─────────────────────────────────────────────────

    async def send_reply(self, outbound: OutboundMessage, original: InboundMessage) -> None:
        """Send an email reply via SMTP."""
        from .client import send_email

        # build_reply_metadata setzt "subject" immer (ggf. leer) — kein
        # hartcodierter Zweitwert hier.
        subject = outbound.metadata.get("subject", "")
        reply_to_id = outbound.metadata.get("in_reply_to")

        # The session the message belongs to (set by the reply path and by
        # announce_to_channel): send_email registers the outgoing Message-ID
        # for it, so an answer to this mail threads back into that session.
        sid = outbound.metadata["session_id"]

        # Same RFC2047 vector as the subject (build_reply_metadata): a crafted
        # From header can smuggle CR/LF into the decoded sender — send_email
        # rejects that with ValueError and the reply would never go out.
        recipient = outbound.recipient.replace("\r", " ").replace("\n", " ").strip()

        from ....lib.security import resolve_trust_label
        from .media import render_mail
        source = outbound.metadata.get("source", self.name)
        mail = render_mail(outbound.text, sid, source,
                           trust=resolve_trust_label(source, original.sender, original.metadata))
        send_email(
            to=recipient,
            subject=subject,
            body=mail.plain,
            html=mail.html,
            reply_to_id=reply_to_id,
            session_id=sid,
            attachments=[str(path) for path in mail.attachments],
            inline_images=[(cid, str(path)) for cid, path in mail.inline_images],
        )
        from ....lib.debug_bus import debug
        debug(f"📤 Auto-reply sent to {recipient}")

    # ── Context ───────────────────────────────────────────────

    def build_context(self, message: InboundMessage) -> str:
        """Prepare email for LLM with sender/subject context."""
        from ....lib.plugin_base import load_plugin_prompt

        subject = message.metadata.get("subject", "?")
        return load_plugin_prompt(
            __file__, "context/inbound",
            sender=message.sender,
            subject=subject,
            text=message.text,
        )

    # ── Tools (LLM can read/send/search emails) ────────────────

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        """Email tools for LLM function calling."""
        from ....lib.security import DELIVERY_CHANNEL_KEY
        from .tools import get_email_tools, get_readonly_mailbox_tools
        return [
            *get_email_tools(session_id=ctx.session_id, source=ctx.source, lang=ctx.lang, trust=ctx.trust,
                             delivery_channel=ctx.metadata.get(DELIVERY_CHANNEL_KEY, ""), ctx=ctx),
            *get_readonly_mailbox_tools(lang=ctx.lang, session_id=ctx.session_id),
        ]

    def build_reply_metadata(self, message: InboundMessage) -> dict:
        """Build email-specific reply headers (In-Reply-To, References)."""
        subject = message.metadata.get("subject", "")
        # A crafted RFC2047 encoded-word can smuggle CR/LF into the decoded
        # subject; carried verbatim into the reply header it raises in the
        # SMTP flattener and breaks every reply. Strip control chars at the source.
        subject = subject.replace("\r", " ").replace("\n", " ")
        if subject and not subject.lower().startswith("re:"):
            subject = f"Re: {subject}"
        return {
            "subject": subject,
            "in_reply_to": message.metadata.get("message_id", ""),
            "references": message.metadata.get("message_id", ""),
        }


# ── Sender whitelist ──────────────────────────────────────────

def _is_sender_allowed(sender: str) -> bool:
    """Check if an email sender is in the whitelist.

    Whitelist from EMAIL_ALLOWED_SENDERS (via broker):
    - Empty = nobody allowed (safe default)
    - "*" = everyone allowed
    - Comma-separated addresses/domains: "user@mail.de, @family.de"
      - "@domain.de" matches any address at that domain
    """
    from ....lib.credential_broker import broker
    from ....lib.security import extract_sender_email
    whitelist_raw = broker.get("email", "allowed_senders").strip()

    if not whitelist_raw:
        return False

    if whitelist_raw == "*":
        return True

    # Extract the real address from '"Lord Helmchen" <user@mail.de>' via
    # parseaddr — a display name that looks like a whitelisted address must
    # NOT pass the allowlist (see extract_sender_email).
    sender_email = extract_sender_email(sender)

    entries = [e.strip().lower() for e in whitelist_raw.split(",") if e.strip()]
    for entry in entries:
        if entry.startswith("@"):
            # Domain match
            if sender_email.endswith(entry):
                return True
        else:
            # Exact address match
            if sender_email == entry:
                return True

    return False


def _parse_auth_results(msg) -> str:
    """Verdict from the receiving provider's Authentication-Results header about the From address.

    Returns ``"pass"`` / ``"fail"`` / ``"none"`` (A9):

    - Only the TOPMOST Authentication-Results header counts — per RFC 8601
      the local MX prepends its own header, anything below it may have been
      supplied by the sender (an attacker can attach fake AR headers).
    - DMARC binds the verdict to the From-header domain, which is exactly what
      the owner/allowlist checks compare: ``dmarc=pass`` is ``"pass"``,
      ``dmarc=fail`` is ``"fail"`` whatever SPF or DKIM say (an attacker's own
      server passes SPF for its own envelope domain while forging From).
    - Without a DMARC verdict, ``dkim=pass`` or ``spf=pass`` counts only for
      the From domain (or a subdomain of it): ``header.d`` / ``smtp.mailfrom``;
      passes for other domains only are ``"fail"``.
    - ``none``: provider does not stamp AR headers at all — callers must
      not treat this as failure (channel would break on such providers),
      but owner elevation requires an explicit ``pass``.
    """
    headers = msg.get_all("Authentication-Results") or []
    if not headers:
        return "none"
    top = " ".join(str(headers[0]).split()).lower()
    dmarc = re.search(r"\bdmarc=(\w+)", top)
    if dmarc and dmarc.group(1) in ("pass", "fail"):
        return dmarc.group(1)
    from_domain = email.utils.parseaddr(str(msg.get("From", "")))[1].rpartition("@")[2].lower()
    if not from_domain:
        return "fail"
    for method, key in (("dkim", "header.d"), ("spf", "smtp.mailfrom")):
        for result in re.finditer(rf"\b{method}=pass\b([^;]*)", top):
            match = re.search(rf"\b{re.escape(key)}=([^\s;]+)", result.group(1))
            domain = match.group(1).rpartition("@")[2] if match else ""
            if domain == from_domain or domain.endswith(f".{from_domain}"):
                return "pass"
    return "fail"


def _auth_stamp(msg) -> str:
    """Who stamped the topmost Authentication-Results header (its authserv-id), empty without one."""
    headers = msg.get_all("Authentication-Results") or []
    return str(headers[0]).split(";", 1)[0].strip() if headers else ""


# ── IMAP helpers (moved from imap_listener.py) ───────────────


def _connect_imap(host: str, port: int, user: str, password: str) -> tuple[imaplib.IMAP4_SSL, int]:
    """Create a fresh IMAP connection and select INBOX.

    Returns (imap_connection, uidvalidity). Verbindungsaufbau läuft über
    die client._imap_connect-SSOT — hier nur mit längerem Socket-Timeout:
    während IDLE ist der Socket legitim bis _IDLE_TIMEOUT_SECONDS still,
    und ein toter Socket gibt den blockierten to_thread-Worker frei (der
    asyncio-Watchdog kann Threads nur aufgeben, nicht abbrechen).
    """
    from .client import _imap_connect
    imap = _imap_connect(timeout=_IDLE_TIMEOUT_SECONDS + 60)
    imap.select("INBOX")
    # UIDVALIDITY via STATUS command (select()'s data[0] is the message count)
    uidvalidity = 0
    try:
        _, uv_data = imap.status("INBOX", "(UIDVALIDITY)")
        if uv_data and uv_data[0]:
            match = re.search(rb"UIDVALIDITY\s+(\d+)", uv_data[0])
            if match:
                uidvalidity = int(match.group(1))
    except (imaplib.IMAP4.error, OSError) as exc:
        # Nicht still auf 0 fallen: mit uv=0 hält die Recovery einen echten
        # UIDVALIDITY-Wechsel fälschlich für "unverändert" (bzw. umgekehrt).
        log_message(f"Email Plugin: could not determine UIDVALIDITY: {exc}", "warning")
    return imap, uidvalidity


def _get_existing_uids(imap: imaplib.IMAP4_SSL) -> set[bytes]:
    """Get all current message UIDs in INBOX."""
    _, data = imap.uid("SEARCH", None, "ALL")  # type: ignore[arg-type]
    if data[0]:
        return set(data[0].split())
    return set()


def _auto_response_marker(msg: email_lib.message.Message) -> str | None:
    """Grund-String, wenn die Mail maschinell erzeugt/Massenpost ist, sonst None.

    RFC-3834-Loop-Schutz: Auf Autoresponder (Out-of-Office, Bounces,
    Newsletter, Listen) darf AIfred nie automatisch antworten — sonst
    entsteht eine Reply-Endlosschleife zwischen zwei Automaten.
    """
    auto_submitted = str(msg.get("Auto-Submitted", "")).strip().lower()
    if auto_submitted and auto_submitted != "no":
        return f"Auto-Submitted: {auto_submitted}"
    precedence = str(msg.get("Precedence", "")).strip().lower()
    if precedence in ("bulk", "junk", "list"):
        return f"Precedence: {precedence}"
    if msg.get("List-Id"):
        return "List-Id header (mailing list)"
    if msg.get("X-Auto-Response-Suppress"):
        return "X-Auto-Response-Suppress header"
    return None


def _fetch_email_as_inbound(imap: imaplib.IMAP4_SSL, uid: bytes) -> InboundMessage | None:
    """Fetch a single email by UID and convert to InboundMessage."""
    from .client import _decode_header, _decode_sender, _extract_body, _get_attachments
    from ....lib.envelope import InboundMessage
    from ....lib.plugin_base import load_tool_description

    _, msg_data = imap.uid("FETCH", uid, "(RFC822)")  # type: ignore[arg-type]
    if not msg_data or not msg_data[0] or not isinstance(msg_data[0], tuple):
        return None

    msg = email_lib.message_from_bytes(msg_data[0][1])

    sender = _decode_sender(msg.get("From", ""))
    subject = _decode_header(msg.get("Subject", ""))
    body = _extract_body(msg)
    attachments = _get_attachments(msg)
    if attachments:
        note = load_tool_description(__file__, "email_inbound_attachments")
        body = f"{body}\n\n{note.format(msg_id=uid.decode(), names=', '.join(attachments))}"
    message_id = msg.get("Message-ID", "")
    in_reply_to = msg.get("In-Reply-To", "")
    references = msg.get("References", "")

    # Parse date
    date_raw = msg.get("Date", "")
    try:
        timestamp = email_lib.utils.parsedate_to_datetime(date_raw)
    except (ValueError, TypeError):
        timestamp = datetime.now(UTC)

    # Thread-ID: use In-Reply-To or first Reference, or Message-ID
    thread_id = in_reply_to or (references.split()[0] if references else message_id)

    return InboundMessage(
        channel="email",
        channel_id=thread_id,
        sender=sender,
        text=body,
        timestamp=timestamp,
        metadata={
            "subject": subject,
            "message_id": message_id,
            "in_reply_to": in_reply_to,
            "references": references,
            "uid": uid.decode(),
            "auto_response_marker": _auto_response_marker(msg),
            # A9: provider-stamped SPF/DKIM/DMARC verdict — consumed by the
            # allowlist gate (fail → drop) and is_owner (pass required).
            "auth_results": _parse_auth_results(msg),
            "auth_stamp": _auth_stamp(msg),
        },
    )


def _read_idle_response(imap: imaplib.IMAP4_SSL) -> bytes:
    """Blocking read of one IDLE event from the server."""
    while True:
        line = imap.readline()
        if line.startswith(b"+"):
            continue  # Skip IDLE ack ("+ idling")
        return line


def _drain_idle_response(imap: imaplib.IMAP4_SSL, tag: bytes) -> None:
    """Read and discard lines until the tagged IDLE completion response."""
    for _ in range(20):
        line = imap.readline()
        if line.startswith(tag):
            return


# Module-level instance — discovered by registry
EmailChannel_instance = EmailChannel()
