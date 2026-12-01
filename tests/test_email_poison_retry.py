"""Tests für die E3-Bounded-Retry-/Quarantäne-Logik im E-Mail-Listener.

Kontrakt (SECURITY_FINDINGS.md E3):
- Wirft die Verarbeitung einer UID, wird sie erneut versucht (re-raise →
  äußere Schleife reconnected mit ~30 s Backoff), Fehlerzähler +1.
- Nach EMAIL_MAX_PROCESS_ATTEMPTS Fehlversuchen: Mail wird server-seitig
  geflaggt (\\Flagged) UND der Checkpoint vorgerückt (skip), damit die
  Queue nicht ewig blockiert.
- Ein erfolgreicher Durchlauf setzt den Zähler zurück.
"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import pytest

import aifred.plugins.channels.email_channel as ec
from aifred.plugins.channels.email_channel import EmailChannel


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _clear_failures():
    ec._uid_failures.clear()
    yield
    ec._uid_failures.clear()


def _channel(monkeypatch):
    ch = EmailChannel()
    for method in ("channel_log", "_update_checkpoint", "_quarantine_uid"):
        monkeypatch.setattr(ch, method, MagicMock())
    return ch


def _patch_once(side_effect):
    """Patch _process_uid_once mit gegebenem side_effect."""
    return patch.object(EmailChannel, "_process_uid_once", side_effect=side_effect)


class TestBoundedRetry:
    def test_success_clears_counter(self, monkeypatch):
        ch = _channel(monkeypatch)
        ec._uid_failures["7"] = 2  # vorherige Fehlversuche
        async def ok(self, imap, uid):
            return None
        with patch.object(EmailChannel, "_process_uid_once", ok):
            run(ch._process_uid(MagicMock(), b"7"))
        assert "7" not in ec._uid_failures
        ch._quarantine_uid.assert_not_called()

    def test_transient_failure_reraises_and_counts(self, monkeypatch):
        ch = _channel(monkeypatch)
        async def boom(self, imap, uid):
            raise RuntimeError("LLM backend down")
        with patch.object(EmailChannel, "_process_uid_once", boom), pytest.raises(RuntimeError):
            run(ch._process_uid(MagicMock(), b"7"))
        # Erster Fehlversuch: zählt, KEIN skip/quarantine
        assert ec._uid_failures["7"] == 1
        ch._quarantine_uid.assert_not_called()
        ch._update_checkpoint.assert_not_called()

    def test_quarantine_after_max_attempts(self, monkeypatch):
        ch = _channel(monkeypatch)
        imap = MagicMock()
        async def boom(self, imap, uid):
            raise ValueError("poison")
        with patch(
            "aifred.plugins.channels.email_channel.config.EMAIL_MAX_PROCESS_ATTEMPTS", 5
        ), patch.object(EmailChannel, "_process_uid_once", boom):
            # Versuche 1–4: re-raise
            for expected in range(1, 5):
                with pytest.raises(ValueError):
                    run(ch._process_uid(imap, b"7"))
                assert ec._uid_failures["7"] == expected
            # Versuch 5: quarantäne + skip, KEIN re-raise
            run(ch._process_uid(imap, b"7"))
        ch._quarantine_uid.assert_called_once_with(imap, b"7")
        ch._update_checkpoint.assert_called_once_with(b"7")
        assert "7" not in ec._uid_failures  # Zähler nach Skip zurückgesetzt

    def test_quarantine_uses_flagged_flag(self, monkeypatch):
        # _quarantine_uid setzt \\Flagged via UID STORE (best effort).
        ch = EmailChannel()
        monkeypatch.setattr(ch, "channel_log", MagicMock())
        imap = MagicMock()
        ch._quarantine_uid(imap, b"42")
        imap.uid.assert_called_once()
        args = imap.uid.call_args.args
        assert args[0] == "STORE" and args[1] == b"42"
        assert args[2] == "+FLAGS" and "Flagged" in args[3]

    def test_quarantine_store_error_is_swallowed(self, monkeypatch):
        # Ein fehlschlagender STORE darf die Schleife nicht crashen.
        ch = EmailChannel()
        channel_log = MagicMock()
        monkeypatch.setattr(ch, "channel_log", channel_log)
        imap = MagicMock()
        imap.uid.side_effect = OSError("STORE failed")
        ch._quarantine_uid(imap, b"42")  # darf NICHT werfen
        channel_log.assert_called()


class TestSystemFault:
    def test_a_settings_file_that_cannot_be_read_counts_against_no_mail(self, monkeypatch, tmp_path):
        from aifred.lib import settings

        ch = _channel(monkeypatch)
        monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
        settings.SETTINGS_FILE.write_text("{ kaputt", encoding="utf-8")
        imap = MagicMock()
        processed: list[bytes] = []

        async def once(self, imap, uid):
            settings.load_settings()   # what security.resolve_tier_for_sender does for a mail
            processed.append(uid)

        with patch("aifred.plugins.channels.email_channel.config.EMAIL_MAX_PROCESS_ATTEMPTS", 2), \
                patch.object(EmailChannel, "_process_uid_once", once):
            for _ in range(5):   # more rounds than attempts a mail has
                with pytest.raises(settings.SettingsFileError):
                    run(ch._process_uid(imap, b"7"))
            assert ec._uid_failures == {}
            ch._quarantine_uid.assert_not_called()
            ch._update_checkpoint.assert_not_called()
            settings.SETTINGS_FILE.write_text("{}", encoding="utf-8")   # repaired
            run(ch._process_uid(imap, b"7"))
        assert processed == [b"7"]
