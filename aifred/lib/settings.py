"""
Settings Persistence

Saves and loads user settings from data/settings.json
config.py defaults apply when no settings file exists; an unreadable file raises.
"""

import copy
import json
import threading
from collections.abc import Callable
from typing import Any

from .atomic_write import write_text_atomic
from .config import DATA_DIR
from .logging_utils import log_exception, log_message
from .user_error import SystemFault

# Settings directory is the centralized data directory
SETTINGS_DIR = DATA_DIR
SETTINGS_FILE = SETTINGS_DIR / "settings.json"


class SettingsFileError(SystemFault):
    """settings.json exists but cannot be used (the user reads where and why); nothing is read from it, nothing is
    written over it. No ``OSError`` or ``RuntimeError`` among its bases: handlers of those must not take it for a failure
    of their own (a device that stays silent, a failed VLM call)."""


# One lock for every writer: read-modify-write of the file must not interleave between threads.
_write_lock = threading.Lock()


def load_settings() -> dict[str, Any]:
    """
    Load settings from file

    Returns:
        Dict with the file's settings; empty when the file does not exist (a fresh system).

    Raises:
        SettingsFileError: the file exists but is unreadable or no JSON object
    """
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:   # ValueError: no JSON, or not UTF-8
        raise SettingsFileError("settings_unreadable", path=SETTINGS_FILE, reason=str(e)) from e
    if not isinstance(data, dict):
        raise SettingsFileError("settings_unreadable", path=SETTINGS_FILE, reason=f"top level is {type(data).__name__}, not an object")
    return data


_persisted_cache: tuple[int, dict[str, Any]] | None = None


def persisted_settings() -> dict[str, Any]:
    """Settings as persisted: settings.json over the config defaults.

    SSOT for every reader (prompt layers for
    browser, scheduler and hub alike). Re-read only when the file changed —
    get_language() runs on every UI translation. Callers must not mutate
    the returned dict. Raises SettingsFileError when the file is unusable.
    """
    global _persisted_cache
    try:
        mtime = SETTINGS_FILE.stat().st_mtime_ns
    except FileNotFoundError:
        return get_default_settings()
    except OSError as e:
        raise SettingsFileError("settings_unreadable", path=SETTINGS_FILE, reason=str(e)) from e
    if _persisted_cache is None or _persisted_cache[0] != mtime:
        _persisted_cache = (mtime, {**get_default_settings(), **load_settings()})
    return _persisted_cache[1]


def _write_settings(settings: dict[str, Any]) -> bool:
    """Write the whole file; the caller holds ``_write_lock``. False (logged) when the write fails."""
    try:
        # Create directory if it doesn't exist
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)

        # Atomic replace: persisted_settings() readers never see a half-written file
        write_text_atomic(SETTINGS_FILE, json.dumps(settings, indent=2, ensure_ascii=False))

        log_message(f"✅ Settings saved to {SETTINGS_FILE}")
        return True

    except OSError as e:
        log_exception(f"❌ Failed to save settings to {SETTINGS_FILE}", e)
        return False


def edit_settings(edit: Callable[[dict[str, Any]], None]) -> bool:
    """The one way to change settings.json: ``edit`` mutates the file's current content, under the write lock,
    and the result is written. Every other key stays as the file has it. Raises SettingsFileError when the file
    exists but cannot be read (it is never replaced); False when the write fails. ``edit`` must be short."""
    with _write_lock:
        settings = load_settings()
        edit(settings)
        return _write_settings(settings)


def current_value(saved: dict[str, Any], key: str) -> Any:
    """A copy of ``key`` as the file content ``saved`` (given to an ``edit_settings`` callback) holds it: the default
    of config.py when the file lacks it, an empty dict when that has none either (the keys of the user's own choices)."""
    return copy.deepcopy(saved[key] if key in saved else get_default_settings().get(key, {}))


def edit_key(key: str, change: Callable[[Any], None]) -> bool:
    """Change one key's value under the write lock: ``change`` mutates a copy of the value as the file holds it now
    (see :func:`current_value`), the result is written back. Same errors as :func:`edit_settings`."""
    def apply(saved: dict[str, Any]) -> None:
        value = current_value(saved, key)
        change(value)
        saved[key] = value

    return edit_settings(apply)


def update_settings(changes: dict[str, Any]) -> bool:
    """Write ``changes`` (top-level keys) into settings.json via :func:`edit_settings`."""
    return edit_settings(lambda settings: settings.update(changes))


def get_default_settings() -> dict[str, Any]:
    """
    Get default settings from config.py DEFAULT_SETTINGS

    Returns:
        Dict with default settings from config.py
    """
    from .config import BACKEND_DEFAULT_MODELS, DEFAULT_SETTINGS

    # Start with DEFAULT_SETTINGS (includes backend_type from config.py)
    defaults = DEFAULT_SETTINGS.copy()

    # Full per-backend models dict — the single source of truth for
    # model fields (no flat "model"/"automatik_model" keys anymore)
    defaults["backend_models"] = BACKEND_DEFAULT_MODELS

    # NOTE: vllm_max_tokens and vllm_native_context are NEVER in defaults!
    # They are calculated dynamically on every vLLM startup based on VRAM

    return defaults


def reset_to_defaults() -> bool:
    """
    Reset all settings to defaults from config.py

    Returns:
        True if successful, False otherwise
    """
    defaults = get_default_settings()
    with _write_lock:
        return _write_settings(defaults)
