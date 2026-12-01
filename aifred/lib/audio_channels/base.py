"""AudioOutputChannel protocol — abstrakte Schnittstelle für Audio-Senken.

Jede konkrete Senke (die Lautsprecher eines Kanals, die eigenen Senken eines Tool-Plugins, das Medien abspielt, …)
erfüllt dieses Protocol. Wer abspielt, wählt zur Aufrufzeit die Senke anhand der ``target_id``-Präfix-Konvention
(``<senke>:<ziel>``, z. B. ``<kanal>:<raum>`` für die Senke, die ein Kanal-Plugin meldet: ``BaseChannel.audio_output``).
Was gespielt wird, ist ein ``ResolvedSource``: Datei oder Stream, einer der ``ALLOWED_EXTENSIONS``.

Das Protocol dehnt sich bewusst nicht auf den Lebenszyklus eines Geräts aus
(Mikrofon stumm, Bereitschaft) und nicht auf seine Flusskontrolle — das gehört
in das Kanal-Plugin selbst, nicht in die Audio-Senken-Abstraktion.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from ..plugin_base import PluginContext

# Audio extensions mpv reliably plays: what a track may be (every sink decodes them) and what the loudness index
# measures.
ALLOWED_EXTENSIONS = {
    ".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus", ".aac", ".mp4", ".webm",
}


@dataclass
class ResolvedSource:
    """A track as a sink gets it to play: where it is and the key its position is kept under."""

    uri: str            # Path or URL for mpv loadfile
    state_key: str      # Stable key for the position (label/relpath, or label)
    is_stream: bool     # True for HTTP streams (no resume sense)
    label: str          # Source label
    item: str           # Item path within source ("" for streams)
    # Sink-Hint für Output-Channels: "music" (default), "speech" (Hörbücher,
    # Podcasts, TTS), oder "alarm" (Wecker). Eine Senke mit eigenem Gerät kann
    # es dorthin weitergeben (z.B. für das VU-Muster: Stereo-VU bei music,
    # Voice-VU bei speech).
    audio_type: str = "music"


@dataclass(frozen=True)
class AudioFormat:
    """Format-Anforderung eines Output-Channels.

    ``None`` für Felder die der Channel egal sind. mpv default akzeptiert
    z.B. alles → leeres ``AudioFormat()``. Ein Gerät mit festem Format verlangt ein
    konkretes → z.B. ``AudioFormat(48000, 1, "s16le")``.
    """

    sample_rate: int | None = None
    channels: int | None = None
    sample_format: str | None = None


@dataclass(frozen=True)
class TargetInfo:
    """Beschreibt ein konkretes, gerade verfügbares Output-Target."""

    id: str        # "local", "browser:abc123", "<channel>:wohnzimmer"
    label: str     # User-facing Name in audio_targets()
    ready: bool    # True = Hardware/Connection erreichbar


@runtime_checkable
class AudioOutputChannel(Protocol):
    """Eine Senke für Audio-Streams.

    Ein Kanal-Plugin meldet seine als ``audio_output`` (der Kern fragt sie mit ``audio_channels.channel_sinks()``
    ab); ein Tool-Plugin, das abspielt, bringt seine eigenen mit.
    """

    name: str                       # the sink's prefix of its targets, e.g. the name of a channel plugin
    required_format: AudioFormat    # was die Senke an Eingabe erwartet

    def can_handle(self, target_id: str) -> bool:
        """True wenn dieser Channel die ``target_id`` bedienen kann.

        Konvention: Präfix-Match auf ``self.name`` (``"<kanal>:..."``); eine Senke mit nur einem Ziel matcht exakt.
        """
        ...

    def target_for(self, ctx: PluginContext) -> str | None:
        """Das Ziel, das diese Senke für eine Anfrage ist (z. B. der Raum, aus dem die Nachricht eines Kanals kam,
        oder die Sitzung eines Browser-Tabs); None, wenn die Anfrage nicht von ihr kommt. Wer abspielt, nimmt das erste
        Ziel, das eine Senke meldet, und kennt so keinen Kanal beim Namen."""
        ...

    def running_targets(self) -> list[str]:
        """Die Ziele, auf denen gerade der Player spielt (ohne Kontext einer Anfrage): ``stop_player`` beendet dort."""
        ...

    async def stop_player(self, target_id: str, ctx: PluginContext | None = None) -> bool:
        """Beende nur die Wiedergabe des Players (Musik, Hörbuch, Stream, Ordner-Warteschlange); Sprachausgabe
        am Target läuft weiter. ``stop`` bleibt der Stopp-Befehl für alles."""
        ...

    def list_targets(self, ctx: PluginContext) -> list[TargetInfo]:
        """Live-Discovery konkreter Targets.

        Wer abspielt, zeigt sie dem Modell oder der Oberfläche. Darf I/O machen (Browser-Sessions auflisten,
        verbundene Geräte prüfen etc.) sollte aber schnell sein.
        """
        ...

    async def play(
        self,
        src: ResolvedSource,
        target_id: str,
        start_pos_sec: float | None,
        ctx: PluginContext,
    ) -> dict[str, Any]:
        """Spielt ``src`` am gewünschten Target ab.

        ``start_pos_sec=None`` heißt „natürlicher Start" (0 für Files,
        irrelevant für Streams). Die Channel-Implementierung macht alle
        nötigen Format-Konversionen + State-Updates intern.

        Rückgabe: dict mit mindestens ``{"success": bool, "target": str}``
        plus senkenspezifische Felder (``uri``, ``audio_url`` …); wer abspielt, gibt es dem Modell als Tool-Ergebnis.
        """
        ...

    async def pause(self, target_id: str, ctx: PluginContext | None = None) -> bool:
        """Pausiere den Stream am Target. False wenn nichts läuft.

        ``ctx`` braucht eine Senke, die ihr Ziel aus der Anfrage ableitet (die Sitzung eines Browser-Tabs);
        die anderen ignorieren ihn.
        """
        ...

    async def resume(self, target_id: str, ctx: PluginContext | None = None) -> bool:
        """Setze einen pausierten Stream am Target fort. False wenn nichts pausiert."""
        ...

    async def stop(self, target_id: str, ctx: PluginContext | None = None) -> bool:
        """Stoppe den Stream am Target. Position wird gespeichert.

        ``stop()`` ist immer sicher — auch wenn nichts läuft, gibt es
        einfach False zurück und macht nichts. Niemals raisen.
        """
        ...

    async def seek(
        self,
        target_id: str,
        position_sec: float,
        relative: bool = False,
        ctx: PluginContext | None = None,
    ) -> bool:
        """Springe zur Position. ``relative=True`` heißt skip ±N Sekunden."""
        ...

    async def set_speed(
        self, target_id: str, factor: float, ctx: PluginContext | None = None
    ) -> bool:
        """Playback-Speed 0.25–4.0×. Channel kann das ignorieren wenn er
        keine Server-seitige Speed-Kontrolle hat."""
        ...

    async def play_queue(
        self,
        items: list[dict[str, str]],
        target_id: str,
        ctx: PluginContext,
        audio_type: str = "music",
        shuffle: bool = False,
    ) -> dict[str, Any]:
        """Sequentielles Playback einer Item-Liste.

        ``items``: ``[{"state_key": ..., "uri": ...}, ...]`` in gewünschter
        Reihenfolge. Mit ``shuffle=True`` wird die Liste channel-seitig
        durchgemischt. Returns ``{"success": bool, ...}``-Dict.

        Channel kann das mit "not implemented" returnen wenn Sequential-
        Playback nicht unterstützt wird.
        """
        ...

    async def status(self, target_id: str, ctx: PluginContext | None = None) -> dict[str, Any]:
        """Aktueller Wiedergabe-Status am Target.

        Schema: ``{"running": bool, "playing": bool, "paused": bool,
        "state_key": str, "position_sec": float, "duration_sec": float | None,
        ...}``. Channel-spezifische Felder erlaubt.
        """
        ...
