"""EPIM plugin settings — the single source for the database path, the
access level of every module and whether and how often the deletion sync to the
groupware runs (``deletion_sync.py``).

All values live in the plugin's own ``settings.json`` (written by the plugin
settings UI through ``EpimPlugin._save_settings``). Nothing else in AIfred
reads them, so the plugin stays atomic.
"""

from dataclasses import dataclass, field
from pathlib import Path

from ....lib.plugin_base import load_plugin_settings, save_plugin_settings
from ....lib.plugin_modules import OFF, READ, ModuleAccess

DB_PATH_KEY = "EPIM_DB_PATH"
DELETION_SYNC_KEY = "EPIM_DELETION_SYNC"     # "on" | "off": carrying deletions over to the groupware
DELETION_SYNC_VALUES = ("on", "off")
DELETION_SYNC_INTERVAL_KEY = "EPIM_DELETION_SYNC_INTERVAL_MINUTES"
# Hourly, as the systemd timer that started the sync until Paket 8b.
DELETION_SYNC_INTERVAL_DEFAULT = 60
SETTINGS_PREFIX = "EPIM"

# EPIM's modules as this plugin offers them, with their default access.
# Password entries hold credentials and start switched off.
MODULE_DEFAULTS: dict[str, str] = {
    "calendar": READ,
    "contacts": READ,
    "notes": READ,
    "todos": READ,
    "passwords": OFF,
}


@dataclass(frozen=True)
class EpimSettings:
    db_path: Path | None
    modules: ModuleAccess = field(default_factory=lambda: ModuleAccess(dict(MODULE_DEFAULTS)))
    deletion_sync: bool = True
    deletion_sync_interval_minutes: int = DELETION_SYNC_INTERVAL_DEFAULT


def load_raw_settings() -> dict[str, str]:
    return load_plugin_settings(__file__)


def save_raw_settings(settings: dict[str, str]) -> None:
    save_plugin_settings(__file__, settings)


def load_epim_settings() -> EpimSettings:
    return parse_settings(load_raw_settings())


def parse_settings(raw: dict[str, str]) -> EpimSettings:
    path = raw.get(DB_PATH_KEY, "").strip()
    deletion_sync = raw.get(DELETION_SYNC_KEY, "on")
    if deletion_sync not in DELETION_SYNC_VALUES:
        raise ValueError(f"{DELETION_SYNC_KEY} must be one of {DELETION_SYNC_VALUES}, got {deletion_sync!r}")
    return EpimSettings(
        db_path=Path(path) if path else None,
        modules=ModuleAccess.parse(raw, SETTINGS_PREFIX, MODULE_DEFAULTS),
        deletion_sync=deletion_sync == "on",
        # Empty is the default; the form's number rule keeps it a whole number of at least 1.
        deletion_sync_interval_minutes=int(raw.get(DELETION_SYNC_INTERVAL_KEY) or DELETION_SYNC_INTERVAL_DEFAULT),
    )
