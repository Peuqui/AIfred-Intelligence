"""The security decisions of every channel, before and after the channels reported them themselves (Paket 3, „Sicherheit
je Kanal“): owner yes/no (trust label), tier, rate limit and the recipient of an autonomous send. Every expectation
below was read off the old code (``security._is_owner`` with a branch per channel, ``DEFAULT_TIER_BY_SOURCE``,
``config.SECURITY_RATE_LIMITS``, ``message_processor._resolve_channel_recipient`` with ``email_out`` and its table of
allowlist keys) and the file passes on that code unchanged: it uses only what both have. Peuqui: the behaviour stays
exactly the same."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from aifred.lib import config, security
from aifred.lib import message_processor as mp

CHANNEL_PLUGINS = Path(__file__).resolve().parent.parent / "aifred" / "plugins" / "channels"

ALLOWLISTS = {
    "EMAIL_ALLOWED_SENDERS": "owner@mail.de, friend@mail.de",
    "TELEGRAM_ALLOWED_USERS": "111, 222",
    "DISCORD_ALLOWED_USERS": "111, 222",
    "DISCORD_CHANNEL_IDS": "900, 901",
}
DEVICE = "authenticated_device"     # what a puck's message carries when it signed in with the token

# (channel, sender, metadata) → (tier, trust label), with the allowlists above and no tier set by the user.
DECISIONS: list[tuple[str, str, dict[str, Any], int, str]] = [
    ("browser", "anyone", {}, 4, "external"),
    ("scheduler", "Job", {}, 0, "owner"),
    ("scheduler", "Job", {"max_tier": 3}, 3, "owner"),
    ("webhook", "HA", {}, 0, "owner"),
    ("webhook", "HA", {"max_tier": 2}, 2, "owner"),
    ("unknown_channel", "x", {}, 1, "external"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "pass"}, 2, "owner"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "fail"}, 1, "external"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "none"}, 1, "external"),
    ("email", '"Owner" <owner@mail.de>', {}, 1, "external"),
    ("email", "OWNER@mail.de", {"auth_results": "pass"}, 2, "owner"),
    ("email", '"Friend" <friend@mail.de>', {"auth_results": "pass"}, 1, "external"),
    ("email", '"owner@mail.de" <attacker@evil.com>', {"auth_results": "pass"}, 1, "external"),
    ("email", "a@x.de, owner@mail.de", {"auth_results": "pass"}, 1, "external"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "pass", "max_tier": 4}, 2, "owner"),
    ("telegram", "OwnerName", {"user_id": 111}, 2, "owner"),
    ("telegram", "OwnerName", {"user_id": "111"}, 2, "owner"),
    ("telegram", "111", {"user_id": 222}, 1, "external"),
    ("telegram", "111", {}, 1, "external"),
    ("discord", "SomeUser", {"author_id": "111"}, 2, "owner"),
    ("discord", "SomeUser", {"author_id": 111}, 2, "owner"),
    ("discord", "111", {"author_id": "222"}, 1, "external"),
    ("discord", "111", {}, 1, "external"),
    ("ai_connect", "Mini:AIfred", {}, 0, "external"),
    ("ai_connect", "Mini:AIfred", {"user_id": 111, "author_id": "111", "auth_results": "pass", DEVICE: True}, 0, "external"),
    ("freeecho2", "wohnzimmer", {DEVICE: True}, 2, "owner"),
    ("freeecho2", "wohnzimmer", {DEVICE: False}, 1, "external"),
    ("freeecho2", "wohnzimmer", {DEVICE: "true"}, 1, "external"),
    ("freeecho2", "wohnzimmer", {"room": "wohnzimmer"}, 1, "external"),
]

# The same messages with tiers the user set in the Plugin Manager: the owner still gets at least OWNER_TIER.
CONFIGURED_TIERS = {"email": 3, "freeecho2": 0, "ai_connect": 2, "telegram": 1, "webhook": 2, "browser": 1,
                    "unknown_channel": 0}
CONFIGURED: list[tuple[str, str, dict[str, Any], int, str]] = [
    ("browser", "anyone", {}, 1, "external"),
    ("scheduler", "Job", {}, 0, "owner"),
    ("scheduler", "Job", {"max_tier": 3}, 3, "owner"),
    ("webhook", "HA", {}, 2, "owner"),
    ("webhook", "HA", {"max_tier": 2}, 2, "owner"),
    ("unknown_channel", "x", {}, 0, "external"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "pass"}, 3, "owner"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "fail"}, 3, "external"),
    ("email", '"Friend" <friend@mail.de>', {"auth_results": "pass"}, 3, "external"),
    ("telegram", "OwnerName", {"user_id": 111}, 2, "owner"),
    ("telegram", "111", {"user_id": 222}, 1, "external"),
    ("discord", "SomeUser", {"author_id": "111"}, 2, "owner"),
    ("discord", "111", {"author_id": "222"}, 1, "external"),
    ("ai_connect", "Mini:AIfred", {"user_id": 111, "author_id": "111", "auth_results": "pass", DEVICE: True}, 2, "external"),
    ("freeecho2", "wohnzimmer", {DEVICE: True}, 2, "owner"),
    ("freeecho2", "wohnzimmer", {DEVICE: False}, 0, "external"),
]

# Domain entry as the owner (first entry "@family.de").
DOMAIN: list[tuple[str, str, dict[str, Any], int, str]] = [
    ("email", "kid@family.de", {"auth_results": "pass"}, 2, "owner"),
    ("email", "kid@evil-family.de", {"auth_results": "pass"}, 1, "external"),
    ("email", "kid@family.de", {"auth_results": "fail"}, 1, "external"),
]

# An empty list and a bare "*" name no owner.
NO_OWNER_LISTED = [
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "pass"}),
    ("telegram", "OwnerName", {"user_id": 111}),
    ("discord", "SomeUser", {"author_id": "111"}),
]

# Tool calls per window before the limit refuses one; 0 = never refused within the probe.
LIMITS = {"browser": 0, "scheduler": 0, "cron": 20, "webhook": 3, "email": 5, "telegram": 10, "discord": 10,
          "ai_connect": 10, "freeecho2": 0, "unknown_channel": 0}

MAPPING = {
    "Peuqui": {"email": ["peuqui@mail.de"], "email_out": ["out@mail.de"], "telegram": [555], "discord": ["777"],
               "freeecho2": ["wohnzimmer"], "ai_connect": ["Mini:X"]},
    "Gast": {"telegram": "666", "email": "gast@mail.de"},
}
# (channel, recipient named) → recipient of an autonomous send, without and with user_mapping.json.
WITHOUT_MAPPING = {
    ("email", ""): "owner@mail.de", ("email", "raw-id"): "raw-id",
    ("telegram", ""): "111", ("telegram", "raw-id"): "raw-id",
    ("discord", ""): "900", ("discord", "raw-id"): "raw-id",
    ("ai_connect", ""): "", ("ai_connect", "raw-id"): "raw-id",
    ("freeecho2", ""): "", ("freeecho2", "raw-id"): "raw-id",
}
WITH_MAPPING: dict[tuple[str, str], object] = {
    ("email", ""): "out@mail.de", ("email", "peuqui"): "out@mail.de", ("email", "GAST"): "gast@mail.de",
    ("email", "raw-id"): "raw-id",
    ("telegram", ""): 555, ("telegram", "peuqui"): 555, ("telegram", "GAST"): "666", ("telegram", "raw-id"): "raw-id",
    ("discord", ""): "777", ("discord", "peuqui"): "777", ("discord", "GAST"): "GAST", ("discord", "raw-id"): "raw-id",
    ("ai_connect", ""): "Mini:X", ("ai_connect", "peuqui"): "Mini:X", ("ai_connect", "GAST"): "GAST",
    ("ai_connect", "raw-id"): "raw-id",
    ("freeecho2", ""): "wohnzimmer", ("freeecho2", "peuqui"): "wohnzimmer", ("freeecho2", "GAST"): "GAST",
    ("freeecho2", "raw-id"): "raw-id",
}
# The first entry of the list when nobody is named and the mapping knows nobody (raw list → recipient).
LIST_HEAD = {"": "", "*": "", " * ": "*", " , 5": "", "7,8": "7"}


def _channel_names() -> set[str]:
    return {path.name.removesuffix("_channel") for path in CHANNEL_PLUGINS.glob("*_channel") if path.is_dir()}


@pytest.fixture
def allowlists(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in ALLOWLISTS.items():
        monkeypatch.setenv(key, value)


def _with_tiers(monkeypatch: pytest.MonkeyPatch, tiers: dict[str, int]) -> None:
    monkeypatch.setattr("aifred.lib.settings.load_settings", lambda: {"channel_security_tiers": tiers})


def test_the_table_covers_every_channel_plugin() -> None:
    covered = {row[0] for row in DECISIONS}
    assert _channel_names() <= covered
    assert _channel_names() <= set(LIMITS)
    assert _channel_names() <= {channel for channel, _ in WITH_MAPPING}


@pytest.mark.usefixtures("allowlists")
@pytest.mark.parametrize(("channel", "sender", "metadata", "tier", "trust"), DECISIONS)
def test_tier_and_owner(monkeypatch: pytest.MonkeyPatch, channel: str, sender: str, metadata: dict, tier: int,
                        trust: str) -> None:
    _with_tiers(monkeypatch, {})
    assert security.resolve_tier_for_sender(channel, sender, metadata) == tier
    assert security.resolve_trust_label(channel, sender, metadata) == trust


@pytest.mark.usefixtures("allowlists")
@pytest.mark.parametrize(("channel", "sender", "metadata", "tier", "trust"), CONFIGURED)
def test_tier_and_owner_with_tiers_set_by_the_user(monkeypatch: pytest.MonkeyPatch, channel: str, sender: str,
                                                   metadata: dict, tier: int, trust: str) -> None:
    _with_tiers(monkeypatch, CONFIGURED_TIERS)
    assert security.resolve_tier_for_sender(channel, sender, metadata) == tier
    assert security.resolve_trust_label(channel, sender, metadata) == trust


@pytest.mark.parametrize(("channel", "sender", "metadata", "tier", "trust"), DOMAIN)
def test_a_domain_as_the_owner(monkeypatch: pytest.MonkeyPatch, channel: str, sender: str, metadata: dict, tier: int,
                               trust: str) -> None:
    monkeypatch.setenv("EMAIL_ALLOWED_SENDERS", "@family.de, x@y.de")
    _with_tiers(monkeypatch, {})
    assert security.resolve_tier_for_sender(channel, sender, metadata) == tier
    assert security.resolve_trust_label(channel, sender, metadata) == trust


@pytest.mark.parametrize("listed", ["", "*"])
@pytest.mark.parametrize(("channel", "sender", "metadata"), NO_OWNER_LISTED)
def test_no_owner_without_a_list(monkeypatch: pytest.MonkeyPatch, listed: str, channel: str, sender: str,
                                 metadata: dict) -> None:
    for key in ("EMAIL_ALLOWED_SENDERS", "TELEGRAM_ALLOWED_USERS", "DISCORD_ALLOWED_USERS"):
        monkeypatch.setenv(key, listed)
    _with_tiers(monkeypatch, {})
    assert security.resolve_tier_for_sender(channel, sender, metadata) == security.TIER_COMMUNICATE
    assert security.resolve_trust_label(channel, sender, metadata) == "external"


@pytest.mark.parametrize(("source", "limit"), sorted(LIMITS.items()))
def test_rate_limit(monkeypatch: pytest.MonkeyPatch, source: str, limit: int) -> None:
    for key in [key for key in os.environ if key.startswith("SECURITY_RATE_LIMIT_")]:
        monkeypatch.delenv(key)
    tracker = security._RateTracker()
    allowed = 0
    while allowed < 60 and tracker.record_and_check(source, 1000.0 + allowed * 0.1):
        allowed += 1
    assert (0 if allowed == 60 else allowed) == limit


@pytest.mark.usefixtures("allowlists")
@pytest.mark.parametrize(("channel", "named"), sorted(WITHOUT_MAPPING))
def test_recipient_without_a_mapping(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, channel: str,
                                     named: str) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert mp._resolve_channel_recipient(channel, named) == WITHOUT_MAPPING[(channel, named)]


@pytest.mark.usefixtures("allowlists")
@pytest.mark.parametrize(("channel", "named"), sorted(WITH_MAPPING))
def test_recipient_from_the_mapping(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, channel: str,
                                    named: str) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "user_mapping.json").write_text(json.dumps(MAPPING), encoding="utf-8")
    assert mp._resolve_channel_recipient(channel, named) == WITH_MAPPING[(channel, named)]


@pytest.mark.usefixtures("allowlists")
def test_mail_goes_to_the_address_the_user_writes_from_without_email_out(monkeypatch: pytest.MonkeyPatch,
                                                                         tmp_path: Path) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "user_mapping.json").write_text(json.dumps({"Gast": {"email": "gast@mail.de"}}), encoding="utf-8")
    assert mp._resolve_channel_recipient("email", "") == "gast@mail.de"


@pytest.mark.parametrize(("raw", "recipient"), sorted(LIST_HEAD.items()))
def test_recipient_from_the_head_of_the_list(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, raw: str,
                                             recipient: str) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("TELEGRAM_ALLOWED_USERS", raw)
    assert mp._resolve_channel_recipient("telegram", "") == recipient
