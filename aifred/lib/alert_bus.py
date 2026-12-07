"""Generic proactive alert pipeline — producer- and channel-agnostic core.

Producers (a plugin, the system, the scheduler, …) emit a neutral :class:`AlertEvent`: text, the files that
go with it (:class:`~aifred.lib.envelope.Attachment`, each with its own label), the pictures its session shows, and
optionally their own describer. The :class:`AlertDispatcher` matches it against central :class:`AlertRule`s,
throttles (dedup by key + quiet hours), and delivers to the rule's sinks. The core reads nothing of the producer
beyond these fields.

Sinks are NOT a separate registry — the single source of truth is the
channel plugins' existing ``send_reply`` path, wrapped by
``message_processor.announce_to_channel(channel, recipient, text, attachments)``
(recipient resolution included). Producers and channels stay plugins; this
core only orchestrates. See docs/de/architecture/proactive-alerts.md.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .atomic_write import write_text_atomic
from .envelope import (
    PEOPLE_METADATA_KEY,
    SOURCE_METADATA_KEY,
    Attachment,
    PersonPresent,
)
from .user_error import Conflict

if TYPE_CHECKING:
    from pathlib import Path

    from .envelope import ReplyPart

logger = logging.getLogger(__name__)

# Severity ordering for `min_severity` rule filtering.
_SEVERITY_ORDER = {"info": 0, "warning": 1, "critical": 2}


# A producer's own describer of what its alert shows: the description, or None when it has none (nothing to
# describe, no describer free). Called only when a rule asks for it (compose "vlm" or "vlm+llm"), after the dedup.
Describe = Callable[[], Coroutine[Any, Any, str | None]]


@dataclass
class AlertEvent:
    """A producer-neutral alert. The core never reads producer-specific
    fields — everything routable lives in these flat attributes."""

    producer: str                 # the producer's name; also the channel of its alerts' sessions
    category: str                 # what happened, in the producer's words; rules filter on it
    source_id: str = ""           # where it happened (a device, a task id, …)
    severity: str = "info"        # "info" | "warning" | "critical"
    title: str = ""
    body: str = ""
    # Throttle axis: repeated events sharing a dedup_key collapse to one alert (one per happening); the producer
    # keys its events (a happening's id, a task id, …).
    dedup_key: str = ""
    # The files that go out with it, in the order they are shown, each with its label: a channel that carries
    # several sends them together, one that carries one takes the first; films play in the session's bubble.
    attachments: list[Attachment] = field(default_factory=list)
    # Picture URLs the session's bubble shows (all views of the moment, close-ups).
    media_gallery: list[str] = field(default_factory=list)
    # The producer's describer (see ``Describe``); None = this alert has no description.
    describe: Describe | None = None
    timestamp: datetime | None = None
    # Browser-session routing key: sources that belong together (one device with several streams) share a key so
    # their alerts land in ONE session. None = own session per source_id.
    session_key: str | None = None
    # Fixed title for the routed session. Applied when the session is created or still untitled — autonomous
    # turns get no LLM title generation, so without this the session shows up as an unnamed chat.
    session_title: str | None = None
    # Who is there, when the producer knows (a camera's face recognition): each person with how a channel that
    # speaks to the people present addresses them. The bus hands it to every channel as plain data in the sink
    # metadata (``PEOPLE_METADATA_KEY``); empty = the producer says nothing of who is there, the channels get no key.
    people: list[PersonPresent] = field(default_factory=list)


@dataclass
class AlertRule:
    """Central routing rule. Filters are AND-combined; ``None`` = any."""

    producer: str
    sinks: list[str]                              # channel names (plugin_registry)
    category: str | None = None
    source_id: str | None = None
    min_severity: str = "info"
    quiet_hours: tuple[int, int] | None = None    # (start_hour, end_hour), local
    rule_id: str = ""                             # stable id for throttle bookkeeping
    compose: str = ""                             # "template" | "llm"; "" = config default

    def matches(self, ev: AlertEvent) -> bool:
        if ev.producer != self.producer:
            return False
        if self.category is not None and ev.category != self.category:
            return False
        if self.source_id is not None and ev.source_id != self.source_id:
            return False
        return _SEVERITY_ORDER.get(ev.severity, 0) >= _SEVERITY_ORDER.get(
            self.min_severity, 0
        )


# Deliver one matched event for one rule. Returns True if it reached at least
# one destination (a channel or the browser session). Injectable for tests;
# the default routes through the autonomous-delivery SSoT.
DeliverFn = Callable[["AlertEvent", "AlertRule"], Awaitable[bool]]


class AlertDispatcher:
    """Matches AlertEvents against rules, throttles, and hands each fired rule
    to the deliver function. ``deliver`` defaults to the SSoT path
    (:func:`_default_deliver`); tests inject a fake. State is the last-sent time
    per ``(rule, dedup_key)``, which drives the dedup and is pruned bounded.
    """

    def __init__(
        self,
        rules: list[AlertRule],
        *,
        deliver: DeliverFn | None = None,
    ) -> None:
        from .config import ALERT_DEDUP_RETENTION_SEC
        self.rules = list(rules)
        self._deliver = deliver or _default_deliver
        self._last_sent: dict[tuple[str, str], datetime] = {}
        # How long to remember a fired (rule, dedup_key). Keeping a key this
        # long is what makes "one alert per cluster" hold.
        self._prune_cutoff = ALERT_DEDUP_RETENTION_SEC

    def _rule_key(self, rule: AlertRule, ev: AlertEvent) -> tuple[str, str]:
        return (rule.rule_id or rule.producer, ev.dedup_key)

    @staticmethod
    def _in_quiet_hours(rule: AlertRule, now: datetime) -> bool:
        if not rule.quiet_hours:
            return False
        start, end = rule.quiet_hours
        h = now.hour
        if start <= end:
            return start <= h < end
        return h >= start or h < end  # window wraps midnight

    def _throttled(self, rule: AlertRule, ev: AlertEvent, now: datetime) -> bool:
        # A non-empty dedup_key identifies one discrete happening. One alert per happening — every repeat of the SAME
        # key is suppressed for as long as we remember it (see _prune). A new
        # happening carries a new key and alerts immediately. This is "one
        # alert per cluster", independent of any wall-clock window. Keyless
        # events are never throttled — every producer keys its events.
        if not ev.dedup_key:
            return False
        return self._last_sent.get(self._rule_key(rule, ev)) is not None

    def _prune(self, now: datetime) -> None:
        """Forget last-sent entries older than the retention window — beyond
        it they cannot dedup a (deterministic, non-recurring) cluster key
        anyway, so keeping them just leaks memory."""
        self._last_sent = {
            k: t for k, t in self._last_sent.items()
            if (now - t).total_seconds() < self._prune_cutoff
        }

    async def emit(self, ev: AlertEvent) -> int:
        """Route one event. Returns how many rules delivered."""
        now = ev.timestamp or datetime.now()
        self._prune(now)
        delivered = 0
        for rule in self.rules:
            if not rule.matches(ev):
                continue
            if self._in_quiet_hours(rule, now):
                continue
            if self._throttled(rule, ev, now):
                continue
            try:
                ok = await self._deliver(ev, rule)
            except Exception as e:  # one rule's delivery must not stop the others
                logger.warning(
                    "alert: deliver failed for rule '%s': %s",
                    rule.rule_id or rule.producer, e,
                    exc_info=True,
                )
                ok = False
            if ok:
                self._last_sent[self._rule_key(rule, ev)] = now
                delivered += 1
        return delivered


def _format(ev: AlertEvent) -> str:
    """Template text rendering — source line first, then title.

    Blank lines between the parts: chat bubbles render Markdown, where a
    single newline collapses into the same paragraph — only ``\\n\\n``
    visually separates the lines."""
    if ev.title and ev.body:
        return f"{ev.body}\n\n{ev.title}"
    return ev.title or ev.body


async def _description(ev: AlertEvent) -> str | None:
    """The producer's description of the alert (``AlertEvent.describe``), None when it has none or its describer
    fails: the alert goes out without one."""
    if ev.describe is None:
        return None
    try:
        return await ev.describe()
    except Exception as e:  # any failure of the producer's describer: the alert goes out without a description
        logger.warning("alert: describing failed for %s: %s", ev.source_id, e, exc_info=True)
        return None


async def _compose_via_llm(ev: AlertEvent, extra_context: str = "") -> tuple[str, ReplyPart] | None:
    """AIfred formuliert den Alert via ``process_inbound`` — das legt
    gleichzeitig die Browser-Session an. Returnt den Text und den letzten Beitrag (seine Blase: gesprochen wird
    der Text aller Antworten, bis zu ihr ist alles gehört; sein Agent ist der Absender, mit dessen Stimme es
    gesprochen wird) oder None bei Fehlschlag (Caller fällt dann aufs Template zurück).

    ``extra_context``: optionale VLM-Bildbeschreibung, die AIfred als
    zusätzlichen Kontext mitbekommt (compose-Modus ``vlm+llm``)."""
    from datetime import datetime as _dt

    from .envelope import InboundMessage
    from .message_processor import process_inbound

    prompt = f"[{ev.producer}] {ev.title} — {ev.body}".strip(" —")
    if extra_context:
        from .prompt_loader import load_prompt

        prompt = f"{prompt}\n\n{load_prompt('vision/alert_description', description=extra_context).strip()}"
    msg = InboundMessage(
        channel=ev.producer,
        channel_id=ev.session_key or ev.source_id or ev.producer,
        sender="system",
        text=prompt,
        timestamp=ev.timestamp or _dt.now(),
        metadata={"wake_agent": "aifred", "max_tier": 0},
        target_agent="aifred",
        task=True,
    )
    out = await process_inbound(msg)
    if not out or not out.text or not out.parts:
        return None
    return out.text, out.parts[-1]


def _ensure_session_title(channel: str, channel_id: str, title: str) -> None:
    """Set a fixed title on the routed alert session — only while it has
    none, so a user-renamed session is never overwritten."""
    from .routing_table import routing_table
    from .session_storage import load_session, update_session_title

    route = routing_table.get_route(channel, channel_id)
    if not route:
        return
    session = load_session(route.session_id)
    current = ((session or {}).get("data") or {}).get("title") or ""
    if not current.strip():
        update_session_title(route.session_id, title)


def _film_players(attachments: list[Attachment]) -> str:
    """Eingebettete Videoplayer für die Filme unter den Anhängen, je mit seiner Beschriftung — für die
    Browser-Session: Die Bubble rendert rohes HTML (``rehype-raw``), der Film
    spielt direkt darin ab. Leer, wenn kein Anhang ein Film ist."""
    from pathlib import Path

    from .formatting import build_film_player
    from .vision_utils import get_image_url, is_video_file

    films = [attachment for attachment in attachments if is_video_file(Path(attachment.path))]
    return "".join(build_film_player(get_image_url(Path(film.path)), film.label) for film in films)


async def _default_deliver(ev: AlertEvent, rule: AlertRule) -> bool:
    """``_deliver_in_session`` within the alert's own session, so what the delivery does (the describer's run, the
    wording) reaches that session's debug console like a chat's."""
    from .debug_bus import session_scope
    from .message_processor import session_for_channel

    with session_scope(session_for_channel(ev.producer, ev.session_key or ev.source_id or ev.producer)):
        return await _deliver_in_session(ev, rule)


async def _deliver_in_session(ev: AlertEvent, rule: AlertRule) -> bool:
    """SSoT-Zustellung: Text erzeugen (Template oder LLM), als normale
    Browser-Session sichtbar machen und an die Kanal-Sinks der Regel
    announcen. Eine Wahrheit pro Kanal (``announce_to_channel``) und pro
    Session-Eintrag (``record_autonomous_turn`` bzw. ``process_inbound``)."""
    from .config import ALERT_COMPOSE_DEFAULT
    from .message_processor import (
        announce_to_channel,
        record_autonomous_turn,
        resolve_announce_targets,
    )
    from .tts_voices import Sender

    mode = (rule.compose or ALERT_COMPOSE_DEFAULT).lower()
    text = _format(ev)
    recorded = False  # browser session already written?
    bubble: str | None = None  # its bubble: what a speaking sink plays goes there and is marked read
    # Alerts of a producer come from no agent: the announcement voice reads them, named as their bubble. Worded
    # by an agent (compose "llm"), the alert is that agent's reply bubble and speaks in its voice.
    sender = Sender(ev.title or ev.category, None)

    # The producer's description, when the mode asks for it ("vlm" or "vlm+llm": the name of the stored mode,
    # from the image model the first producer describes with). Here — AFTER the dedup in emit() — so once per
    # happening, not per frame.
    vlm_desc = await _description(ev) if "vlm" in mode else None

    if mode in ("llm", "vlm+llm"):
        # AIfred-Pfad: formuliert den finalen Text, bei "vlm+llm" mit der
        # VLM-Beschreibung als Kontext. process_inbound legt die Session an.
        try:
            composed = await _compose_via_llm(ev, extra_context=vlm_desc or "")
        except Exception as e:  # any LLM failure: the template text goes out
            logger.warning("alert: LLM compose failed (%s) — template fallback", e, exc_info=True)
            composed = None
        if composed:
            text, last_part = composed
            bubble, sender = last_part.bubble, Sender.of_agent(last_part.agent)
            recorded = True  # process_inbound recorded the session itself
    elif mode == "vlm":
        # Reine VLM-Beschreibung in den Body. Bei leerer VLM-Antwort bleibt
        # der Template-Text (gleiches Degradations-Muster wie bei "llm").
        if vlm_desc:
            # Lesereihenfolge: Quelle+Zeit ("Hauseingang Zoom · 16:06")
            # zuerst, dann der Erkennungs-Titel, dann die VLM-Beschreibung
            # — mit gebündelten Sessions (mehrere Objektive in einem Chat)
            # muss die Quelle das Erste sein. Absätze (\n\n) statt \n:
            # die Bubble rendert Markdown, einfache Umbrüche kollabieren.
            text = f"{ev.body}\n\n{ev.title}\n\n{vlm_desc}".strip()

    if not recorded:
        try:
            # The session file (an alert chat grows long) is read and written whole: in a thread.
            bubble = (await asyncio.to_thread(
                lambda: record_autonomous_turn(
                    ev.producer, ev.session_key or ev.source_id or ev.producer,
                    sender.name, text + _film_players(ev.attachments),
                    sender=sender, media_gallery=ev.media_gallery,
                ),
            )).timestamp
            recorded = True
        except OSError as e:  # the session file; the alert is delivered anyway
            logger.warning("alert: session record failed: %s", e)

    # Fixed session title — autonomous
    # turns get no LLM title generation, so untitled alert sessions showed
    # up as unnamed chats. Applied once (only while untitled); covers both
    # record paths (template/VLM above, process_inbound in _compose_via_llm).
    if recorded and ev.session_title:
        try:
            _ensure_session_title(
                ev.producer, ev.session_key or ev.source_id or ev.producer,
                ev.session_title,
            )
        except OSError as e:  # the session file
            logger.warning("alert: session title failed: %s", e)

    # Severity → Audio-Type (envelope.AUDIO_TYPES) für Sinks, die vor der Nachricht einen eigenen Ton spielen
    # (ein Kanal, der in Räumen spricht). ``critical``/``warning`` bekommen den auffälligen Alarm-Ton, ``info``
    # den sanften Hinweiston. Andere Sinks ignorieren das Feld.
    audio_type = "alarm" if ev.severity in ("critical", "warning") else "notification"
    sink_metadata: dict[str, Any] = {"audio_type": audio_type}
    # The alert's source (``AlertEvent.source_id``, envelope.SOURCE_METADATA_KEY): where it happened, plain data —
    # a channel that shows the source reads it, any other ignores it.
    if ev.source_id:
        sink_metadata[SOURCE_METADATA_KEY] = ev.source_id
    if ev.people:
        sink_metadata[PEOPLE_METADATA_KEY] = [asdict(person) for person in ev.people]

    # Sink-Format: "channel" oder "channel:ziel". ziel ist kanalspezifisch — für einen Kanal, der in Räumen
    # spricht, ein Raum, "@gruppe" oder "*" (alle; BaseChannel.announce_rooms). Die Expansion auf konkrete
    # Empfänger macht resolve_announce_targets serverseitig; pro Empfänger genau ein announce_to_channel (SSoT,
    # kein Parallelpfad).
    # The alert's session (recorded above): threading channels register it, so
    # an answer to the alert mail returns to that session.
    from .routing_table import routing_table
    route = routing_table.get_route(ev.producer, ev.session_key or ev.source_id or ev.producer)
    alert_session_id = route.session_id if route else None
    channel_ok = False
    for sink in rule.sinks:
        channel, _, target = sink.partition(":")
        recipients = resolve_announce_targets(channel, target) or [target]
        for recipient in recipients:
            try:
                delivered = await announce_to_channel(
                    channel, recipient, text, sender=sender, session_id=alert_session_id, bubble=bubble,
                    attachments=ev.attachments, metadata=sink_metadata,
                )
            except Conflict as refused:     # a channel that is switched off sends nothing; the other sinks go on
                logger.warning("alert: sink %r not delivered: %s", sink, refused)
                continue
            channel_ok = channel_ok or delivered

    # Browser-Session zählt als Zustellung (Kontroll-Trail) — auch wenn ein
    # Kanal nicht konfiguriert ist.
    return channel_ok or recorded


# ── Runtime: central rule config + shared dispatcher ──────────────────────

def _rules_path() -> Path:
    from .config import DATA_DIR
    return DATA_DIR / "alert_rules.json"


def load_rules() -> list[AlertRule]:
    """Load the central alert rules from ``data/alert_rules.json`` (a JSON
    list of rule objects). Missing/invalid file → no rules (no alerts), a safe
    default. Unknown keys are ignored so the schema can grow."""
    import json

    path = _rules_path()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("alert rules unreadable (%s): %s", path, e)
        return []
    if not isinstance(raw, list):
        logger.warning("alert rules: expected a JSON list, got %s", type(raw).__name__)
        return []
    fields = {
        "producer", "sinks", "category", "source_id", "min_severity",
        "quiet_hours", "rule_id", "compose",
    }
    rules: list[AlertRule] = []
    for entry in raw:
        if not isinstance(entry, dict) or "producer" not in entry or "sinks" not in entry:
            logger.warning("alert rules: skipping invalid entry %r", entry)
            continue
        kwargs = {k: v for k, v in entry.items() if k in fields}
        qh = kwargs.get("quiet_hours")
        if isinstance(qh, list) and len(qh) == 2:
            kwargs["quiet_hours"] = (int(qh[0]), int(qh[1]))
        rules.append(AlertRule(**kwargs))
    return rules


def rule_entries() -> list[Any]:
    """The rules as ``data/alert_rules.json`` holds them (a JSON list; none without the file), for a producer that
    shows and changes its own rules (``save_rule_entries``)."""
    import json

    path = _rules_path()
    entries: list[Any] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    return entries


def save_rule_entries(entries: list[Any]) -> None:
    """Write the rules back; the dispatcher reads them again at once."""
    import json

    write_text_atomic(_rules_path(), json.dumps(entries, indent=2, ensure_ascii=False) + "\n")
    reload_rules()


_default_dispatcher: AlertDispatcher | None = None


def get_default_dispatcher() -> AlertDispatcher:
    """Shared dispatcher, rules loaded once from the central config. Producers
    emit here. Sinks resolve via plugin_registry (SSoT)."""
    global _default_dispatcher
    if _default_dispatcher is None:
        rules = load_rules()
        _default_dispatcher = AlertDispatcher(rules)
        logger.info("alert dispatcher ready (%d rule(s))", len(rules))
    return _default_dispatcher


def reload_rules() -> int:
    """Regeln frisch von ``data/alert_rules.json`` laden und den laufenden
    Dispatcher neu aufbauen — damit Änderungen aus der UI sofort greifen, ohne
    Service-Neustart. Returnt die Anzahl geladener Regeln. (Throttle-State wird
    dabei zurückgesetzt — im schlimmsten Fall ein zusätzlicher Alert.)"""
    global _default_dispatcher
    rules = load_rules()
    _default_dispatcher = AlertDispatcher(rules)
    logger.info("alert dispatcher reloaded (%d rule(s))", len(rules))
    return len(rules)
