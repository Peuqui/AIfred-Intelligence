"""Helpers of the camera side: where its pictures and films lie, the settings of a camera (resolution, briefing,
alias, label), the overlay burned into its stills, and small JPEG helpers of its pipeline.

Split off ``vision_utils`` (whose rest serves the image description of the chat); it moves into the camera plugin in a
later step.
"""

import logging
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from ....lib.config import VIGILANTIA_DIR, VISION_THUMB_JPEG_QUALITY

# Camera images live under data/vigilantia/ (config.VIGILANTIA_DIR), each kind in a folder of its own, served at
# /_upload/vigilantia/<folder>/… (the plugin reports them, upload_folders):
#   toolcall/<session>/ — on-demand camera captures (vigilantia_capture / vigilantia_analyze).
#   motion/<cam>/<date>/ — background motion frames, session-free (written by the watcher, age-pruned).
#   photos/<cam>/<date>/ — full-resolution photos of the live view.
# Only these folders are served: the rest of data/vigilantia/ (the database with the persons' face embeddings, the
# face crops, the live view's settings, the detector's model) is never reachable under /_upload/vigilantia/ and never
# a channel's attachment.
VIGILANTIA_URL = "/_upload/vigilantia"
TOOLCALL_IMAGES_DIR: Path = VIGILANTIA_DIR / "toolcall"
MOTION_DIR: Path = VIGILANTIA_DIR / "motion"
PHOTOS_DIR: Path = VIGILANTIA_DIR / "photos"
# Burst films (one per lens, made at the end of a burst) and films a tool recorded on request.
# Both: <dir>/<source with "/" as "_">/<date>/<name>.mp4 (age-pruned like the motion frames).
FILMS_DIR: Path = VIGILANTIA_DIR / "films"
RECORDINGS_DIR: Path = VIGILANTIA_DIR / "recordings"

logger = logging.getLogger(__name__)


# ============================================================
# Per-source vision configuration helpers
# ============================================================
# Single point of truth for "what does this camera want?". Reads from
# vision_store.sources.settings_json, so the Live-Preview popup (UI-side)
# and the vigilantia_capture / vigilantia_analyze tools (LLM-side) share one
# persistent per-camera configuration — change it in the popup, the
# tools pick it up immediately.


def resolve_source_resolution(
    source_id: str, width: int = 0, height: int = 0
) -> tuple[int, int]:
    """Effective ``(width, height)`` for a frame capture from this source.

    Priority:
    1. Explicit ``width AND height`` arguments — caller forced a value.
    2. Persisted per-source resolution from vision_store.sources
       (``settings_json.resolution`` as ``"WIDTHxHEIGHT"`` string).
    3. ``(0, 0)`` → let cv2 / V4L2 pick its driver default.

    Single-source-of-truth for both the HTTP endpoints in api.py and
    the plugin tools in plugins/tools/vigilantia/.
    """
    if width > 0 and height > 0:
        return width, height
    try:
        from .vision_store import VisionStore
        store = VisionStore()
        info = store.get_source(source_id)
    except sqlite3.Error:  # busy database: resolution unknown
        return 0, 0
    if not info:
        return 0, 0
    res = (info.get("settings") or {}).get("resolution")
    if not isinstance(res, str) or "x" not in res:
        return 0, 0
    try:
        w_str, h_str = res.lower().split("x", 1)
        return int(w_str), int(h_str)
    except (ValueError, TypeError):
        return 0, 0


def is_grayscale_image(jpeg_bytes: bytes) -> bool:
    """True, wenn das Bild (nahezu) monochrom ist — typisch für Infrarot-
    Nachtaufnahmen. Kamera-agnostisch über die mittlere Farbsättigung
    (HSV) eines verkleinerten Thumbnails statt über Hersteller-Flags.
    Best-effort: nicht dekodierbar → False."""
    try:
        import cv2
        import numpy as np
        arr = cv2.imdecode(np.frombuffer(jpeg_bytes, np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            return False
        small = cv2.resize(arr, (64, 64), interpolation=cv2.INTER_AREA)
        sat = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[:, :, 1]
        return float(sat.mean()) < 12.0
    except cv2.error:
        return False


def scale_jpeg(data: bytes, width: int) -> bytes:
    """Das Bild auf höchstens ``width`` Pixel Breite verkleinern (Seitenverhältnis bleibt, JPEG mit
    ``VISION_THUMB_JPEG_QUALITY``); ein schmaleres Bild kommt unverändert zurück. Die eine Stelle für den
    Endpunkt ``/vigilantia/frame?w=`` und die Vorschaubilder der Burst-Ereignisse. ``ValueError``, wenn die Bytes
    kein lesbares Bild sind."""
    import cv2
    import numpy as np
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("not a decodable image")
    if image.shape[1] <= width:
        return data
    height = max(1, int(image.shape[0] * width / image.shape[1]))
    small = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, VISION_THUMB_JPEG_QUALITY])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return buf.tobytes()


def get_source_briefing(source_id: str) -> str:
    """Das per-Kamera-VLM-Briefing (``sources.prompt_context``) — der Text,
    den der User in den Vigilantia-Quellen pflegt. SSoT für alle VLM-Pfade,
    die es dem Prompt voranstellen (Teleprompter, Alert-Beschreibung,
    Casus-/Bulk-Analyse). Leerer String, wenn Quelle unbekannt/ohne Briefing."""
    try:
        from .vision_store import VisionStore
        rec = VisionStore().get_source(source_id) if source_id else None
    except sqlite3.Error:  # busy database: no briefing
        return ""
    return str((rec or {}).get("prompt_context") or "").strip()


def resolve_source_alias(source_id: str, fallback: str = "") -> str:
    """User-chosen alias for a camera, or ``fallback`` if none set.

    Anders als die SSoT :meth:`VisionStore.source_label` fällt diese Funktion
    NICHT auf display_name/source_id zurück, sondern auf das vom Caller
    übergebene ``fallback`` — gebraucht z.B. für Datei-Slugs (fallback="cam").
    Für den user-facing Anzeigenamen (Alias > display_name > source_id) ist
    :func:`resolve_source_label` die richtige Wahl.
    """
    try:
        from .vision_store import VisionStore
        store = VisionStore()
        info = store.get_source(source_id)
    except sqlite3.Error:  # busy database: the fallback label
        return fallback
    if not info:
        return fallback
    alias = (info.get("settings") or {}).get("alias")
    if isinstance(alias, str) and alias.strip():
        return alias.strip()
    return fallback


def resolve_source_label(source_id: str) -> str:
    """User-facing Anzeigename einer Kamera über die SSoT
    :meth:`VisionStore.source_label` (Alias > display_name > source_id).
    Eine Stelle, eine Reihenfolge — für alles, was dem Nutzer/LLM eine
    Kamera benennt (Tool-Ergebnisse, Alerts, UI). Fällt bei Fehler auf die
    source_id zurück, damit nie ein leerer Name entsteht."""
    try:
        from .vision_store import VisionStore
        rec = VisionStore().get_source(source_id)
        if rec:
            return VisionStore.source_label(rec)
    except Exception as exc:  # noqa: BLE001 — without a label the ID has to do
        logger.debug(f"No label for source {source_id}: {exc}")
    return source_id


def resolve_source_id(name_or_id: str) -> str:
    """Echte ``source_id`` aus einer LLM-Angabe auflösen — Gegenrichtung zu
    :func:`resolve_source_label`.

    LLMs übergeben statt der technischen id (``cam/rtsp_reolink``) gern den
    Anzeigenamen aus dem Tool-Ergebnis („Büro", „Hauseingang"). Ohne
    Auflösung scheitern downstream-Lookups (Kamera-Briefing, Event-Logging)
    still. Reihenfolge: exakte id > Alias > display_name (beides
    case-insensitive). Kein Treffer → Eingabe unverändert zurück, der
    Caller behält sein bisheriges Verhalten."""
    if not name_or_id:
        return name_or_id
    try:
        from .vision_store import VisionStore
        store = VisionStore()
        records = store.list_sources()
    except sqlite3.Error:  # busy database: the name as given
        return name_or_id
    wanted = name_or_id.strip().lower()
    for rec in records:
        if str(rec.get("source_id", "")).lower() == wanted:
            return str(rec["source_id"])
    for rec in records:
        alias = ((rec.get("settings") or {}).get("alias") or "").strip().lower()
        if alias and alias == wanted:
            return str(rec["source_id"])
    for rec in records:
        if str(rec.get("display_name", "")).strip().lower() == wanted:
            return str(rec["source_id"])
    return name_or_id


def slugify_for_filename(text: str, fallback: str = "cam") -> str:
    """Short, filesystem-safe slug from a camera alias for a filename prefix.
    Keeps unicode word chars (umlauts ok), collapses the rest to single
    underscores. Empty → fallback."""
    slug = re.sub(r"[^\w-]+", "_", (text or "").strip()).strip("_")
    return slug or fallback


def source_overlay_label(source_id: str) -> str:
    """»Name (Aufstellort)« for a camera source: alias/display-name, plus the
    position in parentheses when set. Shared by the burned-in snapshot overlay
    and the live-tile captions, so the labelling rule lives in one place.
    Read fresh (no cache) so a rename takes effect immediately."""
    try:
        from .vision_store import VisionStore
        stored = VisionStore().get_source(source_id) or {}
        settings = stored.get("settings") or {}
        name = str(
            settings.get("alias") or stored.get("display_name") or source_id
        ).strip()
        pos = str(stored.get("position") or "").strip()
        return f"{name} ({pos})" if pos else name
    except sqlite3.Error as e:
        logger.debug("source_overlay_label lookup failed for %s: %s", source_id, e)
        return source_id


# DejaVuSans-Bold is present on the box and reads well on the overlay pill.
# Falls back to PIL's bitmap default if the TTF ever goes missing.
_OVERLAY_FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def annotate_frame(
    image_bytes: bytes,
    label: str,
    *,
    timestamp: datetime | None = None,
) -> bytes:
    """Burn a documentation overlay into a JPEG frame.

    Draws a semi-transparent pill — sized to the text, bottom-left — with
    ``label`` (camera name, plus location in parentheses) and, for captured
    stills, the moment of capture as ``YYYY-MM-DD HH:MM:SS``. The pill hugs
    the text; it is NOT a full-width footer.

    Returns new JPEG bytes; on any failure returns the input unchanged — the
    overlay is documentation, never worth losing the frame over. Apply only
    to STORED / displayed snapshots, never to the motion-detection or VLM
    input, which must stay clean.
    """
    if not label and timestamp is None:
        return image_bytes
    try:
        import io

        from PIL import Image, ImageDraw, ImageFont

        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        text = label or ""
        if timestamp is not None:
            # Millisekunden mit einbrennen — Burst-Frames liegen nur
            # ~500 ms auseinander und wären sonst im Film-Durchblättern
            # nicht unterscheidbar (gleiche Sekunde, "identischer" Stempel).
            stamp = (
                timestamp.strftime("%Y-%m-%d %H:%M:%S")
                + f".{timestamp.microsecond // 1000:03d}"
            )
            text = f"{text}  {stamp}" if text else stamp

        # Font size scales with image height so it stays readable on a 480p
        # still as well as a 1080p capture.
        font_size = max(13, img.height // 36)
        font: Any
        try:
            font = ImageFont.truetype(_OVERLAY_FONT_PATH, font_size)
        except OSError:
            font = ImageFont.load_default()

        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        pad = max(4, font_size // 3)
        margin = max(6, font_size // 2)
        tb = draw.textbbox((0, 0), text, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        x0, y1 = margin, img.height - margin
        x1, y0 = x0 + tw + 2 * pad, y1 - th - 2 * pad
        box = [x0, y0, x1, y1]
        try:
            draw.rounded_rectangle(box, radius=max(4, pad), fill=(0, 0, 0, 140))
        except (AttributeError, TypeError):  # very old Pillow → square pill
            draw.rectangle(box, fill=(0, 0, 0, 140))
        # textbbox offsets (tb[0]/tb[1]) can be non-zero — subtract them so
        # the glyphs sit centred inside the pill.
        draw.text(
            (x0 + pad - tb[0], y0 + pad - tb[1]),
            text, font=font, fill=(255, 255, 255, 235),
        )

        out = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        buf = io.BytesIO()
        out.save(buf, format="JPEG", quality=90)
        return buf.getvalue()
    except (OSError, ValueError) as e:  # PIL could not draw: the frame goes out unannotated
        logger.warning("annotate_frame failed: %s", e)
        return image_bytes


def jpeg_size(image_bytes: bytes) -> tuple[int, int]:
    """``(width, height)`` of a JPEG, from its header (nothing is decoded)."""
    import io

    from PIL import Image

    with Image.open(io.BytesIO(image_bytes)) as image:
        return image.size


def film_source_dir(root: Path, source_id: str) -> Path:
    """The folder of a source's films below ``root`` (``FILMS_DIR`` or ``RECORDINGS_DIR``)."""
    return root / source_id.replace("/", "_")


def cluster_film_files(source_id: str, cluster_id: str) -> list[Path]:
    """The burst films of one happening (one per lens and burst, ``<cluster>_<HHMMSS>_<lens>.mp4``), whatever day folder they are in."""
    return sorted(film_source_dir(FILMS_DIR, source_id).glob(f"*/{cluster_id}_*.mp4"))
