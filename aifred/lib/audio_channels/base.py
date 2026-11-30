"""AudioOutputChannel protocol — abstrakte Schnittstelle für Audio-Senken.

Jede konkrete Senke (lokales mpv, Browser-Tab, die Lautsprecher eines Kanals, …) erfüllt
dieses Protocol. Der Audio-Player wählt zur Aufrufzeit per Registry-Lookup
den passenden Channel anhand der ``target_id``-Präfix-Konvention:

  ``local``                → LocalChannel
  ``browser:<session_id>`` → BrowserChannel
  ``<kanal>:<raum>``       → die Senke, die ein Kanal-Plugin meldet (``BaseChannel.audio_output``)

Das Protocol dehnt sich bewusst nicht auf den Lebenszyklus eines Geräts aus
(Mikrofon stumm, Bereitschaft) und nicht auf seine Flusskontrolle — das gehört
in das Kanal-Plugin selbst, nicht in die Audio-Senken-Abstraktion.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from ..audio_sources import ResolvedSource
    from ..plugin_base import PluginContext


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

    Die Kern-Implementierungen leben in ``aifred/lib/audio_channels/<name>.py`` und
    stehen fest im Register; ein Kanal-Plugin meldet seine als ``audio_output``
    (siehe ``audio_channels/__init__.py``).
    """

    name: str                       # "local", "browser", the name of a channel plugin
    required_format: AudioFormat    # was die Senke an Eingabe erwartet

    def can_handle(self, target_id: str) -> bool:
        """True wenn dieser Channel die ``target_id`` bedienen kann.

        Konvention: Präfix-Match auf ``self.name``. ``"local"`` matcht exakt,
        ``"browser:..."`` und ``"<kanal>:..."`` matchen via Präfix.
        """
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

        Wird von ``audio_targets()``-Tool aufgerufen — Result fließt in die
        UI/LLM-Antwort. Darf I/O machen (Browser-Sessions auflisten,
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
        plus channel-spezifische Felder (audio_url für Browser, uri für
        local, …). Der Audio-Player serialisiert das in das LLM-Tool-Result.
        """
        ...

    async def pause(self, target_id: str, ctx: PluginContext | None = None) -> bool:
        """Pausiere den Stream am Target. False wenn nichts läuft.

        ``ctx`` wird vom BrowserChannel benötigt, um die Sitzung zu finden, in
        deren Event-Strom er pausiert (HTML5-Player wird per Push gesteuert).
        Channels die ctx nicht brauchen (z.B. Local) ignorieren ihn.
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
        Playback nicht unterstützt wird (Local-Channel z.B.).
        """
        ...

    async def status(self, target_id: str, ctx: PluginContext | None = None) -> dict[str, Any]:
        """Aktueller Wiedergabe-Status am Target.

        Schema: ``{"running": bool, "playing": bool, "paused": bool,
        "state_key": str, "position_sec": float, "duration_sec": float | None,
        ...}``. Channel-spezifische Felder erlaubt.
        """
        ...
