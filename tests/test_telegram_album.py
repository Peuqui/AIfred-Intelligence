"""Telegram-Zustellung der Anhänge einer Nachricht (``OutboundMessage.attachments``): mehrere gehen als Album
(Caption am ersten), einer als eigene Nachricht, der Rest des Textes als Text. Die Beschriftung eines Films (die
Teile eines zu großen) kommt aus dem Anhang selbst (``Attachment.label``), der Kanal kennt keine Kamera."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import aifred.plugins.channels.telegram_channel as tg
from aifred.lib.envelope import Attachment
from aifred.lib.video_split import split_video
from video_fixtures import make_video


class _FakeBot:
    """Zeichnet die Sendeaufrufe auf; ``async with bot`` wie beim echten Bot."""

    def __init__(self) -> None:
        self.groups: list[list] = []
        self.photos: list[dict] = []
        self.videos: list[dict] = []
        self.documents: list[dict] = []
        self.texts: list[str] = []
        self.order: list[str] = []  # "video <file>" / "text" in the order they went out
        self._next_id = 100

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    def _msg(self):
        self._next_id += 1
        return SimpleNamespace(message_id=self._next_id)

    async def send_media_group(self, chat_id, media):
        self.groups.append(list(media))
        return [self._msg() for _ in media]

    async def send_video(self, chat_id, video, caption, filename, supports_streaming=False):
        self.videos.append({"caption": caption, "streaming": supports_streaming, "filename": filename})
        self.order.append(f"video {filename}")
        return self._msg()

    async def send_photo(self, chat_id, photo, caption, filename):
        self.photos.append({"caption": caption, "filename": filename})
        return self._msg()

    async def send_document(self, chat_id, document, caption, filename):
        self.documents.append({"caption": caption, "filename": filename})
        return self._msg()

    async def send_message(self, chat_id, text):
        self.texts.append(text)
        self.order.append("text")
        return self._msg()


def _images(tmp_path, count: int) -> list[str]:
    paths = []
    for index in range(count):
        path = tmp_path / f"frame{index}.jpg"
        path.write_bytes(b"\xff\xd8\xff\xd9")
        paths.append(str(path))
    return paths


def _files(*paths: str | Path) -> list[Attachment]:
    """Attachments labelled by their file name."""
    return [Attachment(str(path), Path(path).stem) for path in paths]


def _deliver(tmp_path, bot: _FakeBot, text: str, attachments: list[Attachment] | None = None) -> list[int]:
    channel = tg.TelegramChannel()
    with patch.object(tg, "_MSGLOG_FILE", tmp_path / "msglog.json"):
        return asyncio.run(channel._deliver(bot, 1, text, attachments or []))


class TestAlbum:
    def test_chapter_frames_go_out_as_one_album_in_order(self, tmp_path):
        bot = _FakeBot()
        frames = _images(tmp_path, 4)
        ids = _deliver(tmp_path, bot, "Bilanz", _files(*frames))
        assert len(bot.groups) == 1 and len(bot.groups[0]) == 4
        assert bot.groups[0][0].caption == "Bilanz"
        assert all(item.caption is None for item in bot.groups[0][1:])
        assert [item.media.filename for item in bot.groups[0]] == [f"frame{index}.jpg" for index in range(4)]
        assert len(ids) == 4
        assert bot.photos == [] and bot.texts == []

    def test_two_views_of_one_moment_go_out_as_one_album_subject_first(self, tmp_path):
        """A close-up and the wide view of the same moment (two attachments): one album in their order."""
        bot = _FakeBot()
        zoom, wide = _images(tmp_path, 2)
        _deliver(tmp_path, bot, "Hauseingang", _files(zoom, wide))
        assert [[item.media.filename for item in group] for group in bot.groups] == [["frame0.jpg", "frame1.jpg"]]
        assert bot.groups[0][0].caption == "Hauseingang"

    def test_long_text_overflows_into_text_messages(self, tmp_path):
        bot = _FakeBot()
        frames = _images(tmp_path, 2)
        _deliver(tmp_path, bot, "x" * 1500, _files(*frames))
        assert len(bot.groups[0][0].caption) == 1024
        assert "".join(bot.texts) == "x" * (1500 - 1024)

    def test_more_than_ten_go_out_as_several_albums_none_left_out(self, tmp_path):
        """Telegram takes at most ten files per album: the rest follows in the next one (before 5c-2c the album was
        cut at ten and the rest was dropped)."""
        bot = _FakeBot()
        _deliver(tmp_path, bot, "Bilanz", _files(*_images(tmp_path, 13)))
        assert [len(group) for group in bot.groups] == [10, 3]
        assert bot.groups[0][0].caption == "Bilanz" and bot.groups[1][0].caption is None

    def test_a_single_frame_is_sent_as_plain_photo(self, tmp_path):
        bot = _FakeBot()
        _deliver(tmp_path, bot, "Bilanz", _files(*_images(tmp_path, 1)))
        assert bot.groups == [] and bot.photos == [{"caption": "Bilanz", "filename": "frame0.jpg"}]

    def test_missing_frames_are_skipped_not_fatal(self, tmp_path):
        bot = _FakeBot()
        frames = _images(tmp_path, 3) + [str(tmp_path / "weg.jpg")]
        _deliver(tmp_path, bot, "Bilanz", _files(*frames))
        assert len(bot.groups[0]) == 3

    def test_without_attachments_only_text(self, tmp_path):
        bot = _FakeBot()
        _deliver(tmp_path, bot, "nur Text")
        assert bot.groups == [] and bot.photos == [] and bot.texts == ["nur Text"]

    def test_a_document_goes_alone_never_into_an_album(self, tmp_path):
        """An album holds pictures and videos only: a document between pictures goes out as its own message, in its
        place (it would break the album)."""
        bot = _FakeBot()
        first, second = _images(tmp_path, 2)
        document = tmp_path / "bericht.pdf"
        document.write_bytes(b"%PDF")
        _deliver(tmp_path, bot, "Bilanz", _files(first, document, second))
        assert bot.groups == []
        assert bot.photos == [{"caption": "Bilanz", "filename": "frame0.jpg"}, {"caption": None, "filename": "frame1.jpg"}]
        assert bot.documents == [{"caption": None, "filename": "bericht.pdf"}]


def _films(tmp_path, count: int) -> list[str]:
    paths = []
    for index in range(count):
        path = tmp_path / f"film{index}.mp4"
        path.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        paths.append(str(path))
    return paths


class TestFilmAlbum:
    def test_two_films_go_out_as_one_album_of_videos(self, tmp_path):
        from telegram import InputMediaVideo

        bot = _FakeBot()
        _deliver(tmp_path, bot, "Zusammenfassung", _files(*_films(tmp_path, 2)))
        assert len(bot.groups) == 1
        assert all(isinstance(item, InputMediaVideo) for item in bot.groups[0])
        assert bot.groups[0][0].caption == "Zusammenfassung"
        assert all(item.supports_streaming for item in bot.groups[0])  # spielt im Chat ab
        assert [item.media.filename for item in bot.groups[0]] == ["film0.mp4", "film1.mp4"]

    def test_a_single_film_is_sent_as_video(self, tmp_path):
        bot = _FakeBot()
        _deliver(tmp_path, bot, "Zusammenfassung", _files(*_films(tmp_path, 1)))
        assert bot.groups == [] and bot.videos == [
            {"caption": "Zusammenfassung", "streaming": True, "filename": "film0.mp4"},
        ]

    def test_a_film_over_the_bot_limit_goes_out_in_parts(self, tmp_path):
        bot = _FakeBot()
        big = make_video(tmp_path / "Hauseingang_081500_wide.mp4", seconds=30, keyframe_every=20)
        small = make_video(tmp_path / "Hauseingang_081500_zoom.mp4", seconds=3, keyframe_every=10)
        limit = big.stat().st_size // 3
        assert small.stat().st_size < limit
        sent_parts: list[Path] = []
        part_sizes: list[int] = []

        def recording_split(*args):
            parts = split_video(*args)
            sent_parts.extend(parts)
            part_sizes.extend(part.stat().st_size for part in parts)
            return parts

        with patch.object(tg, "_UPLOAD_MAX_BYTES", limit), patch.object(tg, "split_video", side_effect=recording_split):
            ids = _deliver(tmp_path, bot, "Zusammenfassung", [Attachment(str(big), "Weitwinkel"), Attachment(str(small), "Zoom")])
        assert part_sizes[0] + small.stat().st_size > limit                # together they would be over the limit
        # The film's parts follow one another where it stands in the album, then the zoom film: the caption at the first.
        assert bot.groups == []
        total = len(part_sizes)
        assert total >= 3
        assert [(v["filename"], v["caption"]) for v in bot.videos] == [
            ("Hauseingang_081500_wide_part000.mp4", "Zusammenfassung"),
            *[(f"Hauseingang_081500_wide_part{n - 1:03d}.mp4", f"Weitwinkel – Teil {n}/{total}") for n in range(2, total + 1)],
            ("Hauseingang_081500_zoom.mp4", None),
        ]
        assert ids == [101 + n for n in range(len(bot.videos))]  # alle IDs, in Sendereihenfolge
        assert sent_parts and not any(part.exists() for part in sent_parts if part != big)  # Temp-Teile weg
        assert big.exists()

    def test_films_that_fit_alone_but_not_together_go_out_in_requests_within_the_limit(self, tmp_path):
        """22.11.2026: wide film 44.5 MB + zoom film 13.0 MB, each under the limit, went out as one album, one request
        of 57.5 MB, and Telegram answered "413 Request Entity Too Large". The limit is per request."""
        bot = _FakeBot()
        sizes = {"wide": 445, "zoom": 130}
        films = []
        for lens, size in sizes.items():
            path = tmp_path / f"Hauseingang_155938_{lens}.mp4"
            path.write_bytes(b"\0" * size)
            films.append(str(path))
        with patch.object(tg, "_UPLOAD_MAX_BYTES", 500):
            ids = _deliver(tmp_path, bot, "Zusammenfassung", _files(*films))
        assert bot.groups == []                                           # no album over the limit
        assert bot.videos == [
            {"caption": "Zusammenfassung", "streaming": True, "filename": "Hauseingang_155938_wide.mp4"},
            {"caption": None, "streaming": True, "filename": "Hauseingang_155938_zoom.mp4"},
        ]
        assert ids == [101, 102]

    def test_an_album_over_the_limit_keeps_together_what_fits_and_its_order(self, tmp_path):
        bot = _FakeBot()
        films = []
        for index, size in enumerate([200, 250, 300]):
            path = tmp_path / f"film{index}.mp4"
            path.write_bytes(b"\0" * size)
            films.append(str(path))
        with patch.object(tg, "_UPLOAD_MAX_BYTES", 500):
            _deliver(tmp_path, bot, "Zusammenfassung", _files(*films))
        assert [[item.media.filename for item in group] for group in bot.groups] == [["film0.mp4", "film1.mp4"]]
        assert bot.groups[0][0].caption == "Zusammenfassung"
        assert bot.videos == [{"caption": None, "streaming": True, "filename": "film2.mp4"}]

    def test_a_cut_film_between_whole_ones_keeps_its_place_and_the_long_text_comes_last(self, tmp_path):
        bot = _FakeBot()
        before = tmp_path / "film0.mp4"
        before.write_bytes(b"\0" * 10)
        big = make_video(tmp_path / "Garten_090000_wide.mp4", seconds=30, keyframe_every=20)
        after = tmp_path / "film2.mp4"
        after.write_bytes(b"\0" * 10)
        limit = big.stat().st_size // 3
        with patch.object(tg, "_UPLOAD_MAX_BYTES", limit):
            _deliver(tmp_path, bot, "x" * 1500, _files(before, big, after))
        names = [v["filename"] for v in bot.videos]
        assert names[0] == "film0.mp4" and names[-1] == "film2.mp4"
        assert all(name.startswith("Garten_090000_wide_part") for name in names[1:-1])
        assert bot.videos[0]["caption"] == "x" * 1024
        assert bot.videos[1]["caption"].endswith(f"Teil 1/{len(names) - 2}")  # not the first message: labelled from 1
        assert bot.texts == ["x" * (1500 - 1024)]
        assert bot.order[-2:] == ["video film2.mp4", "text"]                # the long text after the last film

    def test_a_film_that_cannot_be_split_is_not_sent_and_logged(self, tmp_path):
        bot = _FakeBot()
        films = _films(tmp_path, 2)  # keine echten Videos: ffprobe scheitert
        with patch.object(tg, "_UPLOAD_MAX_BYTES", 5), patch.object(tg.TelegramChannel, "channel_log") as log:
            _deliver(tmp_path, bot, "Zusammenfassung", _files(*films))
        assert bot.groups == [] and bot.videos == []
        assert bot.texts == ["Zusammenfassung"]
        assert any("splitting failed" in call.args[0] for call in log.call_args_list)


class TestSingleFilm:
    def test_a_film_as_the_attachment_plays_in_the_chat(self, tmp_path):
        """telegram_send with a recorded film (vigilantia_capture): a playable video, not a file to download."""
        bot = _FakeBot()
        film = tmp_path / "Hauseingang_2026-11-12_00-12-36_6s.mp4"
        film.write_bytes(b"film")
        _deliver(tmp_path, bot, "Aufnahme", _files(film))
        assert bot.videos == [{"caption": "Aufnahme", "streaming": True, "filename": film.name}]
        assert bot.photos == [] and bot.groups == []

    def test_a_single_film_over_the_bot_limit_is_sent_in_parts_labelled_as_the_attachment_says(self, tmp_path):
        """The parts carry the attachment's own label, whatever the file is called (before 5c-2c the channel read a
        camera lens out of the file name)."""
        bot = _FakeBot()
        film = make_video(tmp_path / "Garten_090000_zoom.mp4", seconds=30, keyframe_every=20)
        with patch.object(tg, "_UPLOAD_MAX_BYTES", film.stat().st_size // 3):
            ids = _deliver(tmp_path, bot, "Aufnahme", [Attachment(str(film), "Gartentor")])
        assert bot.groups == []
        assert bot.videos[0]["caption"] == "Aufnahme"
        assert bot.videos[0]["filename"] == "Garten_090000_zoom_part000.mp4"
        total = len(bot.videos)
        assert total >= 3
        assert [v["caption"] for v in bot.videos[1:]] == [f"Gartentor – Teil {n}/{total}" for n in range(2, total + 1)]
        assert ids == [101 + n for n in range(total)]
