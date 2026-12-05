"""Each channel reports its own security rules through hooks on BaseChannel; the core only asks (Paket 3, „Sicherheit
je Kanal“): ``default_tier``, ``default_rate_limit``, ``is_owner``, ``recipient_from_mapping``, ``fallback_recipient``.
A channel the core has never heard of gets exactly what it reports."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aifred.lib import config, plugin_registry, security
from aifred.lib import message_processor as mp
from aifred.lib.plugin_base import BaseChannel
from aifred.lib.security import OWNER_TIER, TIER_COMMUNICATE, TIER_READONLY, TIER_WRITE_SYSTEM
from aifred.plugins.channels.ai_connect_channel import AIConnectChannel
from aifred.plugins.channels.discord_channel import DiscordChannel
from aifred.plugins.channels.email_channel import EmailChannel
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel
from aifred.plugins.channels.freeecho2_channel._shared import AUTHENTICATED_DEVICE_KEY
from aifred.plugins.channels.portal_channel import PortalChannel
from aifred.plugins.channels.telegram_channel import TelegramChannel

# What each channel reports: (class, default tier, default rate limit).
REPORTED = [
    (AIConnectChannel, TIER_READONLY, 10),
    (DiscordChannel, TIER_COMMUNICATE, 10),
    (EmailChannel, TIER_COMMUNICATE, 5),
    (FreeEchoChannel, TIER_COMMUNICATE, 0),
    (PortalChannel, TIER_COMMUNICATE, 0),
    (TelegramChannel, TIER_COMMUNICATE, 10),
]


class _HouseChannel:
    """A channel the core has never heard of, as the core sees it: only the hooks."""

    name = "house"
    default_tier = TIER_WRITE_SYSTEM
    default_rate_limit = 2

    def is_owner(self, sender: str, metadata: dict) -> bool:
        return metadata.get("key") == "house-key"

    def recipient_from_mapping(self, entry: dict) -> str:
        return str(entry.get("house_door", ""))

    def fallback_recipient(self) -> str:
        return "front-door"


@pytest.fixture
def house(monkeypatch: pytest.MonkeyPatch) -> _HouseChannel:
    channel = _HouseChannel()
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: channel if name == "house" else None)
    return channel


def test_every_channel_plugin_is_in_the_table() -> None:
    assert {cls().name for cls, _, _ in REPORTED} == set(plugin_registry.all_channels())


@pytest.mark.parametrize(("cls", "tier", "limit"), REPORTED)
def test_each_channel_reports_its_tier_and_limit(cls: type[BaseChannel], tier: int, limit: int) -> None:
    channel = cls()
    assert channel.default_tier == tier
    assert channel.default_rate_limit == limit
    assert security.default_tier(channel.name) == tier
    assert security.rate_limit(channel.name) == limit


def test_the_core_keeps_its_own_sources() -> None:
    assert security.DEFAULT_TIER_BY_CORE_SOURCE == {
        "browser": security.TIER_ADMIN, "scheduler": TIER_READONLY, "webhook": TIER_READONLY,
    }
    assert set(config.SECURITY_RATE_LIMIT_DEFAULTS) == {"browser", "cron", "webhook"}


def test_a_new_channel_gets_what_it_reports(house: _HouseChannel) -> None:
    assert security.default_tier("house") == TIER_WRITE_SYSTEM
    assert security.resolve_tier_for_sender("house", "guest", {}) == TIER_WRITE_SYSTEM
    assert security.resolve_tier_for_sender("house", "me", {"key": "house-key"}) == max(TIER_WRITE_SYSTEM, OWNER_TIER)
    assert security.resolve_trust_label("house", "me", {"key": "house-key"}) == "owner"
    assert security.resolve_trust_label("house", "guest", {"key": "forged"}) == "external"
    assert security.rate_limit("house") == 2


def test_the_rate_limit_of_a_new_channel_holds(house: _HouseChannel) -> None:
    tracker = security._RateTracker()
    assert tracker.record_and_check("house", 1000.0) is True
    assert tracker.record_and_check("house", 1000.1) is True
    assert tracker.record_and_check("house", 1000.2) is False


def test_env_overrides_a_channels_limit_under_the_generic_name(house: _HouseChannel,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECURITY_RATE_LIMIT_HOUSE", "7")
    assert security.rate_limit("house") == 7
    monkeypatch.setenv("SECURITY_RATE_LIMIT_EMAIL", "9")
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: EmailChannel() if name == "email" else None)
    assert security.rate_limit("email") == 9


def test_env_overrides_a_core_sources_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECURITY_RATE_LIMIT_WEBHOOK", "8")
    assert security.rate_limit("webhook") == 8


def test_a_source_that_is_neither_core_nor_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: None)
    monkeypatch.setenv("SECURITY_RATE_LIMIT_NOWHERE", "4")
    assert security.default_tier("nowhere") == TIER_COMMUNICATE
    assert security.rate_limit("nowhere") == 0
    assert security.resolve_trust_label("nowhere", "x", {"key": "house-key"}) == "external"


def test_the_core_asks_the_channel_for_recipients(house: _HouseChannel, monkeypatch: pytest.MonkeyPatch,
                                                  tmp_path: Path) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert mp._resolve_channel_recipient("house", "") == "front-door"
    (tmp_path / "user_mapping.json").write_text(json.dumps({"Peuqui": {"house_door": "back-door"}}), encoding="utf-8")
    assert mp._resolve_channel_recipient("house", "") == "back-door"
    assert mp._resolve_channel_recipient("house", "peuqui") == "back-door"
    assert mp._resolve_channel_recipient("house", "window") == "window"


def test_a_channel_that_is_not_there_has_no_recipient(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: None)
    assert mp._resolve_channel_recipient("gone", "someone") == ""


def test_the_defaults_of_a_channel_that_reports_nothing() -> None:
    """AI-Connect keeps BaseChannel's owner check and recipients: nobody is the owner, the mapping's first id under
    the channel's name, no fallback."""
    assert BaseChannel.default_tier == TIER_COMMUNICATE
    assert BaseChannel.default_rate_limit == 0
    channel = AIConnectChannel()
    assert type(channel).is_owner is BaseChannel.is_owner
    assert type(channel).recipient_from_mapping is BaseChannel.recipient_from_mapping
    assert type(channel).fallback_recipient is BaseChannel.fallback_recipient
    assert channel.is_owner("anyone", {AUTHENTICATED_DEVICE_KEY: True, "user_id": 1}) is False
    assert channel.fallback_recipient() == ""
    assert channel.recipient_from_mapping({"ai_connect": ["a", "b"]}) == "a"
    assert channel.recipient_from_mapping({"ai_connect": "solo"}) == "solo"
    assert channel.recipient_from_mapping({"other": ["a"]}) == ""


def test_mail_prefers_email_out() -> None:
    channel = EmailChannel()
    assert channel.recipient_from_mapping({"email": ["in@x.de"], "email_out": ["out@x.de"]}) == "out@x.de"
    assert channel.recipient_from_mapping({"email": ["in@x.de"], "email_out": "solo@x.de"}) == "solo@x.de"
    assert channel.recipient_from_mapping({"email": ["in@x.de"], "email_out": []}) == "in@x.de"
    assert TelegramChannel().recipient_from_mapping({"telegram": ["1"], "email_out": ["out@x.de"]}) == "1"


def test_each_channel_names_its_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMAIL_ALLOWED_SENDERS", "owner@mail.de, b@mail.de")
    monkeypatch.setenv("TELEGRAM_ALLOWED_USERS", "111, 222")
    monkeypatch.setenv("DISCORD_ALLOWED_USERS", "333")
    monkeypatch.setenv("DISCORD_CHANNEL_IDS", "900, 901")
    assert EmailChannel().fallback_recipient() == "owner@mail.de"
    assert TelegramChannel().fallback_recipient() == "111"
    assert DiscordChannel().fallback_recipient() == "900"     # the channel the bot watches, not a user
    assert AIConnectChannel().fallback_recipient() == ""
    assert FreeEchoChannel().fallback_recipient() == ""


def test_each_channel_checks_its_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMAIL_ALLOWED_SENDERS", "owner@mail.de")
    monkeypatch.setenv("TELEGRAM_ALLOWED_USERS", "111")
    monkeypatch.setenv("DISCORD_ALLOWED_USERS", "111")
    assert EmailChannel().is_owner("owner@mail.de", {"auth_results": "pass"}) is True
    assert EmailChannel().is_owner("owner@mail.de", {"auth_results": "none"}) is False
    assert TelegramChannel().is_owner("x", {"user_id": 111}) is True
    assert TelegramChannel().is_owner("111", {}) is False
    assert DiscordChannel().is_owner("x", {"author_id": "111"}) is True
    assert DiscordChannel().is_owner("111", {"user_id": 111}) is False
    assert FreeEchoChannel().is_owner("wohnzimmer", {AUTHENTICATED_DEVICE_KEY: True}) is True
    assert FreeEchoChannel().is_owner("wohnzimmer", {AUTHENTICATED_DEVICE_KEY: 1}) is False
    assert AIConnectChannel().is_owner("Mini:AIfred", {"user_id": 111, AUTHENTICATED_DEVICE_KEY: True}) is False


def test_a_channel_says_itself_whether_its_senders_are_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    """``security.senders_verified``: the core decides for its own source (the browser), a channel for itself
    (``BaseChannel.verified_senders``); a source that is neither is not verified. Until 5c-2a a plugin kept a list of
    channel names for it."""
    from types import SimpleNamespace

    channels = {"closed": SimpleNamespace(verified_senders=True), "open": SimpleNamespace(verified_senders=False)}
    monkeypatch.setattr(plugin_registry, "get_channel", channels.get)
    assert [security.senders_verified(source) for source in ("browser", "closed", "open", "scheduler", "webhook", "nobody")] == [
        True, True, False, False, False, False]


@pytest.mark.parametrize(("cls", "verified"), [
    (AIConnectChannel, False), (DiscordChannel, True), (EmailChannel, False), (FreeEchoChannel, True), (TelegramChannel, True),
])
def test_each_channel_reports_whether_its_senders_are_verified(cls: type[BaseChannel], verified: bool) -> None:
    assert cls.verified_senders is verified
