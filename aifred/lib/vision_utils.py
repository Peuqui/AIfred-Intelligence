"""
Vision/Image Processing Utilities

Multi-backend vision model detection and image handling for AIfred Intelligence.
Supports Ollama, llama.cpp (via llama-swap), and vLLM backends.
"""

import json
import logging
import re
import shlex
from datetime import datetime
from pathlib import Path

# The camera's folders are still in the path tables below (get_image_url, url_to_file_path,
# resolve_outbound_attachment, cleanup_session_images) until the camera plugin reports them itself.
from .camera_utils import TOOLCALL_IMAGES_DIR, VIGILANTIA_DIR
from .config import DATA_DIR, LLAMASWAP_BACKENDS
from .logging_utils import log_message
from .session_storage import SESSION_ID_RE
from .user_error import Invalid

# Session images of the chat live under data/upload/images/<session>/ (mobile camera + file picker), served via
# /_upload/images/...; the camera's pictures under camera_utils.VIGILANTIA_DIR.
UPLOAD_IMAGES_DIR: Path = DATA_DIR / "upload" / "images"

logger = logging.getLogger(__name__)


def _safe_session_dir(base_dir: Path, session_id: str) -> Path | None:
    """Return ``base_dir/session_id`` if session_id is well-formed and the
    resolved path stays under ``base_dir``, else None (path-traversal-safe)."""
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
        return None
    root = base_dir.resolve()
    candidate = (base_dir / session_id).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def filename_timestamp(dt: datetime) -> str:
    """Readable, filesystem-safe timestamp for image filenames:
    ``YYYY-MM-DD_HH-MM-SS_mmm`` (millisecond precision — enough to keep burst
    frames distinct, far less cryptic than raw microseconds)."""
    return dt.strftime("%Y-%m-%d_%H-%M-%S") + f"_{dt.microsecond // 1000:03d}"


# What filename_timestamp writes, joined to the end of a name's stem by "_".
_FILENAME_TIMESTAMP_SUFFIX = re.compile(r"_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_\d{3}$")


def upload_stem(name: str) -> str:
    """The stem an upload was saved under, without the timestamp ``save_session_upload`` added: an
    edited image is saved again under its stem, so its name does not grow with every edit."""
    return _FILENAME_TIMESTAMP_SUFFIX.sub("", Path(name).stem)


_llamaswap_ids_cache: set[str] = set()
_native_vision_cache: set[str] = set()
_native_vision_cache_mtime: float = -1.0


def _vllm_rejects_images(args: list[str]) -> bool:
    """Sets ``--limit-mm-per-prompt`` the image limit to 0? vLLM then rejects
    every image, even though the checkpoint carries a vision encoder.

    vLLM accepts the limit as a number (``{"image": 0}``) or as options
    (``{"image": {"count": 0, …}}``); a missing ``image`` key means vLLM's
    default, images allowed.
    """
    flag = "--limit-mm-per-prompt"
    if flag not in args or args.index(flag) + 1 >= len(args):
        return False
    limits: dict[str, object] = json.loads(args[args.index(flag) + 1])
    image = limits.get("image")
    count: object = image.get("count") if isinstance(image, dict) else image
    return count == 0


def _entry_has_native_vision(full_cmd: str) -> bool:
    """Loads this llama-swap cmd a vision encoder alongside the LLM and
    takes images?

    llama.cpp: ``--mmproj``. vLLM: the ``--model`` checkpoint carries a
    vision encoder, and neither ``--language-model-only`` nor an image limit
    of 0 switches it off.
    """
    if "--mmproj" in full_cmd:
        return True
    if "--language-model-only" in full_cmd:
        return False
    args = shlex.split(full_cmd)
    if _vllm_rejects_images(args):
        return False
    if "--model" not in args or args.index("--model") + 1 >= len(args):
        return False
    checkpoint = Path(args[args.index("--model") + 1])
    if not (checkpoint / "config.json").is_file():
        return False
    from .calibration.vllm_model_meta import checkpoint_has_vision
    return checkpoint_has_vision(checkpoint)


def _refresh_native_vision_cache() -> None:
    """mtime-cached against the config file — called per-model in dropdown
    filter loops, so re-parsing the YAML every time would be wasteful."""
    global _llamaswap_ids_cache, _native_vision_cache, _native_vision_cache_mtime
    from .config import LLAMASWAP_CONFIG_PATH
    try:
        mtime = LLAMASWAP_CONFIG_PATH.stat().st_mtime
    except OSError:
        _llamaswap_ids_cache, _native_vision_cache = set(), set()
        return
    if mtime != _native_vision_cache_mtime:
        from .calibration import parse_llamaswap_config
        cfg = parse_llamaswap_config(LLAMASWAP_CONFIG_PATH)
        _llamaswap_ids_cache = set(cfg)
        _native_vision_cache = {
            mid for mid, info in cfg.items()
            if _entry_has_native_vision(str(info.get("full_cmd") or ""))
        }
        _native_vision_cache_mtime = mtime


def has_native_vision(model_name: str) -> bool:
    """True if the model's llama-swap entry loads its own vision encoder
    (llama.cpp and vLLM alike) — it describes images itself, no side-channel
    VLM needed. A model of another machine (``<machine>/<model>``) is only ever
    chosen when that machine's llama-swap reports it as seeing
    (``remote_describers.seeing_models``), so its qualified id sees."""
    from .remote_describers import split
    if split(model_name) is not None:
        return True
    _refresh_native_vision_cache()
    return model_name in _native_vision_cache


def strip_variant_suffixes(model_name: str) -> str:
    """Basis-Modell-Id ohne llama-swap-Varianten-Suffixe.

    ``Qwen3.8-27B-…-tts-qwen3local-vlm-qwen3vl4b-speed`` → ``Qwen3.8-27B-…``.
    Nötig überall, wo aufgelöste Profil-Ids (resolve_variant_suffix) auf
    Eigenschaften des BASIS-Modells geprüft werden — z.B. enthält das
    Suffix ``-vlm-qwen3vl4b`` das Muster „vl" und ließe die
    Namens-Heuristik der Vision-Erkennung fehlzünden. Dasselbe gilt fuer
    das vLLM-Suffix ``-vllm``: Es traegt die Zeichenfolge „vl" und liess
    JEDEN vLLM-Eintrag als vision-faehig gelten — auch reine Textmodelle
    wie Qwen3-235B-A22B (gesehen 2026-09-01).
    """
    for marker in ("-tts-", "-vlm-", "-speed", "-visiond", "-vllm"):
        idx = model_name.find(marker)
        if idx > 0:
            model_name = model_name[:idx]
    return model_name


def is_vision_model_sync(model_name: str) -> bool:
    """
    Synchronous vision model detection (for UI filtering).

    llama-swap entries (llama.cpp and vLLM) are decided by what their cmd
    actually loads (:func:`has_native_vision`) — a name like "…-VL-…" says
    nothing if the entry starts without its encoder. Ids outside llama-swap
    (Ollama, cloud) fall back to name patterns (qwen3-vl, llava, …).

    Args:
        model_name: Model name (e.g., "qwen3-vl:30b" or "Qwen3.6-27B-…")

    Returns:
        True if the model supports vision input
    """
    _refresh_native_vision_cache()
    if model_name in _llamaswap_ids_cache:
        return model_name in _native_vision_cache
    return _is_vision_model_by_name(strip_variant_suffixes(model_name))


async def is_vision_model(state, model_name: str) -> bool:
    """
    Detect if model supports vision/multimodal input using backend-specific methods.

    Detection Strategy by Backend:
    1. **Ollama**: Query /api/show for model_info with .vision.* keys
    2. **llama.cpp / vLLM**: what the llama-swap entry loads (SSOT
       :func:`has_native_vision`)
    3. **Fallback**: Name-based pattern matching

    Args:
        state: RuntimeSettings (for backend_type and backend access)
        model_name: Model name (e.g., "qwen3-vl:30b" or "cpatonn/Qwen3-VL-8B")

    Returns:
        True if model has vision capabilities

    Examples:
        >>> await is_vision_model(state, "deepseek-ocr:3b")
        True  # Has .vision.* keys in Ollama model_info
        >>> await is_vision_model(state, "qwen3:8b")
        False  # Text-only model
    """
    backend_type = state.backend_type

    try:
        # === OLLAMA: Check model_info for .vision.* keys ===
        if backend_type == "ollama":
            from ..backends import BackendFactory
            from ..backends.ollama import OllamaBackend

            # Get backend instance (create if not cached)
            backend = BackendFactory.create("ollama", base_url=state.backend_url)
            if not isinstance(backend, OllamaBackend):
                logger.warning("Backend mismatch - expected Ollama")
                return _is_vision_model_by_name(model_name)

            response = await backend.client.post(
                f"{backend.base_url}/api/show",
                json={"name": model_name}
            )
            response.raise_for_status()
            data = response.json()

            # === PRIMARY: Check Ollama capabilities array (official way) ===
            # Example: {"capabilities": ["completion", "vision"]}
            capabilities = data.get('capabilities', [])
            if 'vision' in capabilities:
                logger.info(f"✅ Vision model detected (Ollama capabilities): {model_name}")
                return True

            # === FALLBACK: Check model_info for .vision.* keys ===
            # Some older models may not have capabilities but have vision keys
            model_info = data.get('model_info') or data.get('modelinfo', {})

            vision_keys = [
                '.vision.block_count',
                '.vision.image_size',
                '.vision.patch_size',
                '.sam.block_count'  # Segment Anything Model (for OCR models like DeepSeek-OCR)
            ]

            for key in model_info:
                if any(vision_key in key for vision_key in vision_keys):
                    logger.info(f"✅ Vision model detected (Ollama model_info): {model_name} has {key}")
                    return True

        elif backend_type in LLAMASWAP_BACKENDS:
            return is_vision_model_sync(model_name)

        # No vision capabilities detected by metadata
        return False

    except (ImportError, KeyError) as e:
        logger.warning(f"Could not detect vision capabilities for {model_name}: {e}")
        # For Ollama: Don't fallback to name-based detection - API is authoritative
        # For other backends: Use name-based fallback
        if backend_type == "ollama":
            return False  # Ollama API failed = assume not vision
        return _is_vision_model_by_name(model_name)


def _is_vision_model_by_name(model_name: str) -> bool:
    """
    Fallback: Detect vision models by name patterns.

    Used when metadata detection fails or backend doesn't provide metadata API.
    Less reliable than metadata detection but works across all backends.

    Args:
        model_name: Model name to check

    Returns:
        True if name matches known vision model patterns

    Note:
        Pattern list based on 2024/2025 VLM landscape research.
        See: https://github.com/gokayfem/awesome-vlm-architectures
    """
    # Comprehensive list of Vision-Language Model name patterns (2024/2025)
    vision_markers = [
        # === Generic markers ===
        'vision', 'vl', 'visual', 'vlm', 'multimodal',

        # === Qwen Vision Series ===
        'qwen-vl', 'qwen2-vl', 'qwen2.5-vl', 'qwen3-vl',

        # === LLaVA Family ===
        'llava', 'llava-next', 'llava-cot', 'llava-onevision',

        # === Meta/LLaMA Vision ===
        'llama-vision', 'llama3.2-vision', 'llama-3.2-vision',

        # === Google/Gemma Vision ===
        'gemma-vision', 'gemma3', 'paligemma', 'paligemma2',

        # === Mistral Vision ===
        'pixtral',

        # === DeepSeek Vision ===
        'deepseek-vl', 'deepseek-ocr', 'deepseek-janus', 'janus',

        # === Alibaba/InternLM Vision ===
        'internvl', 'internlm-xcomposer', 'xcomposer',

        # === Tsinghua/CogVLM ===
        'cogvlm', 'cogvlm2', 'cogagent',

        # === OpenBMB/MiniCPM Vision ===
        'minicpm-v', 'minicpm-llama3-v', 'openbmb',

        # === Microsoft Vision ===
        'phi-vision', 'phi3-vision', 'phi-3-vision', 'florence',

        # === Salesforce/BLIP ===
        'blip', 'blip2', 'blip-2', 'instructblip',

        # === Other Vision Models ===
        'moondream',           # Vikhyat Moondream
        'idefics', 'idefics2', # HuggingFace IDEFICS
        'kosmos', 'kosmos-2',  # Microsoft Kosmos
        'smolvlm',             # HuggingFace SmolVLM
        'apollo',              # Apollo VLM
        'aria',                # Rhymes AI ARIA
        'molmo',               # Allen AI Molmo
        'cambrian',            # Cambrian-1

        # === OCR/Document Models ===
        'ocr', 'docvqa', 'layoutlm', 'donut',

        # === Segment Anything ===
        'sam', 'sam2', 'segment-anything',
    ]

    model_lower = model_name.lower()
    is_vision = any(marker in model_lower for marker in vision_markers)

    if is_vision:
        # debug, not info: runs per-model in dropdown filter loops
        logger.debug(f"Vision model detected by name pattern: {model_name}")

    return is_vision


IMAGE_UPLOAD_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")


def check_image_file(filename: str) -> None:
    """An uploaded image is one of the formats the upload takes (``Invalid`` else). No size limit: every upload is
    made smaller (``save_session_upload``)."""
    if Path(filename).suffix.lower() not in IMAGE_UPLOAD_EXTENSIONS:
        raise Invalid("image_format", allowed=", ".join(IMAGE_UPLOAD_EXTENSIONS))


async def get_vision_model_capabilities(backend_url: str, model_name: str) -> tuple[bool, int | None]:
    """
    Get vision model capabilities: chat template support and context window size.

    Combines two checks in a single API call for efficiency:
    1. Chat template support (system prompts vs. simple "{{ .Prompt }}")
    2. Context window size from model metadata

    Args:
        backend_url: Ollama backend URL
        model_name: Model name to check

    Returns:
        Tuple of (supports_chat_template, context_window_size)
        - supports_chat_template: True if model has proper chat template
        - context_window_size: Context window in tokens, or None if not found

    Examples:
        >>> await get_vision_model_capabilities("http://localhost:11434", "ministral-3:8b")
        (True, 32768)  # Full chat template, 32K context
        >>> await get_vision_model_capabilities("http://localhost:11434", "deepseek-ocr:3b")
        (False, 8192)  # Simple template, 8K context
    """
    try:
        import httpx
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                f"{backend_url}/api/show",
                json={"name": model_name}
            )
            response.raise_for_status()
            data = response.json()

            # === Check 1: Chat Template Support ===
            template = data.get('template', '')
            template_normalized = template.strip()

            supports_chat_template = True  # Default: assume chat support

            if template_normalized == "{{ .Prompt }}":
                log_message(f"📋 Model {model_name}: simple template (no chat support)")
                supports_chat_template = False
            else:
                # Check for role-based markers
                chat_markers = [
                    'SYSTEM', 'INST', 'system', 'user', 'assistant',
                    '[/INST]', '<|im_start|>', '<|start_header_id|>'
                ]
                if any(marker in template for marker in chat_markers):
                    log_message(f"📋 Model {model_name}: full chat template support")
                    supports_chat_template = True
                else:
                    log_message(f"📋 Model {model_name}: unknown template, assuming no chat support")
                    supports_chat_template = False

            # === Check 2: Context Window Size ===
            num_ctx = None
            model_info = data.get('model_info', {})

            if model_info:
                # Search for any key containing "context_length" (universal approach)
                for key in model_info:
                    if "context_length" in key:
                        num_ctx = model_info[key]
                        logger.info(f"✅ Found context window: {num_ctx} tokens (from {key})")
                        break

                # Fallback: Try generic keys if no context_length found
                if not num_ctx:
                    for key in ["max_position_embeddings", "max_seq_len"]:
                        if key in model_info:
                            num_ctx = model_info[key]
                            logger.info(f"✅ Found context window: {num_ctx} tokens (from {key})")
                            break

            if not num_ctx:
                logger.warning(f"⚠️ Could not detect context window for {model_name}")

            return supports_chat_template, num_ctx

    except (ImportError, AttributeError) as e:
        logger.warning(f"Failed to get model capabilities for {model_name}: {e}")
        # Fallback: Assume chat support, no context window
        return True, None


def resize_image_if_needed(image_bytes: bytes, max_dimension: int | None = None) -> bytes:
    """
    Resize image if larger than max_dimension (preserves aspect ratio).

    Args:
        image_bytes: Raw image data
        max_dimension: Maximum width or height in pixels (defaults to config.VISION_MAX_IMAGE_DIMENSION)

    Returns:
        Resized image bytes (or original if already smaller)

    Notes:
        - Preserves aspect ratio
        - Uses LANCZOS resampling for quality
        - Re-encodes as JPEG with quality=90
        - Configurable via config.VISION_MAX_IMAGE_DIMENSION
    """
    from .config import VISION_MAX_IMAGE_DIMENSION

    if max_dimension is None:
        max_dimension = VISION_MAX_IMAGE_DIMENSION
    import io

    from PIL import Image, ImageOps

    img: Image.Image = Image.open(io.BytesIO(image_bytes))
    original_size = (img.width, img.height)

    # Fix EXIF rotation (important for phone photos!)
    # Phones often store rotation only as EXIF metadata, not physically in the image
    # Without this, a landscape photo may arrive rotated 90°
    img = ImageOps.exif_transpose(img)

    # Check if EXIF transpose changed the image dimensions (rotation was applied)
    was_rotated = (img.width, img.height) != original_size

    # Check if resize needed
    if img.width <= max_dimension and img.height <= max_dimension:
        # Re-encode if rotation was applied (dimensions changed)
        # We must save the rotated image, not return original bytes
        if was_rotated:
            output = io.BytesIO()
            format_to_use = img.format if img.format in ['JPEG', 'PNG', 'GIF', 'WEBP', 'BMP'] else 'JPEG'
            img.save(output, format=format_to_use, quality=90)
            logger.info(f"📐 Image rotated: {original_size[0]}x{original_size[1]} → {img.width}x{img.height}")
            return output.getvalue()
        return image_bytes

    # Calculate new size (preserve aspect ratio)
    ratio = min(max_dimension / img.width, max_dimension / img.height)
    new_size = (int(img.width * ratio), int(img.height * ratio))

    # Resize and re-encode
    img_resized = img.resize(new_size, Image.Resampling.LANCZOS)
    output = io.BytesIO()

    # Preserve format if possible, otherwise use JPEG
    format_to_use = img.format if img.format in ['JPEG', 'PNG', 'GIF', 'WEBP', 'BMP'] else 'JPEG'
    img_resized.save(output, format=format_to_use, quality=90)

    logger.info(f"📐 Image resized: {img.width}x{img.height} → {new_size[0]}x{new_size[1]} ({format_to_use})")

    return output.getvalue()


def crop_and_resize_image(
    image_bytes: bytes,
    crop_box: dict | None = None,
    max_dimension: int | None = None
) -> bytes:
    """
    Crop image (optional) and resize to max_dimension.

    Args:
        image_bytes: Raw image data
        crop_box: {"x": 10, "y": 5, "width": 80, "height": 90} in percent (0-100)
                  x, y = top left corner of crop area
                  width, height = size of crop area
        max_dimension: Maximum width or height in pixels (defaults to config.VISION_MAX_IMAGE_DIMENSION)

    Returns:
        Cropped and resized image bytes

    Notes:
        - EXIF rotation is automatically corrected
        - Preserves aspect ratio during resize
        - Uses LANCZOS resampling for quality
        - Re-encodes as JPEG with quality=90
    """
    import io

    from PIL import Image, ImageOps

    from .config import VISION_MAX_IMAGE_DIMENSION

    if max_dimension is None:
        max_dimension = VISION_MAX_IMAGE_DIMENSION

    img: Image.Image = Image.open(io.BytesIO(image_bytes))

    # Fix EXIF rotation (important for phone photos!)
    img = ImageOps.exif_transpose(img)

    original_width, original_height = img.size

    # STEP 1: Crop (if crop_box present)
    if crop_box:
        # Convert coordinates from percent to pixels
        x = int(original_width * crop_box["x"] / 100)
        y = int(original_height * crop_box["y"] / 100)
        w = int(original_width * crop_box["width"] / 100)
        h = int(original_height * crop_box["height"] / 100)

        # Ensure crop box is within image bounds
        x = max(0, min(x, original_width - 1))
        y = max(0, min(y, original_height - 1))
        w = min(w, original_width - x)
        h = min(h, original_height - y)

        if w > 0 and h > 0:
            img = img.crop((x, y, x + w, y + h))
            logger.info(f"✂️ Image cropped: {original_width}x{original_height} → {w}x{h}")

    # STEP 2: Resize (if needed)
    if img.width > max_dimension or img.height > max_dimension:
        ratio = min(max_dimension / img.width, max_dimension / img.height)
        new_size = (int(img.width * ratio), int(img.height * ratio))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
        logger.info(f"📐 Image resized: {img.width}x{img.height} → {new_size[0]}x{new_size[1]}")

    # STEP 3: Re-encode as JPEG
    # RGBA (PNG with transparency) → Convert to RGB (JPEG doesn't support alpha)
    if img.mode in ('RGBA', 'LA', 'P'):
        # White background for transparent areas
        background = Image.new('RGB', img.size, (255, 255, 255))
        if img.mode == 'P':
            img = img.convert('RGBA')
        background.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
        img = background

    output = io.BytesIO()
    img.save(output, format='JPEG', quality=90)

    return output.getvalue()


# ============================================================
# Image File Storage (Session-based)
# ============================================================

# Session-scoped images: {base_dir}/{session_id}/{filename}
# where base_dir is TOOLCALL_IMAGES_DIR or UPLOAD_IMAGES_DIR (see top of file).
# The caller passes an already-unique filename; no uuid prefix is added.


def save_image_to_file(
    image_bytes: bytes, session_id: str, filename: str, *, base_dir: Path
) -> Path:
    """
    Save image bytes as a JPEG file in a session-specific directory under
    ``base_dir`` (e.g. TOOLCALL_IMAGES_DIR or UPLOAD_IMAGES_DIR).

    The caller is responsible for passing an already-unique ``filename``
    (a microsecond timestamp, or original-name + timestamp) — no uuid prefix
    is added anymore, so the on-disk name is exactly the caller's name.

    Args:
        image_bytes: Raw JPEG image data
        session_id: Device identifier (32-char hex string)
        filename: Final, already-unique filename (e.g. "20260601_202600_123456.jpg")
        base_dir: Storage root (the per-session folder is created under it)

    Returns:
        Absolute path to saved file
    """
    # Ensure session images directory exists (path-traversal-safe)
    images_dir = _safe_session_dir(base_dir, session_id)
    if images_dir is None:
        raise ValueError(f"Unsafe session_id for image storage: {session_id!r}")
    images_dir.mkdir(parents=True, exist_ok=True)

    # Strip any path components the caller may have sent — the name is final.
    safe_filename = Path(filename).name or "image.jpg"
    file_path = (images_dir / safe_filename).resolve()
    try:
        file_path.relative_to(images_dir.resolve())
    except ValueError:
        raise ValueError(f"Unsafe filename for image storage: {filename!r}")

    # Write image bytes
    with open(file_path, 'wb') as f:
        f.write(image_bytes)

    logger.info(f"📁 Image saved: {file_path} ({len(image_bytes) // 1024} KB)")
    return file_path


def save_session_upload(image_bytes: bytes, session_id: str, stem: str, ext: str) -> Path:
    """Store an image for a session exactly like a browser upload: resized to
    VISION_MAX_IMAGE_DIMENSION, named ``<stem>_<timestamp>.<ext>``, under
    data/upload/images/<session>/ — so vision_analyze accepts its URL and the
    session cleanup removes it with the session."""
    name = f"{stem}_{filename_timestamp(datetime.now())}.{ext}"
    return save_image_to_file(
        resize_image_if_needed(image_bytes), session_id, name, base_dir=UPLOAD_IMAGES_DIR,
    )


def get_image_url(image_path: Path) -> str:
    """
    Convert absolute file path to relative URL for UI display.

    Maps the on-disk path to its serving prefix: paths under data/vigilantia/
    → /_upload/vigilantia/..., paths under data/upload/images/ →
    /_upload/images/....

    Uses relative URL so the browser automatically uses the current host/port.
    This ensures images work correctly regardless of which port the user
    accessed the app from (e.g., :443 via nginx or :8443 directly).

    Args:
        image_path: Absolute path to image file

    Returns:
        Relative URL like "/_upload/vigilantia/{...}" or "/_upload/images/{...}"
    """
    # Map the on-disk path to its serving URL prefix. Vigilantia (camera
    # captures, both toolcall/ and motion/) → /_upload/vigilantia, user
    # uploads → /_upload/images.
    resolved = image_path.resolve()
    for base, prefix in (
        (VIGILANTIA_DIR, "/_upload/vigilantia"),
        (UPLOAD_IMAGES_DIR, "/_upload/images"),
    ):
        try:
            relative_path = resolved.relative_to(base.resolve())
            return f"{prefix}/{relative_path}"
        except ValueError:
            continue

    # Path under no known base - use bare filename as fallback
    return f"/_upload/images/{image_path.name}"


def load_image_as_base64(image_path: Path) -> str:
    """
    Load image from file and return as Base64 string.

    Used for on-demand conversion when sending to LLM API.
    The file should be a valid JPEG image.

    Args:
        image_path: Path to JPEG image file

    Returns:
        Base64-encoded string (without data: prefix)

    Raises:
        FileNotFoundError: If image file doesn't exist
        IOError: If file cannot be read
    """
    import base64

    with open(image_path, 'rb') as f:
        image_bytes = f.read()

    return base64.b64encode(image_bytes).decode('utf-8')


def url_to_file_path(image_url: str, session_id: str) -> Path | None:
    """
    Convert an image URL back to filesystem path.

    Handles URLs like:
    - /_upload/vigilantia/{...}  → data/vigilantia/{...}
    - /_upload/face_crops/{...}  → data/vision/faces/{...}
    - /_upload/images/{session_id}/{filename}  → data/upload/images/{...}
    - /_upload/sandbox_output/{session_id}/{filename}  → data/sandbox_output/{...}
      (render_html screenshots / sandbox plots — lets agents feed their own
      render output into vision_analyze)
    - http://host:port/_upload/...  (host stripped)

    Args:
        image_url: URL from get_image_url() or stored in chat
        session_id: the caller's own session id. User uploads live under
            ``upload/images/{session_id}/`` — VI7: a URL pointing at ANOTHER
            session's folder is rejected, so a session can only resolve its
            own uploads. Vigilantia frames are system-wide camera captures
            (not session-bound), so the check does not apply to them.

    Returns:
        Path object if valid, None if URL format not recognized or the
        upload belongs to a different session.
    """
    # Markers built at call time (not a frozen module constant) so the dir
    # globals stay monkeypatchable in tests. Table entry: (url_marker,
    # base_dir, session_scoped) — session_scoped means the first path segment
    # after the marker IS the owning session id (VI7).
    from .config import SANDBOX_OUTPUT_DIR
    from .face_crop_store import get_default_store as _face_crops
    return _resolve_upload_marker(image_url, session_id, (
        ("_upload/vigilantia/", VIGILANTIA_DIR, False),
        # face crops of camera alerts — system-wide like the frames
        ("_upload/face_crops/", _face_crops().base_dir, False),
        ("_upload/images/", UPLOAD_IMAGES_DIR, True),
        # render_html screenshots / sandbox plots — session-scoped (VI7)
        ("_upload/sandbox_output/", SANDBOX_OUTPUT_DIR, True),
    ))


def _resolve_upload_marker(
    url: str, session_id: str, markers: tuple[tuple[str, Path, bool], ...]
) -> Path | None:
    """Resolve a ``/_upload/<marker>/...`` URL to a filesystem path.

    SSOT for URL→path resolution, shared by url_to_file_path (images) and
    resolve_outbound_attachment (any attachment) — only the marker table
    differs. Matches the marker at string start OR after a slash: tolerates a
    missing leading slash (a common LLM tic, "_upload/images/…") and full URLs
    ("http://host/_upload/…") alike. Path traversal stays blocked by
    _contain_under, so the tolerant prefix match cannot escape the base.
    """
    for marker, base, session_scoped in markers:
        match = re.search(r"(?:^|/)" + re.escape(marker) + r"(.+)$", url)
        if not match:
            continue
        relative = str(match.group(1))
        if session_scoped:
            # VI7: the first path segment IS the owning session id. Reject a
            # URL that names a different session (cross-session access), and
            # contain the rest under the session's OWN folder: contained only
            # under ``base``, "<own>/../<other>/x.jpg" reached another
            # session's file (07.11.2026).
            first_seg, _, rest = relative.partition("/")
            if first_seg != session_id:
                logger.warning(
                    f"⚠️ Rejected cross-session upload access: URL names "
                    f"session {first_seg!r}, caller is {session_id!r}"
                )
                return None
            return _contain_under(base / session_id, rest)
        return _contain_under(base, relative)

    return None


def local_media_path(media: "str | None") -> "str | None":
    """Lokaler Dateipfad, wenn ``media`` auf eine existierende Datei zeigt.

    http(s)-URLs und fehlende/nicht existente Pfade → None. SSOT für die
    Attachment-Zustellung der Message-Channels (telegram/discord hielten
    vorher je eine zeichengleiche Kopie).
    """
    if not media or media.startswith(("http://", "https://")):
        return None
    return media if Path(media).exists() else None


def is_image_file(path: Path) -> bool:
    """True if ``path`` looks like an image (by extension). Channels use this
    to choose photo-send vs generic document/file-send."""
    return path.suffix.lower() in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")


def is_video_file(path: Path) -> bool:
    """True if ``path`` looks like a video (by extension) — Album-Kanäle senden es als
    Video statt als Foto (Burst-Filme)."""
    return path.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm")


def resolve_outbound_attachment(
    attachment: str, session_id: str, source: str, trust: str = "external"
) -> tuple[Path | None, str | None]:
    """Resolve an attachment reference for a channel ``*_send`` tool → file.

    SSOT for the outbound-attachment path across ALL channel plugins
    (telegram, discord, email, …): the plugin only decides HOW to attach the
    resulting file to its protocol (photo vs document vs MIME part). Returns
    ``(path, None)`` on success or ``(None, error_message)`` — the message is
    handed back to the LLM verbatim so it understands why the attach failed.

    Allowed sources (marker table):
    - uploaded images + sandbox output are session-scoped (VI7): a caller can
      only attach files from its OWN conversation.
    - vigilantia frames are system-wide (already tier-gated for external).
    - the shared documents/ folder has no per-session ownership, so it depends
      on who asks, not on the channel (security.in_owner_context): the owner
      may, a foreign sender may not.

    The recipient allowlist gate in each tool stays the exfiltration guard —
    combined, an injected external prompt can at most re-send a file already
    in its own session to an allowlisted recipient.
    """
    from .config import DOCUMENTS_DIR, OUTBOUND_ATTACHMENT_MAX_BYTES, SANDBOX_OUTPUT_DIR
    from .security import in_owner_context

    if not attachment or not attachment.strip():
        return None, "No attachment reference provided."

    markers: list[tuple[str, Path, bool]] = [
        ("_upload/vigilantia/", VIGILANTIA_DIR, False),
        ("_upload/images/", UPLOAD_IMAGES_DIR, True),
        ("_upload/sandbox_output/", SANDBOX_OUTPUT_DIR, True),
    ]
    if in_owner_context(source, trust):
        markers.append(("_upload/documents/", DOCUMENTS_DIR, False))

    path = _resolve_upload_marker(attachment.strip(), session_id, tuple(markers))
    if path is None:
        return None, (
            f"Could not resolve attachment {attachment!r} — it is not a valid file "
            "URL for this session. Only files from the current conversation "
            "(uploads, generated sandbox output) can be sent; shared documents "
            "only on the owner's own request."
        )
    if not path.exists():
        return None, f"Attachment file for {attachment!r} no longer exists on disk."
    size = path.stat().st_size
    if size > OUTBOUND_ATTACHMENT_MAX_BYTES:
        mb = OUTBOUND_ATTACHMENT_MAX_BYTES // (1024 * 1024)
        return None, f"Attachment is too large ({size} bytes) — limit is {mb} MB."
    return path, None


def _contain_under(base: Path, relative: str) -> Path | None:
    """Resolve ``relative`` under ``base`` and reject path traversal.

    Returns the resolved path only if it stays inside ``base`` — otherwise
    None. Guards URL→filesystem conversions against ``../`` escapes.
    """
    root = base.resolve()
    candidate = (base / relative).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        logger.warning(f"⚠️ Rejected path traversal attempt: {relative!r}")
        return None
    return candidate


def load_image_url_as_base64(image_url: str, session_id: str) -> str | None:
    """
    Load image from URL and return as Base64 data URI.

    Converts internal URLs (/_upload/sessions/...) to filesystem paths
    and returns the image as a data: URI for HTML embedding.

    Args:
        image_url: Internal image URL
        session_id: caller's session id — forwarded to url_to_file_path so
            the HTML export can only embed its own session's uploads (VI7).

    Returns:
        Data URI string (data:image/jpeg;base64,...) or None if failed
    """
    file_path = url_to_file_path(image_url, session_id)
    if not file_path or not file_path.exists():
        logger.warning(f"⚠️ Image not found for URL: {image_url}")
        return None

    try:
        base64_data = load_image_as_base64(file_path)
        return f"data:image/jpeg;base64,{base64_data}"
    except Exception as e:  # noqa: BLE001 — the caller shows nothing instead of the image
        logger.warning(f"⚠️ Failed to load image: {e}")
        return None


def cleanup_session_images(session_id: str) -> int:
    """
    Delete all session-scoped images for a session.

    Called when chat is cleared or session is deleted. Removes both
    session-bound trees:
      * data/vigilantia/toolcall/{session_id}/  (on-demand camera captures)
      * data/upload/images/{session_id}/        (user uploads)

    Session-free motion frames (data/vigilantia/motion/) are NOT touched here —
    they are age-pruned by the daily vision-cleanup task.

    Args:
        session_id: Device identifier (32-char hex string)

    Returns:
        Number of files deleted across both trees
    """
    import shutil

    total = 0
    for base_dir in (TOOLCALL_IMAGES_DIR, UPLOAD_IMAGES_DIR):
        images_dir = _safe_session_dir(base_dir, session_id)
        if images_dir is None or not images_dir.exists():
            continue
        count = len(list(images_dir.glob("*")))
        try:
            shutil.rmtree(images_dir)
            total += count
        except OSError as e:
            logger.warning(f"⚠️ Could not delete session images in {base_dir}: {e}")

    if total:
        logger.info(f"🗑️ Deleted {total} image(s) for session {session_id[:8]}...")
    return total
