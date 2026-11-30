"""Die Lesung einer Antwort in ein Browser-Fenster (Fake-Dienst mit WebSocket auf Loopback):
Segmente -> Playlist in Reihenfolge, Pause-Marker -> Pause-Eintrag, Regeln für den Browser-Eintrag,
Abbruch, Fehler nach dem ersten Ton."""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from fake_tts_service import (
    FakeStreamingService,
    FakeTTSService,
    audio_frame,
    catalog_row,
    error_frame,
    install_fake_service,
    keepalive_frame,
    pause_frame,
    serve_stream,
    summary_frame,
)

from aifred.lib import browser_reading, tts_client
from aifred.lib.browser_reading import BrowserReading

CATALOG = [
    catalog_row("xtts"),
    catalog_row("edge", cloud=True, needs_gpu=False),
    catalog_row("browser", browser=True, needs_gpu=False),
]
TRACE_XTTS = [{"entry": "xtts", "outcome": "spoke", "reason": None, "detail": ""}]


class Page:
    """What the browser would get: the playlist pushes, the toasts, the debug lines."""

    def __init__(self) -> None:
        self.playlist: list[tuple[str, dict[str, Any]]] = []
        self.toasts: list[tuple[str, str]] = []
        self.report: list[str] = []
        self.first_outputs = 0

    def push(self, session_id: str, kind: str, **fields: Any) -> None:
        assert session_id == "s1"
        self.playlist.append((kind, fields))

    def first_output(self) -> None:
        self.first_outputs += 1

    def reading(self) -> BrowserReading:
        return BrowserReading(
            session_id="s1", voice="aifred", label="AIfred", language="de", ui_language="de", push=self.push,
            report=self.report.append, notify=lambda kind, message: self.toasts.append((kind, message)),
            on_first_output=self.first_output,
        )


def kinds(page: Page) -> list[str]:
    return [kind for kind, _ in page.playlist]


async def read(page: Page, chunks: list[str], *, between: Callable[[], Any] | None = None) -> BrowserReading:
    reading = page.reading()
    reading.start()
    for chunk in chunks:
        reading.feed(chunk)
        await asyncio.sleep(0.05)
        if between is not None:
            between()
    reading.finish()
    await asyncio.wait_for(reading.wait(), timeout=10)
    return reading


@pytest.fixture
def fake():
    return FakeTTSService(CATALOG)


def served(monkeypatch, tmp_path, fake, stream, listed):
    return serve_stream(monkeypatch, tmp_path, fake, stream, listed=listed)


class TestThroughTheService:
    def test_segments_come_to_the_playlist_in_order_with_pauses_and_without_keepalives(self, monkeypatch, tmp_path, fake):
        monkeypatch.setattr(browser_reading, "BROWSER_PARAGRAPH_PAUSE_MS", 500)
        stream = FakeStreamingService(
            after_text=[[audio_frame(b"one"), keepalive_frame(), pause_frame(500), audio_frame(b"two")]],
            after_finish=[audio_frame(b"three"), summary_frame(TRACE_XTTS)],
        )

        async def scenario() -> tuple[Page, BrowserReading]:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts", "browser"]):
                page = Page()
                return page, await read(page, ["Erster Absatz. ", "Zweiter ", "Absatz."])

        page, reading = asyncio.run(scenario())
        assert kinds(page) == ["tts", "tts_pause", "tts", "tts", "tts_end"]
        assert page.playlist[1][1] == {"ms": 500}
        assert [(tmp_path / fields["url"].rsplit("/", 1)[-1]).read_bytes() for kind, fields in page.playlist if kind == "tts"] == [
            b"one", b"two", b"three",
        ]
        assert reading.audio_urls == [fields["url"] for kind, fields in page.playlist if kind == "tts"]
        assert page.first_outputs == 1
        assert page.toasts == []
        assert reading.note == "XTTS · Mini"

    def test_the_request_carries_the_entries_above_the_browser_the_voices_and_the_pause(
        self, monkeypatch, tmp_path, fake,
    ):
        monkeypatch.setattr(browser_reading, "BROWSER_PARAGRAPH_PAUSE_MS", 300)
        stream = FakeStreamingService(after_finish=[audio_frame(b"x"), summary_frame(TRACE_XTTS)])

        async def scenario() -> None:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts", "browser", "edge"]):
                await read(Page(), ["Ein Satz."])

        asyncio.run(scenario())
        head = stream.started
        # the entry BEHIND the browser (edge) is never reached: it does not go to the service
        assert head["engines"] == [{"engine": "xtts", "unit": "sentence", "host": None}]
        assert head["paragraph_pause_ms"] == 300
        assert head["language"] == "de"
        assert head["voices"] == {"xtts": {"voice": "Alice", "speed": 1.0, "pitch": 1.0}}
        assert stream.texts == ["Ein Satz."]

    def test_only_aifreds_own_content_is_filtered_across_chunk_borders(self, monkeypatch, tmp_path, fake):
        stream = FakeStreamingService(after_finish=[audio_frame(b"x"), summary_frame(TRACE_XTTS)])
        chunks = ["Vorher <thi", "nk>geheime Gedan", "ken</think> Danach **fett** (ST", "T: 2.5s) und weiter."]

        async def scenario() -> None:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts"]):
                await read(Page(), chunks)

        asyncio.run(scenario())
        sent = "".join(stream.texts)
        assert "geheim" not in sent and "STT" not in sent
        assert sent.split() == ["Vorher", "Danach", "**fett**", "und", "weiter."]  # Markdown is the service's business

    def test_the_text_goes_to_the_service_while_the_reply_is_still_being_written(self, monkeypatch, tmp_path, fake):
        stream = FakeStreamingService(
            after_text=[[audio_frame(b"early")]], after_finish=[summary_frame(TRACE_XTTS)],
        )

        async def scenario() -> list[str]:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts"]):
                page = Page()
                reading = page.reading()
                reading.start()
                reading.feed("Erster Satz ist da. ")
                await asyncio.sleep(0.5)
                early = kinds(page)  # nothing finished yet, the sound is already on the playlist
                reading.feed("Rest.")
                reading.finish()
                await asyncio.wait_for(reading.wait(), timeout=10)
                return early

        assert asyncio.run(scenario()) == ["tts"]


class TestBrowserEntry:
    def test_the_browser_as_topmost_entry_speaks_sentence_by_sentence_and_the_service_is_not_asked(
        self, monkeypatch, tmp_path, fake,
    ):
        stream = FakeStreamingService()

        async def scenario() -> Page:
            async with served(monkeypatch, tmp_path, fake, stream, ["browser", "xtts"]):
                page = Page()
                await read(page, ["Das ist der erste Satz. Das ", "ist der zweite **fette** Satz. Der Rest bleibt"])
                return page

        page = asyncio.run(scenario())
        assert stream.started == {}  # no connection to the service
        assert kinds(page) == ["tts_speak"] * 3 + ["tts_end"]
        spoken = [fields["utterance"] for kind, fields in page.playlist if kind == "tts_speak"]
        assert [u["text"] for u in spoken] == [
            "Das ist der erste Satz.", "Das ist der zweite fette Satz.", "Der Rest bleibt.",
        ]
        assert spoken[0]["language"] == "de" and spoken[0]["rate"] == 1.0
        assert page.toasts == []

    def test_a_date_with_a_month_is_no_sentence_end(self, monkeypatch, tmp_path, fake):
        """The browser cuts with the TTS-Suite's cutter, whatever the pieces: "30. November" stays in one unit."""
        stream = FakeStreamingService()

        async def scenario() -> Page:
            async with served(monkeypatch, tmp_path, fake, stream, ["browser"]):
                page = Page()
                await read(page, ["Es ist der 30. Nov", "ember 2026. Weiter geht es morgen."])
                return page

        page = asyncio.run(scenario())
        assert [fields["utterance"]["text"] for kind, fields in page.playlist if kind == "tts_speak"] == [
            "Es ist der 30. November 2026.", "Weiter geht es morgen.",
        ]

    def test_a_very_short_closing_sentence_goes_with_its_predecessor(self, monkeypatch, tmp_path, fake):
        """As in the service: the engines hallucinate on one-word sentences, so a short ending is joined."""
        stream = FakeStreamingService()

        async def scenario() -> Page:
            async with served(monkeypatch, tmp_path, fake, stream, ["browser"]):
                page = Page()
                await read(page, ["Das ist der erste Satz. Ja."])
                return page

        page = asyncio.run(scenario())
        assert [fields["utterance"]["text"] for kind, fields in page.playlist if kind == "tts_speak"] == [
            "Das ist der erste Satz. Ja.",
        ]

    def test_the_unit_paragraph_gives_one_utterance_per_paragraph(self, monkeypatch, tmp_path, fake):
        stream = FakeStreamingService()

        async def scenario() -> Page:
            async with served(monkeypatch, tmp_path, fake, stream, ["browser"]) as settings:
                settings["tts_toggles_per_engine"] = {"browser": {"unit": "paragraph"}}
                page = Page()
                await read(page, ["Eins hier.\r\n\r\nZwei hier\n\n", "Drei halb"])
                return page

        page = asyncio.run(scenario())
        assert [fields["utterance"]["text"] for kind, fields in page.playlist if kind == "tts_speak"] == [
            "Eins hier.", "Zwei hier", "Drei halb",
        ]

    def test_a_paragraph_is_spoken_only_when_its_blank_line_has_come(self, monkeypatch, tmp_path, fake):
        stream = FakeStreamingService()

        async def scenario() -> tuple[list[str], list[str]]:
            async with served(monkeypatch, tmp_path, fake, stream, ["browser"]) as settings:
                settings["tts_toggles_per_engine"] = {"browser": {"unit": "paragraph"}}
                page = Page()
                reading = page.reading()
                reading.start()
                reading.feed("Noch kein Absatzende hier")
                await asyncio.sleep(0.3)
                before = kinds(page)
                reading.finish()
                await asyncio.wait_for(reading.wait(), timeout=10)
                return before, kinds(page)

        before, after = asyncio.run(scenario())
        assert before == []
        assert after == ["tts_speak", "tts_end"]

    def test_the_unit_whole_gives_one_utterance_at_the_end(self, monkeypatch, tmp_path, fake):
        stream = FakeStreamingService()

        async def scenario() -> Page:
            async with served(monkeypatch, tmp_path, fake, stream, ["browser"]) as settings:
                settings["tts_toggles_per_engine"] = {"browser": {"unit": "whole"}}
                page = Page()
                await read(page, ["Erster Satz ist da. Zweiter Satz ist da."])
                return page

        page = asyncio.run(scenario())
        assert kinds(page) == ["tts_speak", "tts_end"]

    def test_the_service_fails_before_the_first_sound_then_the_browser_speaks_everything(
        self, monkeypatch, tmp_path, fake,
    ):
        stream = FakeStreamingService(on_start=[error_frame("no_engine", "nobody can speak")])

        async def scenario() -> tuple[Page, BrowserReading]:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts", "browser"]):
                page = Page()
                reading = await read(page, ["Der erste Satz ist lang genug. ", "Der zweite Satz auch. ", "Und noch ein dritter."])
                return page, reading

        page, reading = asyncio.run(scenario())
        assert kinds(page) == ["tts_speak"] * 3 + ["tts_end"]
        assert [fields["utterance"]["text"] for kind, fields in page.playlist if kind == "tts_speak"] == [
            "Der erste Satz ist lang genug.", "Der zweite Satz auch.", "Und noch ein dritter.",
        ]
        assert reading.audio_urls == []
        assert [kind for kind, _ in page.toasts] == ["warning"]
        assert "nobody can speak" in page.toasts[0][1]

    def test_the_service_fails_after_finish_but_before_the_first_sound_then_the_browser_speaks(
        self, monkeypatch, tmp_path, fake,
    ):
        """Unit "whole" at the service: the error comes only after the text is complete."""
        stream = FakeStreamingService(after_finish=[error_frame("no_engine", "late")])

        async def scenario() -> Page:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts", "browser"]):
                page = Page()
                await read(page, ["Ein einziger langer Satz ist alles."])
                return page

        page = asyncio.run(scenario())
        assert kinds(page) == ["tts_speak", "tts_end"]

    def test_the_service_cannot_be_started_then_the_browser_speaks(self, monkeypatch, tmp_path, fake):
        monkeypatch.setattr(tts_client, "_systemctl_start", lambda: (1, "no unit"))

        async def scenario() -> Page:
            install_fake_service(monkeypatch, tmp_path, fake, listed=["xtts", "browser"], base_url="http://127.0.0.1:9")
            monkeypatch.setattr(tts_client.TTSClient, "_is_up", lambda self: False)
            page = Page()
            await read(page, ["Nichts geht, aber der Browser spricht."])
            return page

        page = asyncio.run(scenario())
        assert kinds(page) == ["tts_speak", "tts_end"]
        assert page.toasts[0][0] == "warning"

    def test_without_a_browser_entry_a_failure_before_the_first_sound_is_shown_not_hidden(
        self, monkeypatch, tmp_path, fake,
    ):
        stream = FakeStreamingService(on_start=[error_frame("no_engine", "nobody can speak")])

        async def scenario() -> Page:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts"]):
                page = Page()
                await read(page, ["Ein Satz, den niemand spricht."])
                return page

        page = asyncio.run(scenario())
        assert page.playlist == []
        assert [kind for kind, _ in page.toasts] == ["error"]

    def test_nothing_switched_on_is_shown(self, monkeypatch, tmp_path, fake):
        stream = FakeStreamingService()

        async def scenario() -> Page:
            async with served(monkeypatch, tmp_path, fake, stream, []):
                page = Page()
                await read(page, ["Ein Satz."])
                return page

        page = asyncio.run(scenario())
        assert page.playlist == []
        assert [kind for kind, _ in page.toasts] == ["error"]


class TestBreakOffAndAbort:
    def test_a_reading_aborted_for_the_gpu_is_said_and_not_taken_over_by_the_browser(self, monkeypatch, tmp_path, fake):
        """A forced GPU release (GPU-Orc before a load) ends the reading: the browser does not speak instead,
        as in the service itself, and the toast says why."""
        stream = FakeStreamingService(on_start=[error_frame("reading_aborted", "the GPU is needed: loading 'm'")])

        async def scenario() -> Page:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts", "browser"]):
                page = Page()
                await read(page, ["Ein Satz, den der Browser nicht übernimmt."])
                return page

        page = asyncio.run(scenario())
        assert page.playlist == []
        assert [kind for kind, _ in page.toasts] == ["warning"]
        assert "loading 'm'" in page.toasts[0][1] and "Grafikkarte" in page.toasts[0][1]

    def test_a_break_off_after_the_first_sound_is_not_taken_over_by_the_browser(self, monkeypatch, tmp_path, fake):
        stream = FakeStreamingService(
            after_text=[[audio_frame(b"one")]], after_finish=[error_frame("no_engine", "engine died")],
        )

        async def scenario() -> tuple[Page, BrowserReading]:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts", "browser"]):
                page = Page()
                return page, await read(page, ["Erster Satz ist da. ", "Zweiter Satz kommt noch."])

        page, reading = asyncio.run(scenario())
        assert kinds(page) == ["tts", "tts_end"]  # no tts_speak: AIfred does not know what was spoken
        assert [kind for kind, _ in page.toasts] == ["error"]
        assert "engine died" in page.toasts[0][1]
        assert reading.audio_urls and len(reading.audio_urls) == 1

    def test_abort_closes_the_stream(self, monkeypatch, tmp_path, fake):
        stream = FakeStreamingService(after_text=[[audio_frame(b"one")]])

        async def scenario() -> bool:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts"]):
                page = Page()
                reading = page.reading()
                reading.start()
                reading.feed("Ein Satz, der noch nicht zu Ende ist. ")
                await asyncio.sleep(0.5)
                reading.abort()
                await asyncio.wait_for(reading.wait(), timeout=5)
                await asyncio.wait_for(stream.closed.wait(), timeout=5)
                return stream.finished

        assert asyncio.run(scenario()) is False  # the service saw the connection close, no "finish" came

    def test_an_aborted_reading_that_sounded_tells_the_page_it_is_over(self, monkeypatch, tmp_path, fake):
        """The page keeps a reading as running until tts_end (the player stays between two sentences): an aborted
        one that had sounded must end it too, or the player would stay forever."""
        stream = FakeStreamingService(after_text=[[audio_frame(b"one")]])

        async def scenario() -> Page:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts"]):
                page = Page()
                reading = page.reading()
                reading.start()
                reading.feed("Ein Satz, der noch nicht zu Ende ist. ")
                for _ in range(50):
                    if page.playlist:
                        break
                    await asyncio.sleep(0.1)
                reading.abort()
                await asyncio.wait_for(reading.wait(), timeout=5)
                return page

        page = asyncio.run(scenario())
        assert kinds(page) == ["tts", "tts_end"]

    def test_text_after_the_end_of_the_reading_is_ignored(self, monkeypatch, tmp_path, fake):
        stream = FakeStreamingService(on_start=[error_frame("no_engine", "nope")])

        async def scenario() -> None:
            async with served(monkeypatch, tmp_path, fake, stream, ["xtts"]):
                page = Page()
                reading = page.reading()
                reading.start()
                reading.feed("Ein Satz ist da. ")
                await asyncio.wait_for(reading.wait(), timeout=5)
                reading.feed("Spät.")
                reading.finish()

        asyncio.run(scenario())
