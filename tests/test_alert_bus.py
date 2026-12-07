"""Tests for the generic proactive alert pipeline core (alert_bus):
matching, throttle/dedup, quiet hours, rule loading. Delivery is injected as
a recording fake — the real SSoT delivery is covered separately."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from typing import Any

import pytest

from aifred.lib.alert_bus import AlertDispatcher, AlertEvent, AlertRule
from aifred.lib.envelope import (
    ADDRESS_AS_STRANGER, ADDRESS_BY_NAME, ADDRESS_NOT, SOURCE_METADATA_KEY, Attachment, PersonPresent,
)
from aifred.lib.read_mark import BubbleRef
from aifred.lib.tts_voices import ANNOUNCE_VOICE

_T0 = datetime(2026, 6, 3, 14, 0, 0)


def _ev(**kw: Any) -> AlertEvent:
    base: dict[str, Any] = {
        "producer": "vigilantia", "category": "face_unknown", "source_id": "cam/office",
        "severity": "warning", "title": "Unbekannt", "body": "cam/office", "timestamp": _T0,
    }
    base.update(kw)
    return AlertEvent(**base)


def _recorder():
    """A deliver function that records (ev, rule) calls and reports success."""
    calls: list[tuple] = []

    async def deliver(ev, rule):
        calls.append((ev, rule))
        return True

    return calls, deliver


class TestMatching:
    def test_producer_category_source_match(self):
        r = AlertRule(producer="vigilantia", sinks=["telegram"], category="face_unknown",
                      source_id="cam/office")
        assert r.matches(_ev())
        assert not r.matches(_ev(producer="system"))
        assert not r.matches(_ev(category="motion"))
        assert not r.matches(_ev(source_id="cam/door"))

    def test_none_filters_match_any(self):
        r = AlertRule(producer="vigilantia", sinks=["telegram"])  # category/source = any
        assert r.matches(_ev(category="motion", source_id="cam/anything"))

    def test_min_severity(self):
        r = AlertRule(producer="vigilantia", sinks=["telegram"], min_severity="warning")
        assert r.matches(_ev(severity="warning"))
        assert r.matches(_ev(severity="critical"))
        assert not r.matches(_ev(severity="info"))


class TestDelivery:
    def test_matching_event_delivered(self):
        calls, deliver = _recorder()
        d = AlertDispatcher([AlertRule(producer="vigilantia", sinks=["telegram"])], deliver=deliver)
        assert asyncio.run(d.emit(_ev())) == 1
        assert len(calls) == 1 and calls[0][1].sinks == ["telegram"]

    def test_non_matching_not_delivered(self):
        calls, deliver = _recorder()
        d = AlertDispatcher(
            [AlertRule(producer="vigilantia", sinks=["telegram"], category="motion")],
            deliver=deliver,
        )
        assert asyncio.run(d.emit(_ev(category="face_unknown"))) == 0
        assert calls == []

    def test_multiple_matching_rules_each_deliver(self):
        calls, deliver = _recorder()
        rules = [
            AlertRule(producer="vigilantia", sinks=["telegram"]),
            AlertRule(producer="vigilantia", sinks=["email"]),
        ]
        assert asyncio.run(AlertDispatcher(rules, deliver=deliver).emit(_ev())) == 2
        assert len(calls) == 2

    def test_deliver_false_not_counted(self):
        async def deliver(ev, rule):
            return False
        d = AlertDispatcher([AlertRule(producer="vigilantia", sinks=["telegram"])], deliver=deliver)
        assert asyncio.run(d.emit(_ev())) == 0

    def test_deliver_exception_swallowed(self):
        async def deliver(ev, rule):
            raise RuntimeError("boom")
        d = AlertDispatcher([AlertRule(producer="vigilantia", sinks=["telegram"])], deliver=deliver)
        assert asyncio.run(d.emit(_ev())) == 0  # no crash, not counted


class TestThrottle:
    """One alert per cluster (dedup_key): the SAME key never re-alerts while
    remembered; a NEW key alerts immediately, regardless of timing. Keyless
    events are never throttled."""

    def _disp(self, calls_deliver):
        calls, deliver = calls_deliver
        return calls, AlertDispatcher(
            [AlertRule(producer="vigilantia", sinks=["telegram"])],
            deliver=deliver,
        )

    def test_same_cluster_alerts_once(self):
        calls, d = self._disp(_recorder())
        assert asyncio.run(d.emit(_ev(dedup_key="c1", timestamp=_T0))) == 1
        # Repeat of the same cluster, even much later → still suppressed.
        assert asyncio.run(d.emit(_ev(dedup_key="c1", timestamp=_T0 + timedelta(seconds=60)))) == 0
        assert asyncio.run(d.emit(_ev(dedup_key="c1", timestamp=_T0 + timedelta(seconds=600)))) == 0
        assert len(calls) == 1

    def test_different_cluster_not_throttled(self):
        calls, d = self._disp(_recorder())
        asyncio.run(d.emit(_ev(dedup_key="c1", timestamp=_T0)))
        # A new cluster fires at once — even seconds later (no wall-clock gate).
        assert asyncio.run(d.emit(_ev(dedup_key="c2", timestamp=_T0 + timedelta(seconds=10)))) == 1
        assert len(calls) == 2

    def test_cluster_refires_after_retention(self):
        calls, d = self._disp(_recorder())
        asyncio.run(d.emit(_ev(dedup_key="c", timestamp=_T0)))
        # Beyond the dedup retention (1800s) the key is pruned and may fire
        # again — bounds memory; a real cluster_id never actually recurs.
        assert asyncio.run(d.emit(_ev(dedup_key="c", timestamp=_T0 + timedelta(seconds=2000)))) == 1
        assert len(calls) == 2

    def test_keyless_never_throttled(self):
        # No dedup_key → no dedup axis, every event fires.
        calls, d = self._disp(_recorder())
        assert asyncio.run(d.emit(_ev(dedup_key="", timestamp=_T0))) == 1
        assert asyncio.run(d.emit(_ev(dedup_key="", timestamp=_T0 + timedelta(seconds=1)))) == 1
        assert len(calls) == 2


class TestQuietHours:
    def test_event_in_quiet_window_suppressed(self):
        _calls, deliver = _recorder()
        d = AlertDispatcher(
            [AlertRule(producer="vigilantia", sinks=["telegram"], quiet_hours=(22, 7))],
            deliver=deliver,
        )
        # 02:00 is inside 22→07 (wraps midnight) → suppressed
        assert asyncio.run(d.emit(_ev(timestamp=_T0.replace(hour=2)))) == 0
        # 14:00 is outside → delivered
        assert asyncio.run(d.emit(_ev(timestamp=_T0))) == 1


class TestLoadRules:
    def _write(self, monkeypatch, tmp_path, content: str):
        import aifred.lib.alert_bus as ab
        p = tmp_path / "alert_rules.json"
        p.write_text(content, encoding="utf-8")
        monkeypatch.setattr(ab, "_rules_path", lambda: p)

    def test_missing_file_no_rules(self, monkeypatch, tmp_path):
        import aifred.lib.alert_bus as ab
        monkeypatch.setattr(ab, "_rules_path", lambda: tmp_path / "nope.json")
        assert ab.load_rules() == []

    def test_parses_rules_and_quiet_hours_tuple(self, monkeypatch, tmp_path):
        import aifred.lib.alert_bus as ab
        self._write(monkeypatch, tmp_path,
                    '[{"producer": "vigilantia","category":"face_unknown",'
                    '"sinks":["telegram"],"min_interval_sec":300,'
                    '"quiet_hours":[22,7],"rule_id":"r1","compose":"llm","ignored":"x"}]')
        rules = ab.load_rules()
        assert len(rules) == 1
        r = rules[0]
        assert r.producer == "vigilantia" and r.sinks == ["telegram"]
        assert r.quiet_hours == (22, 7)  # list → tuple
        assert r.rule_id == "r1" and r.compose == "llm"

    def test_invalid_entries_skipped(self, monkeypatch, tmp_path):
        import aifred.lib.alert_bus as ab
        self._write(monkeypatch, tmp_path,
                    '[{"producer": "vigilantia","sinks":["telegram"]}, {"no":"producer"}, 42]')
        assert len(ab.load_rules()) == 1

    def test_bad_json_no_rules(self, monkeypatch, tmp_path):
        import aifred.lib.alert_bus as ab
        self._write(monkeypatch, tmp_path, "{ not json")
        assert ab.load_rules() == []


def _served(tmp_path, monkeypatch) -> str:
    """A folder a plugin serves under /_upload/ (where a producer's files lie), in tmp; its path."""
    from aifred.lib import vision_utils
    from aifred.lib.upload_files import UploadFolder

    monkeypatch.setattr(vision_utils, "plugin_upload_folders",
                        lambda: [UploadFolder("/_upload/klingel", tmp_path, "klingel", True)])
    return str(tmp_path)


def _received_on_standin(monkeypatch, ev: AlertEvent) -> list[Any]:
    """What a stand-in channel receives from one alert's delivery: the ``OutboundMessage``s
    ``announce_to_channel`` builds (the channel offers what the core asks of it, nothing more)."""
    import aifred.lib.message_processor as mp
    from aifred.lib import plugin_registry
    from aifred.lib.alert_bus import _default_deliver
    from aifred.lib.routing_table import routing_table

    received: list[Any] = []

    class _Channel:     # what ``announce_to_channel`` asks of a channel, nothing more
        speaks_in_rooms = False

        def recipient_from_mapping(self, entry: Any) -> str:
            return ""

        def fallback_recipient(self) -> str:
            return "1"

        async def send_reply(self, outbound: Any, inbound: Any) -> None:
            received.append(outbound)

    channel = _Channel()
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: channel)
    monkeypatch.setattr(plugin_registry, "require_channel_on", lambda name: None)
    monkeypatch.setattr(mp, "resolve_announce_targets", lambda name, target: ["1"])
    monkeypatch.setattr(mp, "record_autonomous_turn", lambda *a, **k: BubbleRef("sess", "t1"))
    monkeypatch.setattr(mp, "session_for_channel", lambda *a, **k: "sess")
    monkeypatch.setattr(routing_table, "get_route", lambda *a, **k: None)
    asyncio.run(_default_deliver(ev, AlertRule(producer=ev.producer, sinks=["door:1"], rule_id="r")))
    return received


class TestSinkMedia:
    """What goes to the channels: the producer's attachments as they are, in order and with their labels; the sink
    metadata carries only the core's own fields (``audio_type``, the source), nothing of the producer."""

    def _deliver_once(self, monkeypatch, ev: AlertEvent, compose: str = "") -> dict[str, Any]:
        import aifred.lib.message_processor as mp
        from aifred.lib.alert_bus import _default_deliver
        from aifred.lib.routing_table import routing_table

        sent: dict[str, Any] = {}

        async def fake_announce(channel, recipient, text, *, sender, session_id=None, bubble=None, attachments=None, metadata=None):
            sent.update(channel=channel, attachments=attachments, metadata=metadata or {}, sender=sender)
            return True

        monkeypatch.setattr(mp, "announce_to_channel", fake_announce)
        monkeypatch.setattr(mp, "resolve_announce_targets", lambda channel, target: ["1"])
        monkeypatch.setattr(mp, "record_autonomous_turn", lambda *a, **k: BubbleRef("sess", "t1"))
        monkeypatch.setattr(mp, "session_for_channel", lambda *a, **k: "sess")
        monkeypatch.setattr(routing_table, "get_route", lambda *a, **k: None)
        rule = AlertRule(producer=ev.producer, sinks=["telegram:1"], rule_id="r", compose=compose)
        asyncio.run(_default_deliver(ev, rule))
        return sent

    def _announced(self, monkeypatch, compose: str, reply_bubbles: list[tuple[str, str]]) -> dict[str, Any]:
        """The bubble the announcement carries to the channel (where a speaking device keeps its audio and marks it read)
        and its sender; ``reply_bubbles``: agent and bubble of each reply of a composing turn."""
        import aifred.lib.message_processor as mp
        from aifred.lib.alert_bus import _default_deliver
        from aifred.lib.envelope import OutboundMessage, ReplyPart
        from aifred.lib.routing_table import routing_table

        seen: dict[str, Any] = {}

        async def fake_announce(channel, recipient, text, *, sender, session_id=None, bubble=None, attachments=None, metadata=None):
            seen.update(bubble=bubble, sender=sender)
            return True

        async def fake_process_inbound(message):
            parts = [ReplyPart(agent, f"Antwort {n}", stamp) for n, (agent, stamp) in enumerate(reply_bubbles)]
            return OutboundMessage(channel="vigilantia", channel_id="x", recipient="x", text="Antworten",
                                   metadata={}, parts=parts)

        monkeypatch.setattr(mp, "announce_to_channel", fake_announce)
        monkeypatch.setattr(mp, "process_inbound", fake_process_inbound)
        monkeypatch.setattr(mp, "resolve_announce_targets", lambda channel, target: ["1"])
        monkeypatch.setattr(mp, "record_autonomous_turn", lambda *a, **k: BubbleRef("sess", "t-recorded"))
        monkeypatch.setattr(mp, "session_for_channel", lambda *a, **k: "sess")
        monkeypatch.setattr(routing_table, "get_route", lambda *a, **k: None)
        asyncio.run(_default_deliver(_ev(), AlertRule(producer="vigilantia", sinks=["telegram:1"], rule_id="r", compose=compose)))
        return seen

    def test_the_announcement_carries_the_bubble_it_recorded(self, monkeypatch):
        assert self._announced(monkeypatch, "template", [])["bubble"] == "t-recorded"

    def test_an_answer_of_several_agents_carries_the_last_bubble_all_of_it_is_spoken_up_to_there(self, monkeypatch):
        assert self._announced(monkeypatch, "llm", [("aifred", "t1"), ("aifred", "t2")])["bubble"] == "t2"

    def test_an_alert_worded_by_an_agent_speaks_in_its_voice(self, monkeypatch):
        """Its bubble is the agent's reply: the agent is the sender (30.11.2026: the announcement voice read it)."""
        sender = self._announced(monkeypatch, "llm", [("aifred", "t1"), ("hal", "t2")])["sender"]
        assert (sender.agent, sender.voice) == ("hal", "hal")

    def test_the_attachments_go_to_the_channel_as_the_producer_gave_them(self, monkeypatch, tmp_path):
        """Any producer: its files in its order with its labels; the core reads nothing out of them."""
        folder = _served(tmp_path, monkeypatch)
        files = [Attachment(f"{folder}/klingel.jpg", "Klingel"), Attachment(f"{folder}/hof.mp4", "Hof")]
        sent = self._deliver_once(monkeypatch, _ev(producer="doorbell", category="ring", attachments=files))
        assert sent["attachments"] == files

    def test_the_sink_metadata_carries_only_the_core_s_fields(self, monkeypatch, tmp_path):
        """Before 5c-2c the bus put the camera's views (media_context, media_album), severity and category into it;
        the core's own fields are the tone and the alert's source (``AlertEvent.source_id``)."""
        folder = _served(tmp_path, monkeypatch)
        sent = self._deliver_once(monkeypatch, _ev(attachments=[Attachment(f"{folder}/a.jpg", "a"),
                                                                Attachment(f"{folder}/b.mp4", "b")]))
        assert sent["metadata"] == {"audio_type": "alarm", "source_id": "cam/office"}

    def test_an_alert_is_spoken_in_the_announcement_voice(self, monkeypatch):
        """From camera or system, no agent is the sender: the voice of the row "Ansagen" reads it, named as its bubble."""
        sender = self._deliver_once(monkeypatch, _ev())["sender"]
        assert sender.agent is None and sender.voice == ANNOUNCE_VOICE
        assert sender.name == _ev().title

    def test_the_first_burst_report_reaches_telegram_without_album_or_image(self, monkeypatch):
        import aifred.lib.alert_bus as ab
        import aifred.plugins.tools.vigilantia.vision_alerts as va

        captured: list[AlertEvent] = []

        class _Capture:
            async def emit(self, ev):
                captured.append(ev)
                return 1

        monkeypatch.setattr(va, "_vigilantia_armed", lambda: True)
        monkeypatch.setattr(ab, "get_default_dispatcher", lambda: _Capture())
        report = va.BurstReport("cam/door", "c1", None)
        report.observe_face("face_known", "Anna", 0.9)
        asyncio.run(report.send())
        (first,) = captured
        sent = self._deliver_once(monkeypatch, first, compose="vlm")
        assert sent["attachments"] == []


class TestProducersDescription:
    """The producer's own describer (``AlertEvent.describe``): asked only when the rule wants a description, its text
    then in the alert; without one, or when it fails, the alert goes out without a description."""

    def _deliver(self, monkeypatch, compose: str, describe: Any = None) -> str:
        import aifred.lib.alert_bus as ab
        import aifred.lib.message_processor as mp

        recorded: list[str] = []

        async def announce(channel, recipient, text, **kw):
            return True

        monkeypatch.setattr(mp, "announce_to_channel", announce)

        def record(*a, **kw):
            recorded.append(a[3])
            return BubbleRef("sess", "t1")

        monkeypatch.setattr(mp, "record_autonomous_turn", record)
        monkeypatch.setattr(mp, "resolve_announce_targets", lambda channel, target: [target])
        rule = AlertRule(producer="doorbell", sinks=["telegram"], compose=compose, rule_id="r")
        event = _ev(producer="doorbell", category="ring", describe=describe)
        assert asyncio.run(ab._deliver_in_session(event, rule))
        return recorded[0]

    @staticmethod
    def _describer(asked: list[str], answer: str | None = "Ein Bote mit Paket."):
        async def describe() -> str | None:
            asked.append("asked")
            return answer
        return describe

    def test_a_rule_with_vlm_asks_the_producer_and_shows_its_text(self, monkeypatch):
        asked: list[str] = []
        text = self._deliver(monkeypatch, "vlm", self._describer(asked))
        assert "Ein Bote mit Paket." in text and asked == ["asked"]

    def test_a_rule_without_vlm_never_asks(self, monkeypatch):
        asked: list[str] = []
        text = self._deliver(monkeypatch, "template", self._describer(asked))
        assert "Ein Bote mit Paket." not in text and asked == []

    def test_an_alert_without_a_describer_goes_out_without_description(self, monkeypatch):
        assert self._deliver(monkeypatch, "vlm") == f"{_ev().body}\n\n{_ev().title}"

    def test_a_failing_describer_costs_only_the_description(self, monkeypatch):
        async def broken() -> str | None:
            raise RuntimeError("no describer free")

        assert self._deliver(monkeypatch, "vlm", broken) == f"{_ev().body}\n\n{_ev().title}"


class TestFilmPlayers:
    def test_films_become_inline_players_for_the_browser_session_with_their_own_labels(self, monkeypatch, tmp_path):
        """The label comes with the attachment (before 5c-2c the bus read a camera lens out of the file name)."""
        from aifred.lib.alert_bus import _film_players

        folder = _served(tmp_path, monkeypatch)
        html = _film_players([
            Attachment(f"{folder}/c-1_170000_wide.mp4", "Einfahrt"), Attachment(f"{folder}/hof.mp4", "Hof"),
            Attachment(f"{folder}/crop.jpg", "Ausschnitt"),
        ])
        assert html.count("<video controls") == 2 and "/_upload/klingel/hof.mp4" in html
        assert "Einfahrt" in html and "Hof" in html and "Weitwinkel" not in html
        assert "crop.jpg" not in html  # a picture is no film

    def test_no_players_without_films(self):
        from aifred.lib.alert_bus import _film_players

        assert _film_players([Attachment("/x/1.jpg", "1")]) == ""


class TestDeliveryInTheAlertsSession:
    """What a delivery does (the describer, the wording) reaches the debug console of the alert's own session."""

    def test_the_delivery_runs_in_the_session_of_the_alert(self, monkeypatch):
        from aifred.lib import alert_bus
        import aifred.lib.message_processor as mp
        from aifred.lib.debug_bus import _current_session

        asked: list[tuple[str, str]] = []
        seen: list[str | None] = []

        def session_for_channel(channel: str, channel_id: str) -> str:
            asked.append((channel, channel_id))
            return "vigilantia-session"

        async def deliver_in_session(ev: AlertEvent, rule: AlertRule) -> bool:
            seen.append(_current_session.get())
            return True

        monkeypatch.setattr(mp, "session_for_channel", session_for_channel)
        monkeypatch.setattr(alert_bus, "_deliver_in_session", deliver_in_session)
        ev = _ev(session_key="Hauseingang")
        assert asyncio.run(alert_bus._default_deliver(ev, AlertRule(producer="vigilantia", sinks=[], rule_id="r")))
        assert asked == [("vigilantia", "Hauseingang")]      # the same key record_autonomous_turn writes under
        assert seen == ["vigilantia-session"]
        assert _current_session.get() is None            # the scope ends with the delivery


class TestPeoplePresent:
    """Who is there (``AlertEvent.people``) goes to every channel as plain data in the outbound metadata; an alert
    without people leaves the metadata as it was. A stand-in channel receives what ``announce_to_channel`` builds."""

    def test_the_people_reach_the_channel_as_plain_data(self, monkeypatch):
        people = [PersonPresent("Anna", ADDRESS_BY_NAME, "Hallo Anna"), PersonPresent("Bernd", ADDRESS_NOT),
                  PersonPresent(None, ADDRESS_AS_STRANGER)]
        (outbound,) = _received_on_standin(monkeypatch, _ev(people=people))
        assert outbound.metadata["people"] == [
            {"name": "Anna", "address": "by_name", "greeting": "Hallo Anna"},
            {"name": "Bernd", "address": "not", "greeting": ""},
            {"name": None, "address": "as_stranger", "greeting": ""},
        ]
        json.dumps(outbound.metadata)       # plain data: serialisable

    def test_an_alert_without_people_leaves_the_metadata_as_it_was(self, monkeypatch):
        (outbound,) = _received_on_standin(monkeypatch, _ev())
        assert "people" not in outbound.metadata
        assert outbound.metadata["audio_type"] == "alarm"

    def test_a_person_needs_one_of_the_ways_to_address_them(self):
        with pytest.raises(ValueError, match="address"):
            PersonPresent("Anna", "shout")


class TestSourceOfTheAlert:
    """Where the alert happened (``AlertEvent.source_id``) goes to every channel as plain data in the outbound
    metadata; an alert without a source leaves no key. A stand-in channel receives what ``announce_to_channel``
    builds."""

    def test_the_channel_gets_the_source_in_its_metadata(self, monkeypatch):
        (outbound,) = _received_on_standin(monkeypatch, _ev(source_id="cam/office"))
        assert outbound.metadata[SOURCE_METADATA_KEY] == "cam/office"
        json.dumps(outbound.metadata)       # plain data: serialisable

    def test_an_alert_without_a_source_leaves_no_key(self, monkeypatch):
        (outbound,) = _received_on_standin(monkeypatch, _ev(source_id=""))
        assert SOURCE_METADATA_KEY not in outbound.metadata
