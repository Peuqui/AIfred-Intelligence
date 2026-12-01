"""Wie eine autonome Meldung ihre Bilder in die Chat-Bubble bekommt.

Kern des Vertrags: ``media_gallery`` ist die SSoT, sobald der Aufrufer sie
mitgibt — auch leer. Eine leere Galerie heisst „nichts Neues zu zeigen"
(die Bilanz eines Vorkommnisses hat bereits Gezeigtes herausgefiltert) und
darf nicht auf das Einzelbild zurueckfallen, sonst stuende genau das
wiederholte Bild wieder in der Bubble.
"""

from __future__ import annotations

import pytest

import aifred.lib.message_processor as mp
from aifred.lib.message_builder import image_marker
from aifred.lib.tts_voices import ANNOUNCE_VOICE, Sender

CAMERA = Sender("Kamera", None)    # an alert of a camera: no agent sends it


class _FakeRoutingTable:
    def get_route(self, channel, channel_id):
        return None

    def set_route(self, channel, channel_id, session_id):
        return None


@pytest.fixture()
def recorded(monkeypatch) -> list[list[dict]]:
    """Alle Storage-Seiteneffekte abfangen; liefert die geschriebenen
    chat_history-Listen."""
    written: list[list[dict]] = []

    monkeypatch.setattr(mp, "routing_table", _FakeRoutingTable())
    monkeypatch.setattr(mp, "create_empty_session", lambda *a, **k: None)
    monkeypatch.setattr(mp, "push_hub_notification", lambda *a, **k: None)
    monkeypatch.setattr(
        mp, "update_chat_data",
        lambda session_id, chat_history, **k: written.append(chat_history),
    )
    import aifred.lib.session_storage as ss
    monkeypatch.setattr(ss, "load_session", lambda sid: {"data": {"chat_history": []}})
    return written


def _content(written: list[list[dict]]) -> str:
    assert len(written) == 1
    return str(written[0][-1]["content"])


def test_gallery_images_are_embedded(recorded):
    mp.record_autonomous_turn(
        "vigilantia", "cam/door", "Unbekannte Person erkannt", "Text", sender=CAMERA,
        media_gallery=["/_upload/wide.jpg", "/_upload/face_crops/a.jpg"],
    )
    content = _content(recorded)
    assert "![Unbekannte Person erkannt](/_upload/wide.jpg)" in content
    assert "![Unbekannte Person erkannt](/_upload/face_crops/a.jpg)" in content


def test_empty_gallery_means_no_image_at_all(recorded):
    mp.record_autonomous_turn(
        "vigilantia", "cam/door", "Unbekannte Person erkannt", "Neues Kapitel", sender=CAMERA,
        media_gallery=[],
    )
    assert _content(recorded) == "Neues Kapitel"


@pytest.fixture()
def llm_recorded(monkeypatch) -> list[list[dict]]:
    """Wie ``recorded``, liefert aber die geschriebenen llm_history-Listen."""
    written: list[list[dict]] = []
    monkeypatch.setattr(mp, "routing_table", _FakeRoutingTable())
    monkeypatch.setattr(mp, "create_empty_session", lambda *a, **k: None)
    monkeypatch.setattr(mp, "push_hub_notification", lambda *a, **k: None)
    monkeypatch.setattr(
        mp, "update_chat_data",
        lambda session_id, chat_history, **k: written.append(k["llm_history"]),
    )
    import aifred.lib.session_storage as ss
    monkeypatch.setattr(ss, "load_session", lambda sid: {"data": {
        "chat_history": [], "llm_history": [{"role": "user", "content": "vorher"}],
    }})
    return written


def test_llm_history_gets_text_and_image_urls(llm_recorded):
    """Das Modell sieht die llm_history, nicht die Bubble: ohne diesen
    Eintrag bestritt AIfred, je ein Bild bekommen zu haben (24.09.)."""
    mp.record_autonomous_turn(
        "vigilantia", "cam/door", "Person erkannt", "Hauseingang · 13:44", sender=CAMERA,
        media_gallery=["/_upload/wide.jpg", "/_upload/face_crops/a.jpg"],
    )
    history = llm_recorded[0]
    assert history[0] == {"role": "user", "content": "vorher"}
    entry = history[-1]
    assert entry["role"] == "assistant"
    assert "Hauseingang · 13:44" in entry["content"]
    assert "/_upload/wide.jpg, /_upload/face_crops/a.jpg" in entry["content"]
    # the images as the image marker names them (re-examinable with an image tool)
    assert image_marker(["/_upload/wide.jpg", "/_upload/face_crops/a.jpg"]) in entry["content"]
    assert "![" not in entry["content"]
    assert not entry["content"].startswith("[AIFRED]")


def test_llm_history_without_images_has_no_marker(llm_recorded):
    mp.record_autonomous_turn(
        "vigilantia", "cam/door", "Titel", "Neues Kapitel", sender=CAMERA, media_gallery=[],
    )
    content = llm_recorded[0][-1]["content"]
    assert "Neues Kapitel" in content
    assert "vigilantia_analyze" not in content


def test_an_open_page_gets_the_alert_bubble_at_once(recorded, monkeypatch):
    """24.11.2026: an autonomous bubble reached an open page only on a reload. It is published as message_added,
    marked as no end of a turn (a running answer in the same session goes on)."""
    from aifred.lib import session_events

    published: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(session_events, "publish", lambda sid, kind, data: published.append((sid, kind, data)))
    ref = mp.record_autonomous_turn("vigilantia", "cam-1", "Kamera", "Bewegung im Hof", sender=CAMERA)
    assert [(sid, kind) for sid, kind, _ in published] == [(ref.session_id, "message_added")]
    data = published[0][2]
    assert data["ends_turn"] is False and data["entry"]["content"] == "Bewegung im Hof"


def test_the_bubble_keeps_whose_voice_reads_it(recorded):
    """The browser reads a channel's bubble again with its sender's voice, not by its ``agent`` (the channel): a camera's
    alert with the announcement voice, an agent's announcement with that agent's (30.11.2026: both read as AIfred)."""
    mp.record_autonomous_turn("vigilantia", "cam-1", "Kamera", "Bewegung im Hof", sender=CAMERA)
    mp.record_autonomous_turn("freeecho2", "Küche", "HAL", "Essen ist fertig", sender=Sender("HAL", "hal"))
    camera, hal = (written[-1] for written in recorded)
    assert (camera["agent"], camera["voice"]) == ("vigilantia", ANNOUNCE_VOICE)
    assert (hal["agent"], hal["voice"]) == ("freeecho2", "hal")


def test_the_crops_share_one_paragraph_the_frames_get_one_each(recorded):
    """The face crops (a folder its plugin marks as thumbnails, ``UploadFolder.thumbnails``) flow side by side; the
    content is the one before 5c-2a, when the core knew the crops' URL by name."""
    mp.record_autonomous_turn(
        "vigilantia", "cam/door", "Person", "Text", sender=CAMERA,
        media_gallery=["/_upload/wide.jpg", "/_upload/face_crops/a.jpg", "/_upload/zoom.jpg", "/_upload/face_crops/b.jpg"],
    )
    assert _content(recorded) == (
        "Text\n\n![Person](/_upload/wide.jpg)\n\n![Person](/_upload/zoom.jpg)"
        "\n\n![Person](/_upload/face_crops/a.jpg) ![Person](/_upload/face_crops/b.jpg)"
    )


def test_the_thumbnails_of_any_plugin_share_one_paragraph(recorded, monkeypatch, tmp_path):
    from aifred.lib import plugin_registry
    from aifred.lib.upload_files import UploadFolder

    class _Bringing:
        name = "thing"
        upload_folders = [UploadFolder("/_upload/thing", tmp_path, "thing_files", True, thumbnails=True)]

    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off", lambda: [_Bringing()])
    mp.record_autonomous_turn(
        "x", "y", "Bild", "Text", sender=CAMERA,
        media_gallery=["/_upload/thing/a.jpg", "/_upload/wide.jpg", "/_upload/thing/b.jpg"],
    )
    assert _content(recorded) == "Text\n\n![Bild](/_upload/wide.jpg)\n\n![Bild](/_upload/thing/a.jpg) ![Bild](/_upload/thing/b.jpg)"
