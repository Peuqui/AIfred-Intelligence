# Audio Player Plugin

> **Deutsche Version:** [audio-player.md](../../../de/guides/plugins/audio-player.md)

**File:** `aifred/plugins/tools/audio_player/`

Playback control for local audio files (folders mounted via NAS or local disk)
and HTTP streams (internet radio), with pause/resume and position saving. The
LLM never sees raw paths or URLs — only labels defined in `settings.json`; this
is a deliberate SSRF / path-traversal guard (see
`docs/de/architecture/audio-pipeline.md`).

The whole player lives in the plugin folder: tools, endpoints, settings, texts
(`i18n.json`) and its part of the audio page (`frontend/`). The core names it
nowhere. When the plugin is off, everything that is its own is off: tools,
endpoints (409), its file area, its box on the audio page, its background parts,
and no channel reaches its library.

Playback goes to sinks (`AudioOutputChannel`, the interface in the core,
`lib/audio_channels/base.py`): the plugin's own (local mpv on the server, the
browser tabs of a session) and those that channels with speakers of their own
report to the core (`BaseChannel.audio_output`, e.g. the FreeEcho.2 rooms) while
the channel is on.

## Tools

| Tool | Description | Tier |
|------|------------|------|
| `audio_play` | Play an item (`label/file.mp3` or a stream `label`) from the beginning; `restart=false` resumes from saved position | READONLY |
| `audio_play_folder` | Queue and play all audio files in a folder sequentially (natural sort), optionally shuffled | READONLY |
| `audio_pause` | Pause a target (auto / specific id / `all`); position is saved | READONLY |
| `audio_resume` | Resume: unpause, resume a specific `item`, or pick up the most recent unfinished audio | READONLY |
| `audio_stop` | Stop a target (auto / specific id / `all`); position is saved | READONLY |
| `audio_seek` | Seek to an absolute position in seconds | READONLY |
| `audio_skip` | Skip forward/backward by N seconds relative to current position | READONLY |
| `audio_speed` | Set playback speed multiplier (0.25–4.0) | READONLY |
| `audio_status` | Query playback state per target (all targets, or one) | READONLY |
| `audio_list` | List configured sources, or items inside a source folder | READONLY |
| `audio_list_unfinished` | List items with a saved position that are not yet completed | READONLY |
| `audio_targets` | List available output targets (local, browser tab, FreeEcho.2 rooms) | READONLY |
| `audio_search` | BM25 full-text search over the audio index (artist/album/title/filename/path) | READONLY |
| `audio_index_rebuild` | (Re)build the SQLite/FTS5 index for one or all local-folder sources | WRITE_DATA |

Playback is treated as operational, not destructive, so the play/pause/stop
tools are `READONLY` — this lets the FreeEcho.2 voice channel (which runs at the
`COMMUNICATE` tier) invoke them. Only `audio_index_rebuild`, which writes the
index, is `WRITE_DATA`.

## Targets and routing

Every tool takes an optional `target` parameter:

- **Omitted** → auto-route to where the request came from (FreeEcho.2 wake → that
  room, browser input → that tab, text channels → server-side `local`). This is
  the common case.
- A specific id like `freeecho2:wohnzimmer`, `browser:<id>` or `local`.
- `all` (for `audio_pause` / `audio_stop`) → every active stream across all
  channels.

Call `audio_targets()` to list valid ids. The default routing behaviour can be
pinned in `settings.json` under `targets.default` (default `"auto"`).

## Discovery and search

- `audio_list()` (no args) lists configured sources with per-source item counts.
- `audio_list(source='music', subdir='Klassik/Mozart')` lists items, preferring
  the SQLite index and falling back to a filesystem walk if the source is not
  indexed yet.
- `audio_search(query='mozart sonate')` does sub-millisecond BM25 search across
  ID3/FLAC/Vorbis tags, filenames and paths even on 100k+ file NAS mounts.
  Tokens are AND-combined as prefix matches. It returns `state_key` values you
  pass straight to `audio_play`.

Source labels and paths are **case-sensitive** for `audio_list` / `audio_play`;
`audio_search` is case-insensitive.

## Resume

Position is stored in `audio_state.json` (`data/audio_player/`), so long audiobooks survive pauses,
restarts and other media in between. `audio_resume` auto-selects between three
behaviours: simple unpause, resume a specific `item`, or pick up the most recent
unfinished entry — with a short pre-roll for audiobooks.

A channel reaches the positions and resuming only through the core: the plugin
reports its library as `media_library` (`library.py`), the channel asks
`lib/media_library.media_library()`. The puck's sink reports through it where a
track stands and when it has ended; the "go on" command at the puck resumes the
last unfinished track in that room, 3 s before the saved position. While the
player is off the core returns `None`: the puck then plays nothing, and its
position reports go nowhere.

## Configuration

`settings.json` (in the plugin directory, read and written only through
`player_settings.py`):

- `sources` — radio streams (`type: "http_stream"`, `url`, optional
  `audio_type`); the key is the label and may not contain a `/`. The "Audio sources"
  box on the audio page adds and deletes streams (a name and an http(s) address; a
  name that is taken is refused), editing the file by hand works as well. Local
  folders are not listed here: every folder or symlink under
  `data/media/audio/` (`config.MEDIA_AUDIO_DIR`) is a source.
- `picker.root` — the sandbox new sources come from (default
  `config.AUDIO_PICKER_ROOT_DEFAULT`, `/mnt`).
- `targets.default` — `"auto"` or a fixed target id.
- `resume` — `pre_roll_sec`, `pre_roll_for_streams`,
  `min_audio_duration_for_pre_roll_sec`, `position_save_interval_sec`. The
  `audio_resume` tool and "go on" at the puck take the same place
  (`playback.resume_saved`): `pre_roll_for_streams` and the minimum length apply to
  both, only the pre-roll's length differs (tool `pre_roll_sec`, puck a fixed 3 s).

Further values live in the plugin's `config.py` (finished positions removed
after 7 days, index sync every 24 h, pre-roll and save interval in the browser).

Sources (folders and streams) and sandbox are set in the "Audio sources" box on the
audio page (`frontend/AudioSources.vue`, slot `audio-sections`); new folders and links are
made by the file requester in the area `audio`, which the plugin reports as
`file_areas`.

## What the plugin reports to the core

| Hook | File | Purpose |
|------|------|---------|
| `api` → `PluginApi(router)` | `api.py` | `GET /api/audio/file`, `POST /api/audio/position`, `GET`/`POST /api/audio/sources`, `POST /api/audio/streams`, `DELETE /api/audio/sources/{label}` (folder and stream), `POST`/`DELETE /api/audio/sources/{label}/index`, `PUT /api/audio/settings`, `POST /api/sessions/{id}/media` (login cookie; 409 while off) |
| `media_library` | `library.py` | Positions and resuming for the channels (`lib/media_library.py`) |
| `file_areas` | `__init__.py` | The file requester's area `audio`: the sources' sandbox (409 while off) |
| `background_parts()` | `audio_state.py`, `audio_index.py` | Nightly clean-out of finished positions, index sync |
| `on_switched_off()` | `sinks.py` | Switching off ends what the player plays (never the speech output) |
| `frontend/plugin.ts` | `frontend/AudioSources.vue` | The "Audio sources" box on the audio page (slot `audio-sections`) |

In the browser the page (the core's `frontend/src/lib/media.ts`) plays what the
browser sink (`browser_sink.py`) sends as the `media` event; the event also names
where the page reports to (`position_path`, `control_path`), so the core knows no
path of the plugin.

## Layout

```
aifred/plugins/tools/audio_player/
    __init__.py          # plugin, tools, reports to the core
    api.py               # endpoints (router)
    playback.py          # choose the target, play, resume (one place for tools and channels)
    library.py           # media_library for the channels
    sinks.py             # own sinks + the channels'; stop_everything
    local_sink.py        # mpv on the server (audio_manager.py)
    browser_sink.py      # the browser tabs of a session
    audio_sources.py     # resolve sources (label → file/stream)
    audio_index.py       # SQLite/FTS5 index
    audio_library.py     # add, remove, read sources; sandbox
    audio_state.py       # positions (data/audio_player/audio_state.json)
    player_settings.py   # settings.json
    config.py, i18n.json, prompts/, frontend/
```
