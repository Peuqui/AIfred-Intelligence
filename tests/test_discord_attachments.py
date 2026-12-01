"""A Discord reply carries one file: the first picture among the message's attachments (``OutboundMessage.attachments``,
5c-2c). A film is never attached there: it can be over Discord's upload limit and would cost the text (before 5c-2c the
alert bus handed Discord only the subject's still picture, never the burst's films)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import aifred.plugins.channels.discord_channel as dc
from aifred.lib.envelope import Attachment, InboundMessage, OutboundMessage


def _reply(monkeypatch: pytest.MonkeyPatch, attachments: list[Attachment]) -> list[str | None]:
    attached: list[str | None] = []

    async def deliver(channel, text: str, media: str | None) -> list[int]:
        attached.append(media)
        return [1]

    client = SimpleNamespace(get_channel=lambda channel_id: SimpleNamespace(name="alarm"))
    monkeypatch.setattr(dc, "_discord_client", client)
    monkeypatch.setattr(dc.DiscordChannel_instance, "_deliver", deliver)
    monkeypatch.setattr("aifred.lib.routing_table.routing_table.register_sent_messages", lambda *args: None)
    outbound = OutboundMessage(channel="discord", channel_id="42", recipient="42", text="Hauseingang",
                               attachments=attachments, metadata={"session_id": None})
    original = InboundMessage(channel="discord", channel_id="42", sender="system", text="", timestamp=datetime.now())
    asyncio.run(dc.DiscordChannel_instance.send_reply(outbound, original))
    return attached


def _file(folder: Path, name: str) -> str:
    path = folder / name
    path.write_bytes(b"x")
    return str(path)


def test_the_first_picture_is_attached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zoom, wide = _file(tmp_path, "zoom.jpg"), _file(tmp_path, "wide.jpg")
    assert _reply(monkeypatch, [Attachment(zoom, "Zoom"), Attachment(wide, "Weitwinkel")]) == [zoom]


def test_a_film_is_never_attached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    film, picture = _file(tmp_path, "c_wide.mp4"), _file(tmp_path, "crop.jpg")
    assert _reply(monkeypatch, [Attachment(film, "Weitwinkel")]) == [None]
    assert _reply(monkeypatch, [Attachment(film, "Weitwinkel"), Attachment(picture, "crop")]) == [picture]


def test_without_attachments_only_text(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _reply(monkeypatch, []) == [None]
