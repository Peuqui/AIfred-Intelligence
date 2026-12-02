# Audio Player Plugin

> **English version:** [audio-player.md](../../../en/guides/plugins/audio-player.md)

**Datei:** `aifred/plugins/tools/audio_player/`

Wiedergabe-Steuerung für lokale Audiodateien (Ordner via NAS oder lokale Platte)
und HTTP-Streams (Internetradio), mit Pause/Resume und Positions-Speicherung.
Das LLM sieht niemals rohe Pfade oder URLs — nur Labels aus der `settings.json`;
das ist ein bewusster SSRF-/Path-Traversal-Schutz (siehe
`docs/de/architecture/audio-pipeline.md`).

Der ganze Player liegt im Plugin-Ordner: Werkzeuge, Endpunkte, Einstellungen,
Texte (`i18n.json`) und sein Teil der Seite Audio (`frontend/`). Der Kern nennt
ihn nirgends. Ist das Plugin aus, ist alles aus, was ihm gehört: Werkzeuge,
Endpunkte (409), sein Dateibereich, seine Box auf der Seite Audio, seine
Hintergrundteile, und kein Kanal erreicht seine Bibliothek.

Gespielt wird auf Senken (`AudioOutputChannel`, Schnittstelle im Kern
`lib/audio_channels/base.py`): den eigenen des Plugins (lokales mpv am Server,
die Browser-Tabs einer Sitzung) und denen, die Kanäle mit eigenen Lautsprechern
dem Kern melden (`BaseChannel.audio_output`, z. B. die FreeEcho.2-Räume), solange
der Kanal an ist.

## Tools

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `audio_play` | Item abspielen (`label/datei.mp3` oder Stream-`label`) von Anfang an; `restart=false` setzt ab gespeicherter Position fort | READONLY |
| `audio_play_folder` | Alle Audiodateien eines Ordners nacheinander abspielen (natürliche Sortierung), optional gemischt | READONLY |
| `audio_pause` | Target pausieren (auto / konkrete id / `all`); Position wird gespeichert | READONLY |
| `audio_resume` | Fortsetzen: unpause, konkretes `item` fortsetzen oder das zuletzt unfertige Audio aufnehmen | READONLY |
| `audio_stop` | Target stoppen (auto / konkrete id / `all`); Position wird gespeichert | READONLY |
| `audio_seek` | Zu absoluter Position in Sekunden springen | READONLY |
| `audio_skip` | Relativ zur aktuellen Position N Sekunden vor/zurück springen | READONLY |
| `audio_speed` | Wiedergabe-Geschwindigkeit setzen (Faktor 0,25–4,0) | READONLY |
| `audio_status` | Wiedergabe-Status je Target abfragen (alle oder eines) | READONLY |
| `audio_list` | Konfigurierte Quellen oder Items in einem Quellordner auflisten | READONLY |
| `audio_list_unfinished` | Items mit gespeicherter, noch nicht abgeschlossener Position auflisten | READONLY |
| `audio_targets` | Verfügbare Ausgabe-Targets auflisten (local, Browser-Tab, FreeEcho.2-Räume) | READONLY |
| `audio_search` | BM25-Volltextsuche über den Audio-Index (Artist/Album/Title/Dateiname/Pfad) | READONLY |
| `audio_index_rebuild` | SQLite/FTS5-Index für eine oder alle local_folder-Quellen (neu) aufbauen | WRITE_DATA |

Wiedergabe gilt als operativ, nicht destruktiv — deshalb sind die
Play/Pause/Stop-Tools `READONLY`. So kann der FreeEcho.2-Sprachkanal (der auf
dem `COMMUNICATE`-Tier läuft) sie aufrufen. Nur `audio_index_rebuild`, das den
Index schreibt, ist `WRITE_DATA`.

## Targets und Routing

Jedes Tool hat einen optionalen `target`-Parameter:

- **Weglassen** → automatisches Routing dorthin, wo die Anfrage herkam
  (FreeEcho.2-Wake → dieser Raum, Browser-Eingabe → dieser Tab, Text-Kanäle →
  serverseitig `local`). Das ist der Normalfall.
- Eine konkrete id wie `freeecho2:wohnzimmer`, `browser:<id>` oder `local`.
- `all` (für `audio_pause` / `audio_stop`) → jeder aktive Stream über alle
  Kanäle.

`audio_targets()` listet gültige ids auf. Das Standard-Routing lässt sich in der
`settings.json` unter `targets.default` festlegen (Default `"auto"`).

## Discovery und Suche

- `audio_list()` (ohne Argumente) listet konfigurierte Quellen mit Item-Anzahl
  pro Quelle.
- `audio_list(source='music', subdir='Klassik/Mozart')` listet Items — bevorzugt
  über den SQLite-Index, mit Fallback auf einen Filesystem-Walk, falls die Quelle
  noch nicht indiziert ist.
- `audio_search(query='mozart sonate')` macht Sub-Millisekunden-BM25-Suche über
  ID3/FLAC/Vorbis-Tags, Dateinamen und Pfade, auch bei NAS-Mounts mit über
  100.000 Dateien. Tokens werden als Prefix-Matches UND-verknüpft. Zurück kommen
  `state_key`-Werte, die direkt an `audio_play` weitergereicht werden.

Source-Labels und Pfade sind bei `audio_list` / `audio_play`
**case-sensitive**; `audio_search` ist case-insensitive.

## Resume

Die Position wird in `audio_state.json` gespeichert, sodass lange Hörbücher
Pausen, Neustarts und andere Medien dazwischen überstehen. `audio_resume` wählt
automatisch zwischen drei Verhalten: einfaches Unpause, konkretes `item`
fortsetzen oder den zuletzt unfertigen Eintrag aufnehmen — mit kurzem Pre-Roll
für Hörbücher.

Ein Kanal kommt an die Positionen und an das Fortsetzen nur über den Kern:
Das Plugin meldet seine Bibliothek als `media_library` (`library.py`), der Kanal
fragt `lib/media_library.media_library()`. Die Puck-Senke meldet darüber, wo ein
Track steht und wann er zu Ende ist; der Befehl „Bitte weiter“ am Puck setzt den
letzten unfertigen Track in diesem Raum fort, 3 s vor der gespeicherten Stelle.
Ist der Player aus, liefert der Kern `None`: Der Puck spielt dann nichts, und
seine Positionsmeldungen gehen nirgends hin.

## Konfiguration

`settings.json` (im Plugin-Verzeichnis, gelesen und geschrieben nur über
`player_settings.py`):

- `sources` — Radio-Streams (`type: "http_stream"`, `url`, optional
  `audio_type`); der Schlüssel ist das Label, es darf kein `/` enthalten. Die Box
  „Audio-Quellen“ auf der Seite Audio trägt Streams ein und löscht sie
  (Name und http(s)-Adresse; ein schon vergebener Name wird abgelehnt), von Hand geht
  es ebenso. Lokale Ordner stehen nicht hier: Jeder Ordner oder Symlink unter
  `data/media/audio/` (`config.MEDIA_AUDIO_DIR`) ist eine Quelle.
- `picker.root` — die Sandbox, aus der neue Quellen kommen (Standard
  `config.AUDIO_PICKER_ROOT_DEFAULT`, `/mnt`).
- `targets.default` — `"auto"` oder eine feste Target-id.
- `resume` — `pre_roll_sec`, `pre_roll_for_streams`,
  `min_audio_duration_for_pre_roll_sec`, `position_save_interval_sec`. Das Werkzeug
  `audio_resume` und „Bitte weiter“ am Puck nehmen dieselbe Stelle
  (`playback.resume_saved`): `pre_roll_for_streams` und die Mindestdauer gelten an
  beiden, nur die Länge des Pre-Rolls ist verschieden (Werkzeug `pre_roll_sec`, Puck
  fest 3 s).

Weitere Werte stehen in `config.py` des Plugins (Aufräumen fertiger Positionen
nach 7 Tagen, Abgleich des Index alle 24 h, Pre-Roll und Speicher-Takt im
Browser).

Quellen (Ordner und Streams) und Sandbox stellt die Box „Audio-Quellen“ auf der Seite
Audio ein (`frontend/AudioSources.vue`, Steckplatz `audio-sections`); neue Ordner und Links
legt der Dateiauswähler im Bereich `audio` an, den das Plugin als `file_areas`
meldet.

## Was das Plugin dem Kern meldet

| Hook | Datei | Wofür |
|------|-------|-------|
| `api` → `PluginApi(router)` | `api.py` | `GET /api/audio/file`, `POST /api/audio/position`, `GET`/`POST /api/audio/sources`, `POST /api/audio/streams`, `DELETE /api/audio/sources/{label}` (Ordner und Stream), `POST`/`DELETE /api/audio/sources/{label}/index`, `PUT /api/audio/settings`, `POST /api/sessions/{id}/media` (Login-Cookie; bei aus 409) |
| `media_library` | `library.py` | Positionen und Fortsetzen für die Kanäle (`lib/media_library.py`) |
| `file_areas` | `__init__.py` | Der Bereich `audio` des Dateiauswählers: die Sandbox der Quellen (bei aus 409) |
| `background_parts()` | `audio_state.py`, `audio_index.py` | Nächtliches Aufräumen fertiger Positionen, Abgleich des Index |
| `on_switched_off()` | `sinks.py` | Abschalten beendet, was der Player spielt (nie die Sprachausgabe) |
| `frontend/plugin.ts` | `frontend/AudioSources.vue` | Die Box „Audio-Quellen“ auf der Seite Audio (Steckplatz `audio-sections`) |

Im Browser spielt die Seite (`frontend/src/lib/media.ts` des Kerns), was die
Browser-Senke (`browser_sink.py`) als Ereignis `media` schickt; das Ereignis nennt
auch, wohin die Seite meldet (`position_path`, `control_path`), damit der Kern
keinen Pfad des Plugins kennt.

## Aufbau

```
aifred/plugins/tools/audio_player/
    __init__.py          # Plugin, Werkzeuge, Meldungen an den Kern
    api.py               # Endpunkte (Router)
    playback.py          # Ziel wählen, abspielen, fortsetzen (eine Stelle für Werkzeuge und Kanäle)
    library.py           # media_library für die Kanäle
    sinks.py             # eigene Senken + die der Kanäle; stop_everything
    local_sink.py        # mpv am Server (audio_manager.py)
    browser_sink.py      # Browser-Tabs einer Sitzung
    audio_sources.py     # Quellen auflösen (Label → Datei/Stream)
    audio_index.py       # SQLite/FTS5-Index
    audio_library.py     # Quellen hinzufügen, entfernen, einlesen; Sandbox
    audio_state.py       # Positionen (data/audio_state.json)
    player_settings.py   # settings.json
    config.py, i18n.json, prompts/, frontend/
```
