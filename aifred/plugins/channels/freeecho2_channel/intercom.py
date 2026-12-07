"""Durchsagen zwischen den Pucks (Wake-Agent ``intercom``), ohne Sprachmodell.

Der Nutzer spricht „Hallo Durchsage, an Küche, das Essen ist fertig“: die ersten Wörter nennen das Ziel (ein
Raum, „alle“ oder „Antwort“), die Aufnahme selbst, seine eigene Stimme, wird im Zielraum wie eine Ansage
abgespielt (Alarm-Queue: sie wartet auf eine laufende Antwort oder Musik). Der Text der Spracherkennung dient nur
dazu, das Ziel zu finden und die Durchsage im Chat „Durchsagen“ zu dokumentieren; dieser Chat ist KEINE Sitzung
eines Raums, seine Einträge stehen in keinem Modellverlauf.

Ein Raum eines anderen Kanals (eine Tür, ``other_rooms``) ist als Ziel nur mit seinem Namen zu erreichen: „alle“ geht an
die Pucks und nie dorthin. Er wird nicht auf Erreichbarkeit geprobt (die Probe gilt Pucks), die Kernschnittstellen
(``message_processor``) sprechen oder spielen dort, und was dort nicht ankommt, gilt als nicht erreicht.
"""

from __future__ import annotations

import asyncio
import wave
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from ....lib.name_matching import name_similarity, squash
from ....lib.plugin_base import plugin_text
from ....lib.read_mark import BubbleRef
from ....lib.tts_voices import Sender
from ._shared import (
    PLUGIN_DIR,
    _known_rooms,
    _last_intercom_caller,
    intercom_reply_window_seconds,
    notification_tone_enabled,
)
from .alert_queue import enqueue_alert

# Der Agentenname, den der Puck beim Wake-Wort meldet (am Puck eingestellt, z. B. „Hallo Durchsage“ = intercom).
INTERCOM_AGENT = "intercom"
# Kanal-Kennung des Chats „Durchsagen“ (eigene Liste-Zeile mit Emoji und Namen: ein Nebenkanal des Plugins,
# FreeEchoChannel.side_channels) und sein Routing-Schlüssel: ein einziger Chat für alle Räume.
INTERCOM_CHANNEL = "intercom"
INTERCOM_EMOJI = "📣"
INTERCOM_LABEL_KEY = "channel_label_intercom"
INTERCOM_ROUTE_KEY = "rooms"
# Wie viele Wörter der Name eines Raums höchstens hat („Buero Puck 2“).
MAX_NAME_WORDS = 3


class Target(Enum):
    ROOM = "room"
    ALL = "all"
    REPLY = "reply"


@dataclass(frozen=True)
class Address:
    """Wohin eine Durchsage gesprochen wurde. ``target`` ist None, wenn kein Ziel erkannt wurde; ``heard`` sind
    dann das erste Wort, sonst die Wörter, die als Ziel galten. ``room``: der Raum bei ``Target.ROOM``.
    ``message``: der Text nach dem Ziel (ohne Ziel: der ganze Text)."""

    target: Target | None
    room: str | None
    heard: str
    message: str


def parse_address(text: str, rooms: list[str], language: str, threshold: float) -> Address:
    """Das Ziel am Anfang des erkannten Textes finden: ein führendes Füllwort („an“) wird übergangen, dann zählen
    die ersten ein bis drei Wörter als Name. Räume, „alle“ und „Antwort“ konkurrieren nach Buchstaben und Klang
    (``name_similarity``); den besten Treffer ab ``threshold`` nimmt es, bei Gleichstand das kürzere Ziel."""
    words = text.split()
    fillers = {squash(word) for word in plugin_text(PLUGIN_DIR, "intercom_filler_words", language).split(",")}
    if words and squash(words[0]) in fillers:
        words = words[1:]
    candidates: list[tuple[str, Target, str | None]] = [
        (plugin_text(PLUGIN_DIR, "intercom_word_all", language), Target.ALL, None),
        (plugin_text(PLUGIN_DIR, "intercom_word_reply", language), Target.REPLY, None),
        *((room, Target.ROOM, room) for room in rooms),
    ]
    best_score, best, best_count = 0.0, None, 0
    for count in range(1, min(MAX_NAME_WORDS, len(words)) + 1):
        spoken = " ".join(words[:count])
        for name, target, room in candidates:
            score = name_similarity(spoken, count, name)
            if score > best_score:
                best_score, best, best_count = score, (target, room), count
    if best is None or best_score < threshold:
        return Address(None, None, words[0] if words else "", " ".join(words))
    target, room = best
    return Address(
        target, room, " ".join(words[:best_count]), " ".join(words[best_count:]).strip(" ,:;-"),
    )


def recipients_for(address: Address, caller: str, now: float) -> list[str]:
    """Die Räume, an die die Durchsage geht, ob ihr Puck gerade verbunden ist oder nicht (das entscheidet danach
    die Erreichbarkeitsprobe); leer, wenn es keinen gibt. Nie der Absender selbst. „alle“: jeder bekannte Raum.
    „Antwort“ geht an den Raum, der dem Absender zuletzt eine Durchsage geschickt hat, wenn das nicht länger her
    ist als das Antwortfenster."""
    if address.target is Target.ALL:
        return [room for room in sorted(_known_rooms) if room != caller]
    if address.target is Target.ROOM:
        return [address.room] if address.room else []
    last = _last_intercom_caller.get(caller)
    if last is None:
        return []
    last_caller, sent_at = last
    if now - sent_at > intercom_reply_window_seconds():
        return []
    return [last_caller]


def remember_callers(caller: str, rooms: list[str], now: float) -> None:
    """Jeder Zielraum merkt sich den Absender, damit „Antwort“ dorthin zurückgeht."""
    for room in rooms:
        _last_intercom_caller[room] = (caller, now)


def other_rooms(own_rooms: set[str]) -> dict[str, str]:
    """Die Räume anderer Kanäle, in denen eine Aufnahme laufen kann, als Raum → Kanal. Ein Name, den schon ein Raum
    der Pucks trägt (``own_rooms``, auch der des Absenders), gehört dem Puck; heißen zwei fremde Räume gleich,
    gewinnt der Kanal, der zuerst kommt (Reihenfolge der Kern-Liste: nach Kanalname)."""
    from ....lib.message_processor import recording_rooms_of_other_channels

    rooms: dict[str, str] = {}
    for channel, room in recording_rooms_of_other_channels("freeecho2"):
        if room not in own_rooms:
            rooms.setdefault(room, channel)
    return rooms


def trim_to_speech(wav_path: str, speech: tuple[float, float], label: str) -> None:
    """Die WAV-Datei in place auf die Sprache zuschneiden: von ``Beginn - Vorlauf`` bis ``Ende + Nachlauf``
    (config.py), begrenzt auf die Dateigrenzen. Davor liegen das „Ping“ des Pucks und Stille, dahinter Stille."""
    from ....lib.logging_utils import log_message
    from .config import (
        FREEECHO2_INTERCOM_SPEECH_LEAD_S,
        FREEECHO2_INTERCOM_SPEECH_TRAIL_S,
    )

    start, end = speech
    with wave.open(wav_path, "rb") as source:
        params = source.getparams()
        rate = source.getframerate()
        first = max(0, round((start - FREEECHO2_INTERCOM_SPEECH_LEAD_S) * rate))
        last = min(source.getnframes(), round((end + FREEECHO2_INTERCOM_SPEECH_TRAIL_S) * rate))
        source.setpos(first)
        frames = source.readframes(last - first)
    with wave.open(wav_path, "wb") as target:
        target.setparams(params)  # the frame count in the header is fixed up on close
        target.writeframes(frames)
    log_message(f"[{label}] intercom recording trimmed {params.nframes / rate:.1f}s → {(last - first) / rate:.1f}s")


def intercom_sender() -> Sender:
    """Wer spricht, wenn die Durchsage selbst etwas sagt (Rückmeldung an den Absender, Durchsage mit der Stimme
    „Ansagen“): kein Agent, im Chat steht der Name des Chats „Durchsagen“."""
    from ....lib.message_processor import channel_display_label

    return Sender(channel_display_label(INTERCOM_CHANNEL), None)


async def speak_in_rooms(
    rooms: list[str], caller: str, message: str, language: str, bubble: BubbleRef, other: Mapping[str, str],
) -> list[str]:
    """Die Durchsage als Text in den Räumen sprechen lassen, mit der Stimme „Ansagen“: wie jede Ansage in einen
    Raum (Art notification, Beginn- und Ende-Ton laut Plugin-Einstellung, Alarm-Queue des Raums, die auf eine
    laufende Antwort oder Musik wartet). Gibt die Räume zurück, in denen die Zustellung nicht scheiterte; dass dort
    auch Ton ankam, weiß es nicht: ``send_reply`` meldet einen Ausfall der Sprachausgabe nur im Log.

    ``other``: Raum → Kanal der Räume anderer Kanäle (``other_rooms``). Dort steht nur die Nachricht, ohne den Raum
    des Absenders: wer draußen an der Tür steht, soll nicht hören, aus welchem Zimmer des Hauses gesprochen wird.

    ``bubble``: der Eintrag im Chat „Durchsagen“. Jeder Raum liest den Text für sich; nur die erste Zustellung, die
    nicht scheitert, trägt die Blase, damit das Gesprochene genau einmal an ihr landet
    (``speech_synthesis.keep_spoken_audio``), die übrigen Räume sprechen ohne Blase."""
    from ....lib.message_processor import announce_to_channel

    spoken = plugin_text(PLUGIN_DIR, "intercom_spoken", language, room=caller, message=message)
    metadata = {"audio_type": "notification", "proactive": True}
    reached: list[str] = []
    for room in rooms:
        keeps = not reached
        channel = other.get(room)
        if await announce_to_channel(
            channel or "freeecho2", room, message if channel else spoken, sender=intercom_sender(), metadata=metadata,
            session_id=bubble.session_id if keeps else None, bubble=bubble.timestamp if keeps else None,
        ):
            reached.append(room)
    return reached


async def play_in_rooms(rooms: list[str], wav_path: str, label: str) -> None:
    """Die Aufnahme in den Räumen abspielen: als Ansage mit Beginn- und Ende-Ton laut Plugin-Einstellung, über
    die Alarm-Queue des Raums (sie wartet auf eine laufende Antwort oder Musik). Die Aufnahme des Pucks
    (16 kHz) wird dafür wie jede Sprachausgabe auf das PCM der Pucks (48 kHz) gebracht. Raises, wenn das
    scheitert: eine Durchsage, die nicht läuft, darf nicht als gesendet gelten."""
    from ....lib.speech_synthesis import convert_to_pcm

    pcm = await convert_to_pcm(wav_path, label)
    if not pcm:
        raise RuntimeError(f"[{label}] conversion of the recording failed")
    for room in rooms:
        await enqueue_alert(
            room, "notification", pcm,
            start_tone=notification_tone_enabled("start"), end_tone=notification_tone_enabled("end"),
        )


async def play_in_other_rooms(
    rooms: list[str], other: Mapping[str, str], wav_path: str, label: str, reply_to: tuple[str, str],
) -> list[str]:
    """Die Aufnahme in Räumen anderer Kanäle abspielen (``other``: Raum → Kanal, ``other_rooms``), jeder Raum für
    sich: scheitert einer (Kamera nicht erreichbar, Raum inzwischen weg, Kanal aus), steht der Grund mit Traceback im
    Log und der Raum fehlt in der Rückgabe; die übrigen laufen weiter. ``reply_to`` ist Kanal und Raum des Absenders:
    Ein Kanal, der nach der Durchsage zuhört (etwa die Tür), gibt seine Antwort dorthin zurück (``play_recording_in_room``).
    Gibt die Räume zurück, in denen sie lief."""
    from ....lib.logging_utils import log_exception
    from ....lib.message_processor import play_recording_in_room

    reached: list[str] = []
    for room in rooms:
        try:
            await play_recording_in_room(other[room], room, wav_path, label, reply_to=reply_to)
        except Exception as error:  # noqa: BLE001 — Grenze je Raum: ein Raum, der nicht spielt, gilt als nicht erreicht
            log_exception(f"[{label}] intercom recording not played in {other[room]} room {room}", error)
        else:
            reached.append(room)
    return reached


def open_intercom_session(session_id: str) -> None:
    """Den Chat „Durchsagen“ anlegen und routen (einer für alle Räume); er heißt wie sein Kanal, damit die Liste
    ihn mit 📣 und diesem Namen zeigt."""
    from ....lib.config import MESSAGE_HUB_OWNER
    from ....lib.message_processor import channel_display_label
    from ....lib.routing_table import routing_table
    from ....lib.session_storage import create_empty_session

    create_empty_session(
        session_id, owner=MESSAGE_HUB_OWNER, channel=INTERCOM_CHANNEL, title=channel_display_label(INTERCOM_CHANNEL),
    )
    routing_table.set_route(INTERCOM_CHANNEL, INTERCOM_ROUTE_KEY, session_id)


def record_intercom_message(
    session_id: str, caller: str, target_label: str, message: str, voice: str | None,
) -> BubbleRef:
    """Die Durchsage als Eintrag im Chat „Durchsagen“: „<Absender> → <Ziel>“ und der Text; ihr Ton kommt danach an
    den Eintrag (die Aufnahme: ``keep_recording``, die gesprochene Fassung: ``speak_in_rooms``). ``voice``: die Stimme
    der gesprochenen Fassung (``intercom_sender().voice``), None für die Aufnahme mit der eigenen Stimme. Nur
    Chat-Verlauf: das Modell sieht sie nie, in keiner Sitzung."""
    from ....lib.envelope import InboundMessage
    from ....lib.message_processor import save_inbound_to_session

    inbound = InboundMessage(
        channel=INTERCOM_CHANNEL, channel_id=caller, sender=f"{caller} → {target_label}", text=message,
        timestamp=datetime.now(),
    )
    # Von jemand anderem als dem Nutzer gezeigt (links): nur dort steht der Knopf zum Nachhören.
    return BubbleRef(session_id, save_inbound_to_session(session_id, inbound, from_user=False, voice=voice))


async def keep_recording(bubble: BubbleRef, wav_path: str, label: str) -> None:
    """Die Aufnahme an den Eintrag der Durchsage, zum Nachhören (Modus ``recording``)."""
    from ....lib.audio_processing import store_tts_audio
    from ....lib.logging_utils import log_message
    from ....lib.reply_speech import put_on_bubble

    url = await asyncio.to_thread(
        store_tts_audio, Path(wav_path).read_bytes(), "audio/wav", INTERCOM_CHANNEL, INTERCOM_CHANNEL,
    )
    if not await put_on_bubble(bubble.session_id, bubble.timestamp, [url], [], ""):
        log_message(f"[{label}] intercom recording not kept on bubble {bubble.timestamp}", "warning")
