"""Plugin data lies at the plugin: the shipped domain list in the research plugin's folder, the audio player's runtime
files in data/audio_player/ (Paket 8d)."""

from aifred.lib.config import DATA_DIR
from aifred.plugins.tools.audio_player.config import AUDIO_INDEX_DB, AUDIO_STATE_FILE
from aifred.plugins.tools.research.config import NON_SCRAPABLE_DOMAINS_FILE
from aifred.plugins.tools.research.url_dedup import is_non_scrapable_url


def test_shipped_domain_list_is_in_the_research_plugin() -> None:
    assert NON_SCRAPABLE_DOMAINS_FILE.parent.name == "research"
    assert NON_SCRAPABLE_DOMAINS_FILE.is_file()
    assert is_non_scrapable_url("https://www.youtube.com/watch?v=abc")


def test_audio_player_runtime_files_are_in_its_data_folder() -> None:
    assert AUDIO_INDEX_DB == DATA_DIR / "audio_player" / "audio_index.sqlite"
    assert AUDIO_STATE_FILE == DATA_DIR / "audio_player" / "audio_state.json"
