# REST API

> **English version:** [rest-api.md](../../en/guides/rest-api.md)

AIfreds Backend stellt unter `/api` eine REST API bereit (FastAPI, Port `8002`). Sie ist
eine **Fernbedienung für den Browser**: Sie führt selbst keine Inferenz aus, sondern
reiht Nachrichten in eine Browser-Session ein, die dann die komplette Pipeline durchläuft –
Intent-Erkennung, Multi-Agent-Modi, Recherche, Vision, History-Kompression.
Ein Code-Pfad, alle Features, und du kannst im Browser zusehen, wie die Antwort
gestreamt wird, während dein Skript wartet.

```
API request ──→ queue_pending_message() ──→ browser polls (500 ms)
                                                │
                                                ▼
                                      send_message() pipeline
                                                │
                                                ▼
                              intent detection, multi-agent, research …
                                                │
                                                ▼
                               response visible in browser + via API
```

Für Jobs, die **ohne** Browser laufen sollen (Cron, Webhooks), nutze den
[Horarium und den Webhook-Endpoint](../architecture/scheduler.md) – sie laufen in
einer isolierten Session mit eigener Sicherheitsstufe.

Interaktive OpenAPI-Doku: `/api/docs` (Login erforderlich, siehe unten).

---

## Authentifizierung

| Route | Auth |
|---|---|
| `/api/chat/inject` | Feld `token` = `INJECT_API_TOKEN` aus `.env` |
| `/api/agent/trigger` | Feld `token` = `WEBHOOK_API_TOKEN` aus `.env` |
| `/api/audio/announce` · `/api/audio/announce/rooms` | Header `Authorization: Bearer <ANNOUNCE_API_TOKEN>` aus `.env` |
| `/api/oauth/{provider}/callback` | keine (kommt als Redirect des Providers) |
| `/api/auth/login` · `/api/app/*` | keine: Login der Vue-Oberfläche und ihre Hülle (Code, Farben, Texte, Sprache) |
| **alles andere** (inkl. `/api/docs`) | Login-Cookie `aifred_username`, wie ihn der Web-Login setzt |

- Token-Endpoints antworten mit **503**, wenn das Token nicht konfiguriert ist, und mit **403**,
  wenn es falsch ist. Sie sind die vorgesehenen Einstiegspunkte für Skripte und andere Rechner.
- **Pflichtfeld Aufrufername:** Jeder Aufruf der drei Token-Endpoints, die etwas in AIfred
  hineinschicken (`inject`, `trigger`, `announce`), nennt sich beim Namen — `sender`
  (bei `announce`: `speaker`), 1–64 Zeichen, ohne Angabe **422**. Der Name ist **reine Anzeige**
  (Bubble-Kopfzeile, Meldung an das Modell); die Echtheit sichert allein das Token, nie der Name.
  Ein Token gilt für alle Aufrufer des Endpoints — wer es hat, kann jeden Namen angeben.
- Cookie-Routen antworten ohne gültigen, signierten Login-Cookie mit
  **403 "Login cookie required"**. Aus einem Skript heraus kopierst du den Cookie aus einem
  eingeloggten Browser und schickst ihn mit `-b 'aifred_username=…'` mit. Der Cookie wird mit
  `AIFRED_SESSION_SECRET` signiert (bzw. mit einem persistierten Zufalls-Secret, falls nicht gesetzt).

Das Backend lauscht auf allen Interfaces, daher schützt diese Sperre auch gegen andere
Rechner im LAN. Setz einen Reverse-Proxy mit TLS davor, bevor du
AIfred ins Internet stellst (siehe [Einrichtungsanleitung → Auf die Web-UI zugreifen](deployment.md#auf-die-web-ui-zugreifen)).

---

## Endpoints

### Chat & Sessions

| Endpoint | Methode | Beschreibung |
|---|---|---|
| `/api/chat/inject` | POST | Nachricht in eine Session geben (`sender`, `session_id`, `message`, `token`): Der Server führt den Zug selbst, auch ohne offenen Tab; läuft schon einer, wartet sie dahinter (`queued: true`); arbeitet der Agent gerade mit Werkzeugen, nimmt er sie zwischen zwei Werkzeugrunden auf, wenn der Schalter der Sitzung es erlaubt. Sie wirkt wie deine eigene Eingabe (rechte Bubble), die Kopfzeile nennt den Absender: `[📥 Inject] <sender>`. Unbekannte Session: 404 |
| `/api/chat/status` | GET | `?session_id=` — `is_generating` (läuft gerade ein Zug), `message_count` |
| `/api/sessions` | GET / POST | Die eigenen Sessions (`session_id`, `title`, `last_message_at`, `message_count`, `channel`, dazu `channel_label` und `channel_emoji`: Name und Symbol des Kanals wie in der Kopfzeile der Blasen, leer bei einer Sitzung im Browser) , neueste zuerst nach Anlage (`created_at`; eine neue Nachricht verschiebt nichts) / neue anlegen |
| `/api/sessions/{id}/clear` | POST | Chat einer eigenen Session leeren wie der Knopf im Chat: Zug und Lesung enden, Verläufe und Titel gehen, ebenso Bilder, Audio und Screenshots des Chats (Plots und Seiten bleiben); offene Tabs folgen. 204, fremde oder unbekannte IDs 404 |
| `/api/sessions/{id}` | GET / DELETE | Eine eigene Session öffnen (`chat_history`, `config`, `debug_messages`, `running`, `speech_regenerating`, `last_event_id`) / löschen. Fremde oder ungültige IDs antworten 404 |
| `/api/sessions/{id}/messages` | POST | `{text, images}` — der Server führt den Zug selbst, auch ohne offenen Tab; läuft schon einer, wartet die Nachricht samt Bildern (`queued: true`). `images` = URLs aus dem Bild-Upload, nur eigene Uploads der Session |
| `/api/sessions/{id}/images` · `/images/{name}` | POST / DELETE | Bilder für die nächste Nachricht hochladen (multipart `files`, geprüft und verkleinert, → `[{name, url, size_kb}]`) / ein hochgeladenes wieder entfernen |
| `/api/sessions/{id}/images/{name}/rotate` · `/crop` | POST / POST | Ein hochgeladenes Bild um 90° drehen (`{clockwise}`) / zuschneiden (`{x, y, width, height}` in Prozent des Bildes, von links oben) → `{name, url, size_kb}` unter neuem Namen, die alte Datei ist weg; ein Rahmen über das ganze Bild schneidet nichts (derselbe Name). 404 für fremde Bilder, 422 für einen Rahmen außerhalb des Bildes |
| `/api/sessions/{id}/dictation` · `/dictation/{job}/answer` | POST / POST | Aufnahme (`source=mic`) oder Audio-Datei (`source=file`) als multipart `file` mit `job_id` (UUID vom Client) → 202; der Server transkribiert selbst, Rückfragen und Ergebnis kommen über den Ereignisstrom (`dictation_question`, `dictation_text`, `dictation_finished`) / `{yes}` beantwortet eine Rückfrage |
| `/api/sessions/{id}/dictation/text` | POST | `{text}` — was die Spracherkennung des Browsers gehört hat; dieselbe Regel wie beim Diktat des Servers → `{sent}` (an die KI) oder ins Eingabefeld |
| `/api/sessions/{id}/messages/speech` | POST | `{timestamp}` — eine fertige Antwort neu vorlesen: was gerade spielt, endet; die Lesung kommt über den Ereignisstrom, das Gesprochene ersetzt danach den Ton der Blase (`message_updated`; bricht der Dienst ab, bleibt der alte) → 204. 409 bei abgeschalteter Sprachausgabe, 404 ohne Antwort mit diesem Zeitstempel |
| `/api/sessions/{id}/speech/regenerate` | POST | Alle Antworten der Session neu vertonen, ohne Wiedergabe: was gerade spielt, endet; jede Blase kommt mit ihrem neuen Ton als `message_updated`, der Lauf als `speech_regenerating` (`running`), ein Fehler des TTS-Dienstes als `notice` → 204. 409 bei abgeschalteter Sprachausgabe oder wenn schon einer läuft |
| `/api/sessions/{id}/stop` | POST | Laufenden Zug abbrechen (die gestreamte Teilantwort bleibt) und das Vorlesen beenden, in allen Tabs |
| `/api/sessions/{id}/config` | PATCH | `active_agent`, `multi_agent_mode`, `symposion_agents` (nur bekannte Agenten und Modi), `incognito` (ohne Gedächtnis), `debate_seats` (`{critic, judge}` → Agent, ändert nur die genannten Plätze). Die Plätze gelten für den aktuellen Modus (bei einem Moduswechsel im selben Aufruf für den neuen): `active_agent` ist im Standardmodus der Agent, sonst der Verfasser des Debattenmodus (`null`, solange keiner gewählt ist, und im Symposion), `debate_seats` die Plätze des Modus, `symposion_agents` die Teilnehmer; ein Platz, den der Modus nicht hat, gibt 422. Jede Wahl gilt in der Sitzung und als zuletzt Gewähltes global; eine Sitzung, die in einen Modus ohne eigene Besetzung wechselt, übernimmt die globale. Keine Vorgabe: ein nie gewählter Platz fehlt in der Antwort |
| `/api/debate/modes` | GET | Die Diskussionsmodi mit den Plätzen, die eine Session für sie wählt (`[{mode, seats}]`, etwa Tribunal: Kritiker und Richter) |
| `/api/sessions/{id}/events` | GET | Ereignisstrom (SSE) der Session: `turn_started`, `turn_phase` (was der Zug ohne Text tut), `agent_started`, `token` (mit den Notizen der Werkzeugaufrufe als eigener Absatz an deren Stelle), `tool_status` (nur die Zeile des laufenden Aufrufs), `message_added`, `message_updated` (Blase mit dem Gesprochenen), `turn_finished`, `debug`, `notice`, Wiedergabeliste `tts` / `tts_pause` / `tts_speak` / `stop`, `speech_regenerating`, … — `?after=<id>` bzw. `Last-Event-ID` |
| `/api/files/{bereich}` … | GET/POST | Datei-Browser (VueFinder-Vertrag), die einzige Dateiansicht der Dokumentenseite und der Datei-Requester: auflisten, `create-folder`, `rename`, `delete`, `copy`, `move`, `upload`, `preview` (inline; eine HTML-Seite isoliert), `text` (der Text, wie ihn der Parser des Index liest, für Typen ohne Parser der Rohtext), `download`, `search`, dazu `symlink` und `info` (Wurzel, erlaubte Aktionen). Bereiche: feste in `lib/file_areas.py` (`voices`, `documents`), die eines Tool-Plugins (`file_areas`, z. B. `audio` des Players; Plugin aus: 409), `chat-output-<Sitzung>` (Ausgabeordner der Sitzung, nur für den Besitzer) und `source-<key>` für jede Dokumentenquelle der eingeschalteten Plugins (Plugin aus: 409, unbekannt: 404; was dort erlaubt ist, meldet die Quelle selbst). Die Arbeit macht je Bereich eine `AreaOps` (`lib/file_ops.py`: Ordner und Dokumentenordner, dort zieht der Suchindex mit; `lib/source_ops.py`: Quellen). In `documents` und `source-<key>` trägt jeder Eintrag `indexable` und `index_chunks` (Abschnitte im Index, 0 = nicht darin) |
| `/api/documents/sources` | GET | Die Quellen der Dokumentenseite `[{key, label}]`: der lokale Ordner zuerst (`local`, Bereich `documents`), dann die Quellen der eingeschalteten, verbundenen Plugins (z. B. Nextcloud; Bereich `source-<key>`) |
| `/api/documents/local/index` · `/api/documents/source/{key}/index` · `/api/documents/index` | POST / POST / GET | Indexieren, Pfade ab der Wurzel: lokal `{folder, files, folders}`, Quelle `{files: [{id, name}], folders: [id]}` (Ordner mit allem, was der Index lesen kann, darunter; 409 bei ausgeschaltetem Plugin, 404 bei unbekannter Quelle). Beide in dieselbe Warteschlange: Der Server indexiert eine Datei nach der anderen (`lib/document_indexing.py`), eine scheiternde hält den Rest nicht auf; der Fortschritt `{running, current, done, total, indexed, chunks, failed}` gilt für den ganzen Lauf, auch wenn ihn ein anderer Tab gestartet hat. Hochgeladenes im lokalen Ordner (über `/api/files/documents/upload`) kommt von selbst in die Warteschlange, Hochgeladenes in eine Quelle nicht |
| `/api/documents/local/deindex` · `/api/documents/source/{key}/deindex` | POST / POST | Dateien aus dem Index nehmen, sie bleiben, wo sie sind: lokal `{files}` (Pfade ab der Wurzel), Quelle `{file_ids}` → `{chunks_removed}`. Die Quelle geht auch bei ausgeschaltetem Plugin (404 nur bei unbekannter Quelle) |
| `/api/documents/index/overview` · `/index/orphans/remove` · `/index/clear` | GET / POST / POST | Pflege des Suchindex: Übersicht `{documents, chunks, orphans}` (verwaiste Einträge des lokalen Ordners: `{filename, chunks, indexed}`), verwaiste Einträge herausnehmen `{filenames}` → Übersicht (nur Namen, die gerade verwaist sind; eine vorhandene Datei bleibt im Index), ganzen Index leeren → `{chunks_removed}` (die Dateien bleiben). 503, wenn der Dokumentenspeicher nicht erreichbar ist |
| `/api/agents/choices` · `/agents/{id}/choices` | GET / PATCH | Schnellwahl der Agenten (Einstellung von AIfred, nicht der Session): je Agent `model_id` (leer = AIfreds Modell), `personality`, `reasoning`, `thinking` mit `thinking_options` (`value`, `label`), `speed_available`/`speed`; dazu `automatik_model_id`, `models` und `vision_models` (mit `badge`, `fits`). PATCH ändert, was mitkommt (`model_id`, `personality`, `reasoning`, `thinking`, `speed`; `automatik` nur `model_id`), zuerst das Modell, und antwortet mit allen Zeilen. 404 für unbekannte Agenten, 422 für Werte, die die Zeile nicht anbietet |
| `/api/agents/summary` | GET | Die Agenten, die ein Chat ansprechen kann: keine Systemagenten, keine abgeschalteten (`id`, `display_name`, `emoji`, `role`) |
| `/api/agents` · `/agents/{id}` | GET / PATCH / DELETE | Agenten-Seite: jeder Chat-Agent, auch abgeschaltete (`id`, `display_name`, `emoji`, `description`, `enabled`, `base`, `delete_refusal`); an/aus `{enabled}` (422 für AIfred und Systemagenten), Löschen 204 oder 422 mit Grund (AIfred nie, Systemagenten nie; Sokrates und Salomo sind löschbar wie jeder andere). Abgeschaltet verschwindet ein Agent aus jeder Wahl, ein Zug, Auftrag oder Kanal, der ihn nennt, wird laut abgelehnt |
| `POST /api/agents` · `/agents/{id}/persona` · `/agents/{id}/prompts/{lang}/{key}` · `/agents/{id}/tools` | POST / GET+PATCH / GET+PUT / GET+PUT | Neuer Agent `{id, display_name, emoji, description}` mit den Grundprompts aus `prompts/<lang>/agent-template/` (201, 422 für vergebene oder ungültige ID). Persona `{display_name, emoji, description, aliases, prompt_keys, languages}`, PATCH ändert die mitgeschickten Felder (Aliase klein, ohne leere). Prompt-Text je Sprache und Ebene `{text, exists}`; nichts außerhalb von `prompts/<lang>/` (422). Rechte `{groups}` nach Plugin wie gerade angeboten (je Werkzeug `allowed`); PUT `{allowed: [...]}` nimmt nur eine Liste (`null` oder fehlend: 422, es gibt kein „alle Werkzeuge“), die Liste behält, was sie für Werkzeuge abgeschalteter Plugins hielt; ein neuer Agent hat die leere Liste. 404 für Systemagenten |
| `/api/memory` · `/memory/{agent}` · `/memory/{agent}/{id}` | GET / GET+DELETE / PATCH+DELETE | Langzeitgedächtnis der Agenten: jeder Agent mit der Zahl seiner Erinnerungen (auch ohne und Sammlungen gelöschter Agenten), seine Einträge (neueste zuerst; `id`, `date`, `type`, `summary`, `content`, `session_id`), einen bearbeiten `{summary, content}` über `AgentMemory.update` (Zusammenfassung eine Zeile, sonst 422; Typ und Sitzung bleiben), einen oder alle löschen. 503 ohne ChromaDB |
| `/api/jobs` · `/jobs/options` · `/jobs/paused` · `/jobs/{id}` · `/jobs/{id}/runs` · `/jobs/{id}/run` · `/jobs/preview` | GET+POST / GET / PUT / PUT+PATCH+DELETE / GET / POST / POST | Geplante Aufträge (`lib/scheduler.py`): `GET /jobs` liefert `{paused, jobs}` (`jobs`: Liste mit nächstem und letztem Lauf); Pause des Horariums `PUT /jobs/paused {paused}` → `{paused}` (pausiert startet kein Auftrag nach Plan, die Termine der Pause entfallen beim Weitermachen); Anlegen und Ändern `{name, schedule_type, schedule_expr, message, agent, delivery, channel, recipient, webhook_url, fixed_text, audio_type, max_tier, keeps_notes, ends_at, frame, parts, columns}` (`keeps_notes`: Pflicht, Akte führen ja oder nein; `ends_at`: optionales Ende, `JJJJ-MM-TT` oder `JJJJ-MM-TTTHH:MM`; `frame`, `parts`, `columns`: der Plan eines Auftrags mit Teilaufträgen, `parts` je `{id, title, task, positions: [{id, name}]}`, `columns` je `{name, type}`, die Zeile eines Auftrags in der Liste trägt dieselben Felder, leer bei einem Auftrag ohne Plan) mit den Regeln von `scheduler.job_problem` (dieselben wie das Werkzeug der Agenten; Felder nur ihrer Zustellung, ein abgeschalteter Agent, ein Kanal, der nicht eingeschaltet ist, ein Ausdruck ohne nächsten Lauf und ein ungültiger Plan geben 422; die Planregeln stehen in `task_plan.plan_problem`: eindeutige Teil-, Positions- und Spaltennamen, kein Teil ohne Positionen, Rahmen oder Spalten nur mit Teilen, nicht zusammen mit `fixed_text`); an/aus `{enabled}`; die letzten Läufe; sofort ausführen `POST /jobs/{id}/run` → 202 `{job_id, name}`, der Auftrag läuft im Hintergrund über denselben Weg wie die Schleife, Termine und Ein/Aus bleiben unverändert (409, wenn das Horarium pausiert oder der Auftrag gerade läuft; 404 für einen unbekannten Auftrag); `preview {schedule_type, schedule_expr}` → `{next_run}`. `options` nennt Typen, Zustellwege, Ton-Arten, Stufen, Cron-Vorlagen, wählbare Agenten, die Kanal-Plugins (keine feste Liste) und die Spaltentypen eines Plans (`column_types`: `text`, `zahl`, `link`) |
| `/api/speech/list` · `/list/refresh` · `/list/move` · `/list/switch` · `/speech/units/{engine}` | GET / POST / POST / POST / PUT | AIfreds Liste der Sprach-Engines (`lib/tts_settings.py`): Zeilen in Sprechreihenfolge `{index, engine, label, enabled, unit, unavailable, reserved, note, warn, status}` und `service_error` (die TTS-Suite antwortet nicht: Liste aus den Einstellungen); `refresh` liest den Katalog frisch; verschieben `{index, delta: -1|1}`, schalten `{index, enabled}`, Einheit `{unit}` — jede Änderung speichert die ganze abgeglichene Liste, 503 ohne Dienst, 422 für eine Stelle oder Einheit, die es nicht gibt |
| `/api/speech/choices` · `/speech/agents?engine=` · `/speech/agents/{id}?engine=` · `/speech/agents/{id}/voices/{engine}` · `/speech/narrator/{engine}` · `/speech/announce/{engine}` · `/speech/recognition` | GET / GET / PATCH / PUT / GET+PUT / GET+PUT / GET | Auswahlen (Engines, Einheiten, Sprachen, Tempo- und Tonhöhenstufen aus `config.py`); jeder Chat-Agent mit Schalter, Sprache und Stimme auf der Engine (`voices`: die des Dienstes und die gespeicherten, ★ zuerst); Schalter/Sprache `{enabled, language}` (für jede Engine), Stimme `{voice, speed, pitch}`; die Stimme des Vorlesers (nur eine, die die Engine anbietet; gehört dem Vorleser-Plugin, 409 bei abgeschaltetem Plugin); die Stimme der Ansagen von außen `{engine, own, voice, speed, pitch, voices}` (PUT `{voice, speed, pitch}`; leere `voice` = zurück zum Standard, AIfreds Stimme; 409 bei abgeschaltetem Echo-Channel); ob die STT-Suite antwortet. 404 für keinen Chat-Agenten, 422 für Werte außerhalb der Auswahl |
| `/api/audio/sources` · `POST /audio/sources` · `DELETE /audio/sources/{label}` · `…/{label}/index` · `PUT /audio/settings` | GET / POST / DELETE / POST+DELETE / PUT | Quellen des Players (Plugin `audio_player`, `api.py` und `audio_library.py`): `{sources: [{label, type, target, is_symlink, indexed}], picker_root, indexing, message}`; Ordner als Quelle `{path}` (201, 422 kein Ordner oder aufgelöst außerhalb der Sandbox); entfernen (404 unbekannter Name, Ziel des Symlinks bleibt); einlesen `{force}` (202, 409 solange einer läuft) oder Index leeren; Sandbox `{picker_root}` (absoluter Ordner) sonst 422; alles 409 bei ausgeschaltetem Plugin. `tts_list_max` (≥ 1) ist eine Einstellung von `PATCH /settings` |
| `/api/audio/file?key=` · `/api/audio/position` · `/api/sessions/{id}/media` | GET / POST / POST | Ebenfalls Endpunkte des Players (409 bei aus): ein Track für den Browser (HTTP-Range, ein Stream als Weiterleitung), wo er steht `{state_key, pos_sec, duration_sec, completed}`, und die Knöpfe der Seite `{action: pause|resume|stop|seek|ended, position_sec, relative}` → `{done}` auf das, was in den Tabs der Sitzung spielt. Die Seite nimmt die beiden Pfade aus dem Ereignis `media` (`position_path`, `control_path`), nicht aus eigenem Code |
| `/api/vigilantia/live` · `/vigilantia/cameras/rescan` · `/vigilantia/cameras/{id}/resolutions` · `/vigilantia/cameras/{id}` | GET+PATCH / POST / GET / PATCH | Live-Ansicht der Seite Vigilantia (`plugins/tools/vigilantia/vision_cameras.py`): eine Kamera-Liste für alle Oberflächen `{id, label, alias, hardware_name, kind, available, ptz, auto_start, resolution, prompt_context, motion_min_area_ratio, alerts_enabled, alert_types, quiet_enabled, quiet_start, quiet_end, schedule_enabled, schedule_start, schedule_end, min_event_interval_sec}` (Name immer `VisionStore.source_label`), die gezeigten Kameras und die Einstellungen der Ansicht (`fps`, `teleprompter_mode`, `vlm_cooldown_sec`, `face_throttle_sec`, `visible_sources`; außerhalb des Bereichs 422), Auswahl der Bildrate und PTZ-Stufen, `ptz_heartbeat_ms`; Kameras neu suchen; Auflösungen der Kamera (eine Abfrage des Geräts, Treiber-Standard zuerst); Name, Auflösung (nur angebotene, sonst 422), Briefing, Hintergrund-Schalter, Benachrichtigungen mit Typen, Ruhezeit und Aktiv-Zeitfenster (beide `HH:MM`, Stundenwerte werden abgelehnt) und Ereignisabstand einer Kamera; Hintergrund-Schalter und Zeitfenster wirken sofort (`vision_autostart.apply_background_watch`). Bilder über `/vigilantia/stream` und `/vigilantia/snapshot` |
| `/api/vigilantia/ptz/{id}/press` · `…/keepalive` · `…/release` · `…/home` · `/api/vigilantia/photo/{id}` | POST | Kopf einer PTZ-Kamera: fahren `{direction: left\|right\|up\|down\|zoom_in\|zoom_out, speed}`, solange die Taste gehalten wird (Lebenszeichen alle `ptz_heartbeat_ms`, ohne hält der Server nach `VISION_PTZ_DEADMAN_SEC` an), loslassen, Wächterposition; 409 für eine Kamera ohne PTZ. Foto in voller Auflösung → `{url}`, 502 wenn es scheitert |
| `/api/image-model` | GET / PATCH | Das Bildmodell dieses Rechners, eine Kern-Einstellung (`lib/image_model.py`, `settings.json` → `image_model`; antwortet auch, wenn jedes Plugin aus ist): `{model, mode, modes, reserve, held, needed_by}` (`model` = das Vision-LLM der Haupteinstellungen, `held` = sein Platz auf den Karten wird freigehalten: `reserve` oder ein eingeschaltetes Plugin mit `needs_image_model`, dessen Namen `needed_by` nennt). PATCH `{mode, reserve}`: eine Änderung, mit der `live` wirkt, lädt das Bildmodell sofort, eine, mit der es nicht mehr wirkt, entlädt es (ebenso nach jedem Plugin-Schalter); 422 für einen unbekannten Modus |
| `/api/vigilantia/settings` · `/vigilantia/armed` · `/vigilantia/model` | GET+PATCH / PUT / GET+PUT | Einstellungen der Seite Vigilantia (`plugins/tools/vigilantia/eye.py`): Auge `{armed}` (scharf startet die Hintergrund-Wächter aller Kameras mit Hintergrund-Schalter im Zeitfenster, unscharf stoppt sie; 409 bei abgeschaltetem Plugin Vigilantia), Bildmodell (nur angezeigt: das Vision-LLM der Haupteinstellungen; sein Modus ist die Kern-Einstellung `/image-model`), Gesichts- und Personenerkennung, mit den Auswahllisten (`alert_types`, `event_intervals`); 422 für ein Feld, das die Seite nicht nimmt. Bildmodell geladen? `{loaded}` laut Backend; PUT lädt (auch im Modus „Bei Bedarf“) oder entlädt, 409 ohne gewähltes Modell |
| `/api/vigilantia/alert-rules` · `/vigilantia/alert-rules/{category}` | GET / PATCH | Benachrichtigungs-Regeln je Kategorie (`alert_bus.VISION_RULE_CATEGORIES`: person, vehicle, animal, face_known, face_unsure, face_unknown): `{channels, rules: [{category, label, sinks, vlm}]}`. PATCH `{sink, sink_on}` schaltet einen Kanal, `{vlm}` die Beschreibung durch das Bildmodell; der Dispatcher liest die Regeln sofort neu, Regeln anderer Erzeuger bleiben. 422 für unbekannte Kategorie oder Kanal und für `sink` ohne `sink_on` |
| `/api/vigilantia/rtsp-cameras` · `/vigilantia/rtsp-cameras/{name}` | GET+POST / PUT+DELETE | RTSP-Kameras (`plugins/tools/vigilantia/rtsp_cameras.py`, in `rtsp_cameras` der Einstellungen von Vigilantia): jede mit `source_id` und `user_set`/`password_set`, Benutzer und Passwort verlassen den Server nie (stehen als `RTSP_<CRED>_USER/_PASSWORD` in der `.env`). POST legt an (Name muss neu sein), PUT ändert die Verbindung: nur die gesendeten Felder, alle anderen des Eintrags bleiben (`ptz`, `onvif_port`, `snap_channel` …), ein Feld als `""` fällt weg, leere Zugangsdaten lassen die gespeicherten stehen; der Name bleibt (Basis der Quellen-ID). DELETE nimmt die Kamera heraus, ihre Zugangsdaten nur, wenn keine andere Kamera sie nutzt; Ereignisse bleiben. 404 / 422 |
| `/api/describers` · `/describers/move` · `…/switch` · `…/burn-in` | GET / POST / POST / POST | Beschreiber-Liste (`lib/describer_list.py`, Kern: auch bei abgeschalteten Plugins erreichbar): wer Bilder beschreibt, in welcher Reihenfolge, `{rows: [{index, source, label, enabled, note, warn, remote}], measuring}` (`source` = `<Rechner>/<Modell>`, `local` oder `main`; jeder konfigurierte Rechner wird gefragt). Verschieben `{index, delta: -1|1}`, Schalten `{index, enabled}`, 422 für eine Position, die die Liste nicht mehr hat. `burn-in {source}` startet das Vermessen eines Beschreibers auf einem anderen Rechner (entlädt dort alle Modelle, lädt dieses mit dem Stressbild) und antwortet sofort mit 202; GET folgt ihm (`measuring`, danach der Hinweis der Zeile). 409, solange eines läuft (eines zur Zeit), 422 für eine Quelle ohne anderen Rechner |
| `/api/vigilantia/casus/events` · `/vigilantia/casus/choices` · `/vigilantia/casus/events/{id}/film` · `/vigilantia/casus/stream` · `PUT …/events/{id}/face` · `DELETE …/events/{id}` · `POST …/events/delete` | GET / GET / GET / GET (SSE) / PUT / DELETE / POST | Ereignisse von Vigilantia (`plugins/tools/vigilantia/casus.py`): Seite neueste zuerst `?source&type&face&grouped&offset&limit` → `{events, total, offset, page_size}` (`type` aus `TYPE_FILTERS`, `face` = `all`, `unknown` = von keinem Menschen bestätigt, oder die ID einer Person; `grouped` = eine Zeile je Vorkommnis mit `cluster_member_count`; `limit=1` = das Bild an einer Position, für die Diaschau über alle Seiten; 422 für einen unbekannten Filter). Auswahl der Filter (Quellen mit Ereignissen, Typen, Personen, `taggable_types`). Film eines Vorkommnisses, ältestes zuerst `[{id, has_zoom}]`. Strom: `stored` mit `{latest}` zu Beginn und nach jedem gespeicherten Ereignis. Person zuordnen `{face_id}` (null löst; 422 ohne Gesicht oder unbekannte Person), ein Ereignis löschen (mit Bildern; 404), alle nach Filter `{source, type, face}` → `{deleted}`. Bilder über `/vigilantia/frame?id=&w=&zoom=`. Einsicht und Löschen gespeicherter Daten bleiben bei ausgeschaltetem Plugin Vigilantia möglich: die Liste der Ereignisse, ihre Auswahl, Filme und Bilder, Personen samt Details, Embeddings und offenen Gesichtern, `GET /api/vigilantia/stored` (`{events, persons: [{id, label}]}`), das Löschen eines Ereignisses, aller nach Filter, einer oder aller Personen und eines Embeddings (Datenschutz: die `privacy`-Endpunkte des Plugins, kein 409, Login-Cookie nötig); alles andere von Vigilantia antwortet dann 409 |
| `/api/vigilantia/casus/runs` · `/vigilantia/casus/events/{id}/analyze` · `/vigilantia/casus/describe-all` | GET / POST / POST+DELETE | Das Bildmodell an Ereignissen (`plugins/tools/vigilantia/casus.py`), Läufe des Servers, je einer zur Zeit: `{analysis: {running, last, error}, describe_all: {running, cancelling, events, clusters, processed, failed, outcome, message}}` (`outcome` nach einem Lauf: `done`, `cancelled`, `nothing`, `busy`, `no_room`, `error`; `message` = der Zustand in Worten). Ein Ereignis analysieren → 202 (409 solange eines läuft, 404, 422 ohne Bild); alle ohne Beschreibung beschreiben → 202 (409), DELETE hält nach dem laufenden Vorkommnis an |
| `/api/vigilantia/casus/recent` | GET | Abzeichen von Vigilantia im Chat (`casus.recent`): `{armed, window_minutes, recent, events, refresh_seconds}` — Auge, Zahl der Ereignisse der letzten Minuten, die neuesten Ereignisse, wie oft neu fragen |
| `/api/vigilantia/face/list` · `/{id}/rename` · `/{id}` · `/{id}/embeddings` · `/embedding/{id}` · `/open` · `/open/dismiss` · `/open/{card}/assign` · `/rematch` | GET / POST / DELETE / GET / DELETE / GET / POST / POST / GET+POST | Personen von Vigilantia (`plugins/tools/vigilantia/personarium.py`): jede Person `{id, name, embedding_count, last_seen, last_seen_display, crop_url}`; umbenennen (404, 409 für einen vergebenen Namen; die Erkennung lädt neu), löschen mit Embeddings (`message` in der Sprache der Seite), Embeddings neueste zuerst `{id, quality, created_at, crop_url}`, eins löschen. Offene Gesichter, eine Karte je Crop-Datei `{id, member_ids, crop_url, event_type, matched_name, …}`, ohne Obergrenze; verwerfen `{cards}` (404 für eine nicht mehr offene Karte), zuordnen und lernen `{face_id}` oder `{name}` (422 für beides/keins, unbekannte Person, kein Gesicht im Bild). Neu erkennen: POST startet (202, 409 solange es läuft), GET `{running, message}` |
| `POST /api/vigilantia/enroll` · `GET /vigilantia/enroll/preview/{source}` · `POST …/enroll/{token}/capture` · `…/skip` · `DELETE …/captures/last` · `GET …/captures/{i}` · `POST …/finish` · `DELETE /vigilantia/enroll/{token}` | POST / GET / POST / POST / DELETE / GET / POST / DELETE | Person aus mehreren Posen lernen (`plugins/tools/vigilantia/enrollment.py`), eine Sitzung im Server zur Zeit: Start `{face_id}` (0 = neue Person) → `{token, face_id, name, poses, step, captures: [{pose, url, score}], preview_interval_ms}`; frischestes Kamerabild (JPEG, Tele wo vorhanden); Aufnahme `{source_id}` (422 ohne Gesicht, 404 unbekannte Kamera), überspringen, letzte zurücknehmen, Ausschnitt einer Aufnahme (JPEG); speichern `{name}` → `{face_id, message}` (422 ohne Aufnahme oder Namen); abbrechen. 409 für eine Sitzung, die nicht mehr die aktuelle ist. Das Embedding verlässt den Server nie |
| `/api/auth/login` · `/me` · `/logout` | POST / GET / POST | Anmeldung der Vue-Oberfläche (setzt das Login-Cookie, `HttpOnly`; `Secure` nur, wenn der Browser über HTTPS kam) |

### Einstellungen, Modelle, System

| Endpoint | Methode | Beschreibung |
|---|---|---|
| `/api/health` | GET | Health-Check mit Backend-Typ/-Status |
| `/api/settings` | GET / PATCH | Allgemeine Einstellungen: `ui_language`, `user_name`, `user_gender`, `enable_tts`, `tts_autoplay`, `dictation_engine`, `show_transcription`, `max_debate_rounds`, `consensus_type`; GET dazu `backend_type` und den Bereich der Debattenrunden (`debate_rounds_min`/`_max`). PATCH ändert nur die mitgeschickten Felder, ein unbekanntes Feld oder ein unbekannter Wert gibt 422. Modelle und Schalter der Agenten: `/api/agents/choices` |
| `/api/models` | GET | Verfügbare Modelle des aktiven Backends + die Vision-fähigen |
| `/api/backend` | GET / PUT | Backend (`lib/backend_overview.py`, `lib/backend_switch.py`): `{backend_type, backends: [{id, label}], cloud_provider, cloud_providers: [{id, label, key_configured}], gpu: {cards: [{name, vram_mb, compute_capability}], total_vram_gb, unsupported_backends}}` (`backends` = die, die die Karten können, und die Cloud; `gpu` null ohne Karte). PUT `{backend_type}` wechselt: das alte gibt seine Modelle frei (llama-swap stoppt, wenn das neue nicht zur Familie gehört), die gespeicherten Modelle des neuen werden gegen seinen Katalog geprüft; antwortet, wenn fertig. 422 für ein Backend, das die Karten nicht können, 409 während eines Wechsels oder einer Kalibrierung |
| `/api/backend/cloud-provider` | PUT | `{provider}`: Anbieter der Cloud; ist die Cloud das Backend, ziehen die Modelle mit (AIfred das erste des Anbieters, wenn er seins nicht hat). 422 für einen unbekannten |
| `/api/calibration` | GET | Kalibrierung (`lib/calibration/`): `{backend_type, model_id, matrix, models}` — `models` je Modell der Agenten `{model_id, agents, calibration: {context, cache_context, split, speed, rope_contexts}}`, `matrix` (llama.cpp, vLLM; sonst null) die Varianten von AIfreds Modell `{columns: [{tts_key, label}], rows: [{vlm_key, label, cells: [{key, status: done/failed/open}]}], tts_problem}` |
| `/api/calibration/run` · `/calibration/run/cancel` | GET+POST / POST | Kalibrierlauf von AIfreds Modell (`lib/calibration/service.py`), einer je Prozess: POST `{cells: ["<vlm>|<tts>"], vllm_resweep, vllm_dry_run}` → 202, läuft im Hintergrund Minuten bis Stunden, stoppt llama-swap und belegt alle Karten; eine angehakte Zelle mit Fehlervermerk wird neu versucht. 409 während eines Laufs, 422 ohne oder mit unbekannter Zelle, 404 ohne vLLM-Checkpoint. GET `?after=` → `{active, model_id, backend_type, started_at, running, outcome: done/cancelled/failed, lines, next}` (die Konsole ab Zeile `after`). Abbruch: der Lauf endet am nächsten Schritt |
| `/api/calibration/options` · `/calibration/vlm-cache` | GET+PATCH / DELETE | Optionen jedes Laufs: `{mode: legacy/ai, allow_hybrid, ai_model, ai_available}` (PATCH `{mode?, allow_hybrid?}`, 422 für einen anderen Modus); DELETE verwirft die gemessenen VLM-Spitzen → `{cleared}` |
| `/api/system/restart-aifred` | POST | AIfred-Dienst neu starten |
| `/api/system/restart-backend` | POST | Dienst des Backends neu starten (Ollama oder llama-swap) |
| `/api/system/reset-defaults` | POST | Einstellungen auf Standardwerte zurücksetzen |

### Agenten, Webhook, OAuth

| Endpoint | Methode | Beschreibung |
|---|---|---|
| `/api/agent/trigger` | POST | Webhook: einen Agenten headless ausführen (`sender`, `message`, `agent`, `token`, `max_tier`, `delivery`: `review` / `announce` / `webhook`). Der Auftrag steht links als `🪝 Webhook · <sender>`; Webhook und Horarium gelten immer als Besitzer-Auslöser, die Rechte begrenzt `max_tier` |
| `/api/agents/export` | GET | Agenten als ZIP-Bündel (`?ids=a,b`: Konfiguration, Prompts, Tuning, Stimmen; Format-Version 2) |
| `/api/agents/import/peek` · `/api/agents/import` | POST | Vorschau `{format_version, exported_at (Unix-Zeit), agents: [{agent_id, display_name, description, exists_locally}]}` / Import (Multipart: `file`, `ids`, `conflict` = rename\|overwrite\|abort) → `{success, agent_ids, warnings}`; Stimmen kommen in den Stimmenordner der TTS-Suite, vorhandene werden nie überschrieben |
| `/api/plugins/{name}/oauth-link` · `/api/oauth/{provider}/callback` | GET | Anmeldung eines Plugins über OAuth: Anmeldeseite seines Anbieters, Rückkehr des Anbieters — siehe [OAuth](plugins/oauth.md) |
| `/api/plugins/{name}/oauth` | DELETE | Verbindung eines Plugins trennen (Tokens seines Anbieters löschen) |

### Ansagen auf den Echo-Puck (ohne LLM)

| Endpoint | Methode | Beschreibung |
|---|---|---|
| `/api/audio/announce` | POST | Fertigen Text im Raum vorlesen. Body: `room` (Raumname, `@gruppe` oder `*`), `text` ODER `texts` (mehrere Absätze als EINE Ansage, optional `pause_ms`), `speaker` (Pflicht: Name des Sprechers), `route` (optional: Name einer Sprach-Weiche, dann steht die Ansage in deren Sitzung des Raums). 404 bei unbekanntem Raum oder unbekannter Weiche, 502 wenn nicht zustellbar. Keine Längengrenze. Gesprochen wird mit der Ansagen-Stimme (Seite Audio; Standard: AIfreds Stimme), denn `speaker` ist kein Agent |
| `/api/audio/announce/rooms` | GET | Die gerade verbundenen Räume (gültige Werte von `room`) |

Die Ansage steht in der Sitzung des Raums (mit `route`: in der Sitzung der Weiche in diesem Raum) als `🎤 FreeEcho.2 · <speaker>`; das Modell sieht sie als
„Nachricht von <speaker>“.

### Sprechen in ein Gerät (ohne LLM)

Der Kern nimmt eine Aufnahme aus dem Browser entgegen und lässt sie in dem Raum des Kanals spielen, der das Gerät
bedient (etwa die Tür des Portals aus seiner Türtabelle): Ein Kanal meldet, an welcher Adresse er sprechen kann
(`BaseChannel.speaker_room_for`), der Kern fragt die eingeschalteten Kanäle (`camera_speakers.speaker_at`). Es gilt
der Login-Cookie; der Name des Angemeldeten ist die Beschriftung der Ansage.

| Endpoint | Methode | Beschreibung |
|---|---|---|
| `/api/camera-speaker` | GET | `?address=` — ob an dem Gerät jemand sprechen kann und wer (`{available, label}`; der Anzeigename des Kanals, `available: false` mit leerem `label`, wenn keiner kann) |
| `/api/camera-speaker` | POST | Die Aufnahme als multipart `file` mit `?address=` sprechen lassen: der Kanal spielt sie in seinem Raum ab → 204. Unbekannte Adresse 404, gescheitertes Abspielen 503; die Datei ist danach in beiden Fällen weg |

### Von AIfred ausgehende Aufrufe

Außer den Antworten auf die Endpoints oben ruft AIfred von sich aus nur eine Adresse auf: das
Ergebnis eines Horarium- oder Webhook-Auftrags mit `delivery: webhook`. Es kommt als `POST` an
`webhook_url` (30 s Timeout, keine Weiterleitungen, private/lokale Adressen werden abgelehnt):

```json
{"job_name": "Tägliches Gebet", "job_id": 7, "result": "…", "timestamp": "2026-10-07T06:45:00"}
```

### Medien (von der UI genutzt)

| Präfix | Inhalt |
|---|---|
| `/api/vigilantia/*` | Snapshots, MJPEG-Streams, Event-Frames, Gesichter registrieren/auflisten/umbenennen, Zonen-Masken, Zonen-Editor |
| `/api/audio/*` | Audiodateien und Wiedergabeposition des Players (Plugin), Ansagen des FreeEcho.2-Kanals |
| `/api/browser/stream/{session_id}` | Push-Bus Server→Browser (siehe [Browser Push Bus](../architecture/browser-push-bus.md)) |

---

## Global vs. pro Session

`/api/settings` und `/api/agents/choices` enthalten, was wirklich global ist (Sprache, Name,
Sprachausgabe, Modelle und Schalter der Agenten). Alles, was zu einer Unterhaltung gehört – Agent,
Diskussionsmodus, Symposion-Teilnehmer – läuft über
`PATCH /api/sessions/{id}/config` und wird in der Session-Datei
(`data/sessions/<session_id>.json`) als Single Source of Truth gespeichert:

```json
{
  "data": {
    "config": {
      "active_agent": "aifred",
      "multi_agent_mode": "standard",
      "incognito": false,
      "interjections": true,
      "lineups": {}
    }
  }
}
```

Jede neue Session startet sauber mit `aifred + standard + automatik` – sie erbt
nie etwas von der vorherigen.

**Sync:** Der Server führt jeden Zug selbst, auch ohne offenen Tab. Jeder Tab, der eine Session
anzeigt, folgt ihrem Ereignisstrom (`GET /api/sessions/{id}/events`): Antworten, Konfiguration und
Leeren erscheinen dort sofort. Änderungen an globalen Einstellungen und an der Modell-Schnellwahl aus
einem anderen Tab erscheinen erst nach Neuladen bzw. erneutem Öffnen.

---

## Beispiele

```bash
API=http://localhost:8002/api
COOKIE='aifred_username=<value from your browser>'

# Find a session id (or take it from data/sessions/)
curl -s -b "$COOKIE" $API/sessions

# Send a message — the server runs the full pipeline, with or without an open tab
curl -s -X POST $API/chat/inject \
  -H "Content-Type: application/json" \
  -d '{"sender": "mein-skript", "session_id": "<session_id>", "message": "What is Python?", "token": "<INJECT_API_TOKEN>"}'

# Wait until the answer is done, then read it
curl -s -b "$COOKIE" "$API/chat/status?session_id=<session_id>"
curl -s -b "$COOKIE" "$API/sessions/<session_id>"

# Read a text aloud on the Echo puck (Bearer token, speaker is mandatory)
curl -s -X POST $API/audio/announce \
  -H "Authorization: Bearer <ANNOUNCE_API_TOKEN>" -H "Content-Type: application/json" \
  -d '{"room": "Büro", "text": "Der Commit ist durch.", "speaker": "Codine"}'

# Switch this session to Tribunal
curl -s -b "$COOKIE" -X PATCH $API/sessions/<session_id>/config \
  -H "Content-Type: application/json" \
  -d '{"multi_agent_mode": "tribunal"}'

# Change AIfred's model (global)
curl -s -b "$COOKIE" -X PATCH $API/agents/aifred/choices \
  -H "Content-Type: application/json" \
  -d '{"model_id": "<model id from /api/agents/choices>"}'
```

---

## Anwendungsfälle

- AIfred von einem anderen Gerät oder über HTTPS bedienen
- Andere Systeme (Home Assistant, Node-RED, Skripte) Fragen über den
  Inject- oder Webhook-Endpoint schicken lassen
- Batch-Abfragen, eigene Apps, Remote-Tests auf Headless-Systemen
