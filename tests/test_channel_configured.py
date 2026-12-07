"""Eingerichtet heißt: die nötigen Zugangsdaten sind gesetzt (Entscheidung Peuqui 07.12.2026). Einen eigenen
``<KANAL>_ENABLED``-Merker gibt es nicht mehr; ein- und ausgeschaltet wird allein über den Hauptschalter ``monitor``."""

import pytest

from aifred.plugins.channels.ai_connect_channel import AIConnectChannel
from aifred.plugins.channels.discord_channel import DiscordChannel
from aifred.plugins.channels.email_channel import EmailChannel
from aifred.plugins.channels.telegram_channel import TelegramChannel

NO_MARKER_KEYS = ("DISCORD_ENABLED", "TELEGRAM_ENABLED", "EMAIL_ENABLED", "AI_CONNECT_ENABLED")

CHANNELS = [
    pytest.param(DiscordChannel, {"DISCORD_BOT_TOKEN": "bot-token"}, id="discord"),
    pytest.param(TelegramChannel, {"TELEGRAM_BOT_TOKEN": "123:ABC"}, id="telegram"),
    pytest.param(
        EmailChannel,
        {"EMAIL_IMAP_HOST": "imap.own.test", "EMAIL_USER": "aifred@own.test", "EMAIL_PASSWORD": "own-secret"},
        id="email",
    ),
    pytest.param(
        AIConnectChannel,
        {"AI_CONNECT_BRIDGE_HOST": "127.0.0.1", "AI_CONNECT_BRIDGE_TOKEN": "bridge-token", "AI_CONNECT_PEER_NAME": "AIfred"},
        id="ai_connect",
    ),
]


@pytest.mark.parametrize(("channel_class", "credentials"), CHANNELS)
def test_credentials_alone_make_a_channel_configured(
    channel_class: type, credentials: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in NO_MARKER_KEYS:
        monkeypatch.delenv(key, raising=False)
    for key, value in credentials.items():
        monkeypatch.setenv(key, value)
    assert channel_class().is_configured() is True


@pytest.mark.parametrize(("channel_class", "credentials"), CHANNELS)
def test_a_missing_credential_keeps_a_channel_unconfigured(
    channel_class: type, credentials: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in NO_MARKER_KEYS:
        monkeypatch.delenv(key, raising=False)
    for key in credentials:
        monkeypatch.delenv(key, raising=False)
    for key, value in list(credentials.items())[1:]:
        monkeypatch.setenv(key, value)
    assert channel_class().is_configured() is False
