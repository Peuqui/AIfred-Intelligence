"""The security decisions of every channel, before and after the channels reported them themselves (Paket 3, „Sicherheit
je Kanal“): owner yes/no (trust label), tier, rate limit (also set in .env), the recipient of an autonomous send, the
tier the Plugin Manager shows and the webhook's cap. Every expectation below was read off the old code
(``security._is_owner`` with a branch per channel, ``DEFAULT_TIER_BY_SOURCE``, ``config.SECURITY_RATE_LIMITS``,
``message_processor._resolve_channel_recipient`` with ``email_out`` and its table of allowlist keys) and the file
passes on that code unchanged: it uses only what both have. Peuqui: the behaviour stays exactly the same; the one
deviation is named at ``LIMITS_FROM_ENV``."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from aifred.lib import config, security
from aifred.lib import message_processor as mp

REPO = Path(__file__).resolve().parent.parent
CHANNEL_PLUGINS = REPO / "aifred" / "plugins" / "channels"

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
    ("scheduler", "Job", {"max_tier": "3"}, 3, "owner"),
    ("scheduler", "Job", {"max_tier": "x"}, 0, "owner"),       # unreadable: the default of the source
    ("webhook", "HA", {"max_tier": None}, 0, "owner"),
    ("unknown_channel", "x", {}, 1, "external"),
    ("unknown_channel", "x", {"max_tier": 4, "user_id": 111, "auth_results": "pass", DEVICE: True}, 1, "external"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "pass"}, 2, "owner"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "fail"}, 1, "external"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "none"}, 1, "external"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "PASS"}, 1, "external"),
    ("email", "owner@mail.de.evil.com", {"auth_results": "pass"}, 1, "external"),
    ("email", "owner@mail.de", {"auth_results": "pass", "user_id": 111, DEVICE: True}, 2, "owner"),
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
    ("telegram", "OwnerName", {"user_id": " 111"}, 1, "external"),
    ("telegram", "OwnerName", {"author_id": 111}, 1, "external"),
    ("telegram", "OwnerName", {"user_id": None}, 1, "external"),
    ("discord", "SomeUser", {"author_id": "111"}, 2, "owner"),
    ("discord", "SomeUser", {"author_id": 111}, 2, "owner"),
    ("discord", "111", {"author_id": "222"}, 1, "external"),
    ("discord", "111", {}, 1, "external"),
    ("discord", "SomeUser", {"user_id": 111}, 1, "external"),
    ("discord", "SomeUser", {"author_id": None}, 1, "external"),
    ("ai_connect", "Mini:AIfred", {}, 0, "external"),
    ("ai_connect", "Mini:AIfred", {"user_id": 111, "author_id": "111", "auth_results": "pass", DEVICE: True}, 0, "external"),
    ("freeecho2", "wohnzimmer", {DEVICE: True}, 2, "owner"),
    ("freeecho2", "wohnzimmer", {DEVICE: False}, 1, "external"),
    ("freeecho2", "wohnzimmer", {DEVICE: "true"}, 1, "external"),
    ("freeecho2", "wohnzimmer", {"room": "wohnzimmer"}, 1, "external"),
    ("freeecho2", "wohnzimmer", {DEVICE: 1}, 1, "external"),
    ("freeecho2", "wohnzimmer", {DEVICE: True, "max_tier": 4}, 2, "owner"),
    ("portal", "Portal", {}, 1, "external"),
    ("portal", "Portal", {DEVICE: True, "user_id": 111, "author_id": "111"}, 1, "external"),
]

# The same messages with tiers the user set in the Plugin Manager: the owner still gets at least OWNER_TIER.
CONFIGURED_TIERS: dict[str, Any] = {"email": 3, "freeecho2": 0, "ai_connect": 2, "telegram": 1, "webhook": 2,
                                    "browser": 1, "unknown_channel": 0, "scheduler": 2, "discord": "3"}
CONFIGURED: list[tuple[str, str, dict[str, Any], int, str]] = [
    ("browser", "anyone", {}, 1, "external"),
    ("scheduler", "Job", {}, 2, "owner"),
    ("scheduler", "Job", {"max_tier": 3}, 3, "owner"),
    ("webhook", "HA", {}, 2, "owner"),
    ("webhook", "HA", {"max_tier": 2}, 2, "owner"),
    ("unknown_channel", "x", {}, 0, "external"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "pass"}, 3, "owner"),
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "fail"}, 3, "external"),
    ("email", '"Friend" <friend@mail.de>', {"auth_results": "pass"}, 3, "external"),
    ("telegram", "OwnerName", {"user_id": 111}, 2, "owner"),
    ("telegram", "111", {"user_id": 222}, 1, "external"),
    ("discord", "SomeUser", {"author_id": "111"}, 3, "owner"),
    ("discord", "111", {"author_id": "222"}, 3, "external"),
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

# How the list is written: case and blanks around the entries (env key, list, channel, sender, metadata, trust).
LIST_SPELLING: list[tuple[str, str, str, str, dict[str, Any], str]] = [
    ("EMAIL_ALLOWED_SENDERS", "  OWNER@Mail.de , x@y.de", "email", "owner@mail.de", {"auth_results": "pass"}, "owner"),
    ("EMAIL_ALLOWED_SENDERS", "x@y.de, owner@mail.de", "email", "owner@mail.de", {"auth_results": "pass"}, "external"),
    ("EMAIL_ALLOWED_SENDERS", "@Family.DE", "email", "Kid@family.de", {"auth_results": "pass"}, "owner"),
    ("EMAIL_ALLOWED_SENDERS", "@family.de", "email", "kid@sub.family.de", {"auth_results": "pass"}, "external"),
    ("EMAIL_ALLOWED_SENDERS", "family.de", "email", "kid@family.de", {"auth_results": "pass"}, "external"),
    ("EMAIL_ALLOWED_SENDERS", "*, owner@mail.de", "email", "owner@mail.de", {"auth_results": "pass"}, "external"),
    ("TELEGRAM_ALLOWED_USERS", " 111 ,222", "telegram", "x", {"user_id": 111}, "owner"),
    ("TELEGRAM_ALLOWED_USERS", " * ", "telegram", "x", {"user_id": "*"}, "external"),
    ("TELEGRAM_ALLOWED_USERS", "*,111", "telegram", "x", {"user_id": 111}, "external"),
    ("TELEGRAM_ALLOWED_USERS", "222, 111", "telegram", "x", {"user_id": 111}, "external"),
    ("DISCORD_ALLOWED_USERS", " 111 ", "discord", "x", {"author_id": 111}, "owner"),
    ("DISCORD_ALLOWED_USERS", "", "discord", "x", {"author_id": ""}, "external"),
    ("DISCORD_CHANNEL_IDS", "111", "discord", "x", {"author_id": "111"}, "external"),    # watched channels: no owner
]

# An empty list and a bare "*" name no owner.
NO_OWNER_LISTED = [
    ("email", '"Owner" <owner@mail.de>', {"auth_results": "pass"}),
    ("telegram", "OwnerName", {"user_id": 111}),
    ("discord", "SomeUser", {"author_id": "111"}),
]

# Tool calls per window before the limit refuses one; 0 = never refused within the probe.
LIMITS = {"browser": 0, "scheduler": 0, "cron": 20, "webhook": 3, "email": 5, "telegram": 10, "discord": 10,
          "ai_connect": 10, "freeecho2": 0, "portal": 0, "unknown_channel": 0}
# The same with SECURITY_RATE_LIMIT_<SOURCE>=2 for every source in .env when the service starts. The old code read it
# for its table only (browser, cron, webhook, email, discord, telegram, ai_connect); a source outside stays unlimited.
# Not here: freeecho2. The old table had no row for it, so the old code ignored SECURITY_RATE_LIMIT_FREEECHO2; now the
# channel's limit is overridable like every other channel's (a deviation that only an .env key nobody had can show).
LIMITS_FROM_ENV = {"browser": 2, "scheduler": 0, "cron": 2, "webhook": 2, "email": 2, "telegram": 2, "discord": 2,
                   "ai_connect": 2, "unknown_channel": 0}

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
    ("portal", ""): "", ("portal", "raw-id"): "raw-id",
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
    # The door is a room, not a user: user_mapping.json has no address for it, a name stays as it is.
    ("portal", ""): "", ("portal", "peuqui"): "peuqui", ("portal", "GAST"): "GAST", ("portal", "raw-id"): "raw-id",
}
# Mappings that hold no or several users for a channel (mapping, channel, recipient named → recipient).
MAPPING_SHAPES: list[tuple[dict[str, Any], str, str, object]] = [
    ({"A": {"telegram": [1]}, "B": {"discord": ["5"]}}, "discord", "", "5"),
    ({"A": {"telegram": [1]}, "B": {"discord": ["5"]}}, "email", "", "owner@mail.de"),
    ({"A": {"telegram": [1]}, "B": {"discord": ["5"]}}, "telegram", "", 1),
    ({"A": {"telegram": []}, "B": {"telegram": ["9"]}}, "telegram", "", "9"),
    ({"A": {"telegram": []}, "B": {"telegram": ["9"]}}, "telegram", "a", "a"),
    ({"A": {"telegram": 123}}, "telegram", "", "123"),
    ({"A": {"email": ["in@x.de"], "email_out": []}}, "email", "", "in@x.de"),
    ({"A": {"email_out": "o@x.de"}}, "email", "a", "o@x.de"),
    ({"A": {"email_out": ["o@x.de"]}}, "telegram", "", "111"),
    ({"A": {"other": ["1"]}}, "discord", "", "900"),
    ({}, "telegram", "", "111"),
]
# The first entry of the list when nobody is named and the mapping knows nobody (raw list → recipient).
LIST_HEAD = {"": "", "*": "", " * ": "*", " , 5": "", "7,8": "7"}
LIST_KEYS = {"telegram": "TELEGRAM_ALLOWED_USERS", "email": "EMAIL_ALLOWED_SENDERS", "discord": "DISCORD_CHANNEL_IDS"}
# The tier the Plugin Manager shows for each channel when the user set none, and with one set.
SHOWN_TIERS = {"ai_connect": 0, "discord": 1, "email": 1, "freeecho2": 1, "portal": 1, "telegram": 1}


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


@pytest.mark.parametrize(("key", "listed", "channel", "sender", "metadata", "trust"), LIST_SPELLING)
def test_how_the_list_is_written(monkeypatch: pytest.MonkeyPatch, key: str, listed: str, channel: str, sender: str,
                                 metadata: dict, trust: str) -> None:
    for name in ("EMAIL_ALLOWED_SENDERS", "TELEGRAM_ALLOWED_USERS", "DISCORD_ALLOWED_USERS", "DISCORD_CHANNEL_IDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(key, listed)
    _with_tiers(monkeypatch, {})
    assert security.resolve_trust_label(channel, sender, metadata) == trust
    tier = security.OWNER_TIER if trust == "owner" else security.TIER_COMMUNICATE
    assert security.resolve_tier_for_sender(channel, sender, metadata) == tier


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


_PROBE_LIMITS = """
import json, sys
from aifred.lib import security
limits = {}
for source in sys.argv[1:]:
    tracker = security._RateTracker()
    allowed = 0
    while allowed < 60 and tracker.record_and_check(source, 1000.0 + allowed * 0.1):
        allowed += 1
    limits[source] = 0 if allowed == 60 else allowed
print(json.dumps(limits))
"""


def test_rate_limit_set_in_env_at_start() -> None:
    """.env is read when the service starts (load_dotenv on import): a fresh interpreter with the keys set."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("SECURITY_RATE_LIMIT_")}
    env |= {f"SECURITY_RATE_LIMIT_{source.upper()}": "2" for source in LIMITS_FROM_ENV}
    env["AIFRED_CLI_MODE"] = "1"    # no lines in the debug log file
    probe = subprocess.run([sys.executable, "-c", _PROBE_LIMITS, *LIMITS_FROM_ENV], cwd=REPO, env=env,
                           capture_output=True, text=True, timeout=120, check=True)
    assert json.loads(probe.stdout.strip().splitlines()[-1]) == LIMITS_FROM_ENV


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


@pytest.mark.usefixtures("allowlists")
@pytest.mark.parametrize(("mapping", "channel", "named", "recipient"), MAPPING_SHAPES)
def test_recipient_from_mappings_of_other_shapes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mapping: dict,
                                                 channel: str, named: str, recipient: object) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "user_mapping.json").write_text(json.dumps(mapping), encoding="utf-8")
    assert mp._resolve_channel_recipient(channel, named) == recipient


@pytest.mark.usefixtures("allowlists")
def test_an_unreadable_mapping_counts_as_none(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "user_mapping.json").write_text("{not json", encoding="utf-8")
    assert mp._resolve_channel_recipient("email", "") == "owner@mail.de"
    assert mp._resolve_channel_recipient("telegram", "peuqui") == "peuqui"


@pytest.mark.parametrize("channel", sorted(LIST_KEYS))
@pytest.mark.parametrize(("raw", "recipient"), sorted(LIST_HEAD.items()))
def test_recipient_from_the_head_of_the_list(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, channel: str, raw: str,
                                             recipient: str) -> None:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv(LIST_KEYS[channel], raw)
    assert mp._resolve_channel_recipient(channel, "") == recipient


@pytest.mark.parametrize("configured", [{}, {"email": 3, "ai_connect": 2}])
def test_the_tier_the_plugin_manager_shows(monkeypatch: pytest.MonkeyPatch, configured: dict[str, int]) -> None:
    from aifred.lib import plugin_admin

    _with_tiers(monkeypatch, configured)
    shown = {row.name: row.tier for row in plugin_admin.channels("de")}
    assert shown == SHOWN_TIERS | configured


def test_a_webhook_is_capped_at_its_tier(monkeypatch: pytest.MonkeyPatch) -> None:
    """/api/agent/trigger: whatever tier the caller asks for, the run gets at most the webhook's (0)."""
    from fastapi import BackgroundTasks

    from aifred.lib import auth, routing_table, session_storage
    from aifred.lib.api import agents

    seen: list[dict] = []

    async def capture(message: Any) -> None:
        seen.append(message.metadata)

    monkeypatch.setattr(auth, "require_service_token", lambda service, token: None)
    monkeypatch.setattr(session_storage, "create_empty_session", lambda session_id, owner: True)
    monkeypatch.setattr(routing_table.routing_table, "set_route", lambda channel, key, session_id: None)
    monkeypatch.setattr(mp, "process_inbound", capture)
    tasks = BackgroundTasks()
    request = agents.AgentTriggerRequest(sender="HA", message="x", token="t", max_tier=4)
    asyncio.run(agents.trigger_agent(request, tasks))
    asyncio.run(tasks())
    assert [metadata["max_tier"] for metadata in seen] == [0]
