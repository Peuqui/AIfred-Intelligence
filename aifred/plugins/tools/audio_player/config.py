"""The player's configuration (plugin-local)."""

from pathlib import Path

from ....lib.config import DATA_DIR

# The plugin's folder: its i18n.json holds its texts, also those of its refusals (UserError ``catalog``).
PLUGIN_DIR = Path(__file__).resolve().parent

# Finished positions older than this are removed by the nightly clean-out (audio_state.py).
AUDIO_STATE_CLEANUP_AGE_DAYS = 7

# Audio index (SQLite/FTS5) — periodic mtime-based incremental sync
AUDIO_INDEX_SYNC_INTERVAL_HOURS = 24

# Runtime data of the player (not versioned): the library index and the listening positions
AUDIO_PLAYER_DATA_DIR = DATA_DIR / "audio_player"
AUDIO_INDEX_DB = AUDIO_PLAYER_DATA_DIR / "audio_index.sqlite"
AUDIO_STATE_FILE = AUDIO_PLAYER_DATA_DIR / "audio_state.json"

# Media root — the sources: every folder or symlink under MEDIA_AUDIO_DIR is one. Anything outside this tree is
# unreachable from the player, no path-traversal possible.
MEDIA_DIR = DATA_DIR / "media"
MEDIA_AUDIO_DIR = MEDIA_DIR / "audio"
MEDIA_AUDIO_DIR.mkdir(parents=True, exist_ok=True)

# Music in the browser: after the spoken reply interrupted it, it goes on this many seconds earlier (the listener finds
# the thread again); while it plays, its position is saved this often (resumed there next time).
AUDIO_RESUME_PRE_ROLL_SEC = 3
AUDIO_POSITION_SAVE_SEC = 30

# The folder a new source may come from (picker.root of the settings overrides it): a source is a symlink under
# data/media/audio/ to a folder inside it, never outside (/api/audio/file serves what the sources hold).
AUDIO_PICKER_ROOT_DEFAULT = "/mnt"
