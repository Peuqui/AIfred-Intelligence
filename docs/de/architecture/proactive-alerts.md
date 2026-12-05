# Proaktive Alert-Pipeline

> **English version:** [proactive-alerts.md](../../en/architecture/proactive-alerts.md)

Stand (2026-09-25): **umgesetzt** (Pakete 1–5). Vigilantia ist der erste
Producer; Telegram (Text + Foto) und FreeEcho.2 (Chime + Sprache) sind
umgesetzte Sinks, und jedes weitere Channel-Plugin lässt sich als Sink wählen.
Die Regeln pflegst du in den Vigilantia-Einstellungen (Regel-UI).

AIfred soll von sich aus Bescheid geben, wenn etwas Wichtiges passiert —
nicht nur auf Nachfrage. Statt eines kameraspezifischen „Notifiers" bauen
wir eine **generische, plugbare Pipeline**: Vigilantia ist nur der erste
*Producer*, Telegram nur der erste *Sink*. Wenn der Kern agnostisch ist,
kostet jeder weitere Producer/Kanal fast nichts.

## Architektur in einem Satz

Beliebige **Producer** emittieren ein neutrales **`AlertEvent`** an einen
zentralen **Dispatcher**; eine **Regel-Engine** entscheidet (matchen,
deduplizieren, Ruhezeiten), an welche **Sinks** (Channel-Plugins) es geht; die Sinks stellen
proaktiv zu. Der Kern kennt nichts Konkretes — Producer und Sinks docken an.

```
Producer (vigilantia, system, scheduler, …)
        │  emit(AlertEvent)
        ▼
   Dispatcher  ──►  Regel-Engine  ──►  Drossel (Dedup pro Vorkommnis + Ruhezeiten)
        │
        ▼
   Sinks (Channel-Plugins: telegram, discord, email, freeecho2, …)
```

## Der fixe Kern (`aifred/lib/alert_bus.py`)

Bleibt für immer klein und producer-/kanal-agnostisch.

- **`AlertEvent`** — neutrale Dataclass, die Erzeuger-Schnittstelle (seit 5c-2c, 01.12.2026):
  - `producer` (Name des Erzeugers, z.B. `"vigilantia"`; auch der Kanal der Sessions seiner Meldungen), `category`
    (was geschah, in den Worten des Erzeugers; Regeln filtern darauf), `source_id` (wo), `severity`
    (`"info" | "warning" | "critical"`),
  - `title`, `body` (Anzeigetext),
  - `dedup_key` (Drossel-Achse, s.u.),
  - `attachments` (Liste `envelope.Attachment(path, label)`: die Dateien, die mit hinausgehen, in Anzeigereihenfolge,
    jede mit der Beschriftung, die der Erzeuger ihr gibt; ein Kanal, der mehrere trägt, schickt sie zusammen, einer,
    der eine trägt, nimmt die erste passende; Filme spielen in der Browser-Session mit ihrer Beschriftung),
    `media_gallery` (Bild-URLs für die Browser-Session),
  - `describe` (optional: der eigene Beschreiber des Erzeugers, `async () -> str | None`; der Bus fragt ihn nur, wenn
    eine Regel eine Beschreibung will, s.u.),
  - `session_key` (optional: mehrere Quellen eines Geräts teilen sich eine
    Browser-Session), `session_title` (fester Titel der gerouteten Session),
  - `people` (optional: wer da ist, `list[envelope.PersonPresent]`; leer = der Erzeuger sagt dazu nichts): je Person
    `name` (`None` = niemand hat sie erkannt), `address` (wie ein Kanal, der Anwesende anspricht, sie anredet:
    `by_name`, `not` oder `as_stranger`, die Konstanten `ADDRESS_*` in `envelope.py`) und `greeting` (eigene
    Begrüßung, `""` = die allgemeine des Kanals). Der Erzeuger, der weiß, wer da ist, füllt es (Vigilantia aus seiner
    Gesichtserkennung und der Auswahl „An der Tür“ je Person); der Bus reicht es an jeden Kanal als reine Daten in der
    Sink-Metadata weiter (`metadata["people"]`, eine Liste von Dicts mit `name`, `address`, `greeting`; ohne `people`
    kein Schlüssel); ein Kanal, der Anwesende anspricht, liest es, jeder andere ignoriert es. Der Kanal kennt den
    Erzeuger nicht.
  - `timestamp`.
  - Keine producer-spezifischen Felder im Kern: Der Bus importiert kein Modul der Kamera und nennt keins ihrer Wörter,
    kein Kanal liest eine Linse aus einem Dateinamen (Wächter in `tests/test_core_names_no_plugin.py`).
- **`AlertRule`** — `producer`, `sinks` (Liste Kanalnamen, optional
  `"kanal:ziel"`), optionale Filter (`category`, `source_id`,
  `min_severity`), optionale `quiet_hours`, `rule_id`, `compose` (Text-Modus,
  s.u.). Filter sind UND-verknüpft, `None` = beliebig.
- **`AlertDispatcher`** — `emit(event)`: matchende Regeln finden → in Ruhezeiten
  überspringen → deduplizieren → pro Regel an eine `deliver`-Funktion übergeben
  (für Tests injizierbar, Default = `_default_deliver`). Throttle-State:
  `(rule, dedup_key) → letzter Versand`, eingetragen erst nach erfolgreicher
  Zustellung. Der Dispatcher-Kern (Matching + Drossel) bleibt rein und stellt
  selbst nichts zu — das macht die SSoT-Zustellung (s.u.).

Gating wie `armed` (scharf) ist **producer-spezifisch** und bleibt im
Producer (Vigilantia emittiert nur, wenn scharf) — der Kern bleibt agnostisch.

## Plugbare Rollen

1. **Producer** — ruft `get_default_dispatcher().emit(...)`. Eine formale
   Producer-Registrierung (Manifest) gibt es noch nicht; der Vigilantia-Producer
   (`aifred/plugins/tools/vigilantia/vision_alerts.py`) emittiert direkt.
2. **Sink** — kein neuer Sende-Weg: die Zustellung läuft über die **bestehende
   `send_reply`-Methode** der Channel-Plugins (SSoT), gekapselt in
   `message_processor.announce_to_channel(channel, recipient, text, *, sender,
   session_id, attachments, metadata)` — Empfänger-Auflösung (user_mapping →
   erster gemappter User → Allowlist-Fallback) inklusive. Genau
   diese Funktion nutzt auch der **Scheduler** (`_deliver_announce` delegiert
   dorthin). Die Stimme gehört dem Absender: Ein Alarm aus Vorlage oder Bildbeschreibung kommt von keinem
   Agenten (`Sender(title, None)`), ein sprechender Sink liest ihn mit der Stimme „Ansagen“ vor; formuliert ihn
   ein Agent (`compose` `llm` / `vlm+llm`), ist er dessen Antwort-Blase und spricht mit dessen Stimme
   (`Sender.of_agent` des letzten Beitrags). Die Blase behält die Stimme (`voice`), mit ihr liest auch der
   Browser sie wieder vor.
   `send_reply` bekommt die Anhänge als `OutboundMessage.attachments`: Telegram schickt mehrere als Album (höchstens
   zehn je Album, ein Dokument einzeln), einen als eigene Nachricht, die Teile eines zu großen Films mit der
   Beschriftung des Anhangs; Discord hängt das erste Bild an (ein Film kann über seiner Upload-Grenze liegen).
   Ein Sink-Eintrag `"kanal:ziel"` wird von `resolve_announce_targets` in
   konkrete Empfänger expandiert.
3. **Action** (später) — nicht jede Reaktion ist „Nachricht": Webhook,
   Skript, Kamera scharf/unscharf. Channel-Send ist nur *eine* Action-Art.

**FreeEcho.2 (Puck) als Sink — implementiert.** Der Puck hält eine persistente
WebSocket (`_devices[room]`) und akzeptiert seit der Audio-Bus-Refactor-Phase
auch server-initiierte Push-Sequenzen. Wenn der Dispatcher
`announce_to_channel("freeecho2", recipient, text, …)` aufruft, läuft
das durch denselben SSoT-Pfad wie alle anderen Sinks (`send_reply` mit dummy
`InboundMessage(sender="system")`):

- **Ziel-Expansion** (`resolve_announce_targets` fragt den Kanal, `announce_rooms` des Plugins): Sink `"freeecho2"` oder
  `"freeecho2:*"` → alle gerade verbundenen Pucks, `"freeecho2:@gruppe"` → die
  verbundenen Rooms dieser Gruppe aus `data/freeecho2_groups.json`,
  `"freeecho2:<room>"` → dieser Room, aber nur wenn er verbunden ist (sonst kein
  Empfänger, kein Versand). FreeEcho.2 hat keine Allowlist — die Hardware ist
  im LAN, kein Sender-Filter. Jeder Weg (Alarm, Horarium, Werkzeug, Ansage-API)
  expandiert vorher; `_resolve_channel_recipient` kennt keinen Kanal beim Namen.
- **`send_reply`** erkennt den autonomen Aufruf an `sender == "system"`
  (oder `outbound.metadata.proactive=True`) und legt Chime + TTS in die
  **Alert-Queue** des Rooms (`enqueue_alert`, `alert_queue.py`): ein Worker pro
  Room spielt die Einträge nacheinander über den `AudioOrchestrator` ab —
  entweder `play_alarm(tts_pcm, start_tone, end_tone)` (auffälliger `alarm_wav`-Sound)
  oder `play_notification(tts_pcm, start_tone, end_tone)` (sanfter
  `notification_wav`-Sound, optional `notification_end_wav` am Ende) — läuft dabei Musik/Hörbuch/TTS, wird sie
  vorher per `_pause` am Puck angehalten (`pause_for_announcement`, bestätigt) — und wartet vor dem nächsten Eintrag auf das `_done`
  des Pucks (mit einem aus der Wiedergabedauer abgeleiteten Timeout). Der
  Emit-Pfad blockiert nicht. Die Sequenz auf dem Wire:
  `audio_flag(alarm|notification, start_tone)` →
  `audio_start` → PCM-Chunks (0..n) → `audio_end(end_tone)`, danach `done`. Der Puck spielt erst den
  Beginn-Ton, puffert parallel den Stream und wechselt nahtlos auf die Sprache — kein
  „Spricht aus dem Nichts"-Effekt.
- **Sound-Wahl per metadata.audio_type** — `_default_deliver` mappt
  `ev.severity`: `critical` und `warning` → `"alarm"`, sonst (`info`) →
  `"notification"`. Der Wert reist via `announce_to_channel(..., metadata=
  {"audio_type": ...})` durch und wird vom Channel ausgelesen; mehr trägt die Sink-Metadata nicht (außer `people`, wenn der Erzeuger
  sagt, wer da ist, s. `AlertEvent.people`). Andere Sinks (Telegram, Email, …) ignorieren das
  Feld stillschweigend. Schema-Drift (unbekanntes `audio_type`) fällt auf
  `"notification"` zurück, damit ein Caller-Bug nicht den Push verschluckt.
- **User-Wake-Reply** bleibt unverändert (kein Chime), weil `send_reply`
  dort `original.sender == "<room>"` sieht statt `"system"`.

Tests: `tests/test_freeecho2_proactive_push.py` — Recipient-Resolver,
send_reply-Routing (system-Sender vs. metadata.proactive vs. silent_reply),
audio_type-Mapping (alarm vs. notification vs. unknown-Fallback) und
alert_bus-Severity-Mapping (critical/warning → alarm, info → notification);
`tests/test_freeecho2_alert_queue.py` — die Alert-Queue pro Room.

## Zustellung & Modi (SSoT, ein Weg für alle Text-Modi)

`_default_deliver(ev, rule)` ist die eine Zustellung — alle Text-Modi teilen
sie:

1. **Text erzeugen** je `compose`-Modus (Regel-Feld `compose`, sonst
   `config.ALERT_COMPOSE_DEFAULT`, derzeit `"template"`):
   - `"template"` — fester Formatstring aus `AlertEvent` (deterministisch,
     kein LLM).
   - `"llm"` — `_compose_via_llm` baut eine synthetische `InboundMessage` und
     ruft **`process_inbound`** (AIfred formuliert; legt dabei selbst die
     Session an — wie der Scheduler). Sieht nur Titel und Body, nicht das Bild.
   - `"vlm"` — der Bus fragt den Beschreiber des Erzeugers (`AlertEvent.describe`, nach der Drossel, also einmal je
     Vorkommnis); die Beschreibung kommt in den Body. Vigilantia (`vision_alerts._describe_happening`) lässt das
     aktive VLM das Vorkommnis beschreiben (die Bildserie des Clusters, sonst den Einzelmoment Zoom + Weitwinkel) und
     schreibt die Beschreibung in die Ereignisse von Vigilantia zurück; eine Burst-Zusammenfassung bringt ihre Beschreibung
     fertig mit (ein Beschreiber, der sie nur zurückgibt). Der Modus heißt nach dem Bildmodell, mit dem der erste
     Erzeuger beschreibt; gespeichert in `data/alert_rules.json`.
   - `"vlm+llm"` — VLM-Beschreibung, dann formuliert AIfred damit als Kontext
     den finalen Text.

   Scheitert LLM oder der Beschreiber, bleibt der Template-Text (ein Fehler des Beschreibers kostet nur die
   Beschreibung, laut im Log). Vigilantias Beschreibung landet in den Ereignissen von Vigilantia (`apply_cluster_description`), der
   nächtliche bulk-describe überspringt sie.
2. **Browser-Session** (Kontroll-Trail): `record_autonomous_turn` schreibt den
   Turn über dieselben Primitive wie `process_inbound` (`routing_table` +
   `create_empty_session` + `update_chat_data` + `write_hub_notification`) →
   erscheint als **normale Session** im Browser, mit `media_gallery` als
   Bildern und den Filmen unter den Anhängen als Player mit ihrer Beschriftung. (Im LLM-Modus hat das schon
   `process_inbound` erledigt.)
   `session_title` wird gesetzt, solange die Session keinen Titel hat.
3. **Kanäle**: `announce_to_channel` pro Sink (und pro expandiertem Empfänger)
   der Regel (SSoT, s.o.), mit der `session_id` des Alerts — eine Antwort auf
   eine Alarm-Mail landet so in dieser Session.

Eine Browser-Session zählt selbst als Zustellung — Alerts sind also auch dann
sichtbar (im Browser), wenn ein Kanal mal nicht konfiguriert ist.

## Live-Clustering (Fundament, ersetzt Batch-only)

Live-Alerts feuern im Moment der Erkennung — **bevor** der Describe-Lauf
clustert. Damit der Alert-`dedup_key` „ein Alert pro Vorkommnis" leisten
kann (statt blinder Zeit-Cooldown), läuft das Clustering **live im
Watcher**.

- Der Matching-Kern ist der **`IncrementalClusterer`** in `vision_cluster`
  (zustandsbehaftet pro Quelle, ein offener Cluster): Ein Event schließt sich
  an, solange die Lücke zum letzten Event ≤ `VISION_CLUSTER_GAP_SECONDS` ist und
  die Gesamtdauer ≤ `VISION_CLUSTER_MAX_SECONDS`, sonst beginnt ein neues
  Vorkommnis. Der pHash dient nur als ID-Suffix und Gültigkeitscheck
  (0 = unbrauchbar), nicht zum Splitten; die ID
  `{source-slug}-{start-ts}-{hash-prefix}` ist deterministisch.
- Der **Watcher** berechnet den pHash aus dem In-Memory-Frame
  (`_cluster_id_for`, billiger als Disk-Reread im Batch) und schreibt den
  `cluster_id` direkt beim Event-Speichern.
- `cluster_events` (Batch) bleibt als **Backfill** für Events ohne
  `cluster_id` (Altbestand / Watcher war aus) — selber Kern, SSoT.
- Der bulk-describe-Lauf clustert nur Events ohne `cluster_id` und
  beschreibt jedes Vorkommnis einmal als Keyframe-Sequenz.

Nebeneffekte: die „Frische-Lücke" in `vigilantia_query_events` (frische Events
ohne `cluster_id`) verschwindet, und der Describe wird schlanker.

Restrisiko: Watcher-Neustart setzt offene Cluster zurück → ein Vorkommnis
über den Neustart wird gesplittet (selten, vertretbar).

## Throttling / dedup

- Ein nicht-leerer `dedup_key` kennzeichnet ein Vorkommnis: Jede Wiederholung
  desselben Keys wird unterdrückt, solange der Dispatcher ihn sich merkt
  (`ALERT_DEDUP_RETENTION_SEC`, 1800 s); ein neuer Key alarmiert sofort.
  Events ohne Key werden nie gedrosselt. Einen Zeit-Cooldown pro Regel gibt es
  nicht (mehr).
- Vigilantia: `dedup_key` = `cluster_id` (ein Alert pro Vorkommnis; zwei
  verschiedene Personen kurz nacheinander = zwei Cluster = zwei Alerts),
  Fallback `source_id:category`. Die Burst-Meldungen (`BurstReport`, bei Quellen
  mit Face-Hunt-Burst) hängen einen Laufindex an (`…:burst-report-<n>`): Dort
  sind mehrere Meldungen pro Vorkommnis gewollt, aber wenige. Während des Bursts gibt es nur Text, keine
  Bilder und keine Beschreibung (kein Beschreiber, keine Anhänge, keine Galerie):
  eine Erstmeldung (`burst_report_deadline_sec`) mit dem Ergebnis der Gesichts- bzw. Personenerkennung
  (Namen, unbekannt/unsicher, Personenzahl im Titel),
  danach nur kurze Text-Hinweise bei echten Neuigkeiten (neuer Name, Band-Upgrade,
  mehr Personen; ein Hinweis wartet
  `VISION_BURST_NEWS_SETTLE_SEC`, bis sich der Stand beruhigt hat, damit schnell
  aufeinanderfolgende Erkennungen EINE Nachricht ergeben) und zum
  Burst-Ende der Abschluss (`BurstReport.finish`, bei JEDEM normal beendeten Burst, auch ohne Meldung, nicht bei
  Abbruch). `vision_burst_media.finish_burst_media` arbeitet in fester Reihenfolge auf der EINMAL festgehaltenen Menge
  der Ereignisse des Vorkommnisses mit Einzelbild (`VisionStore.list_cluster_frame_events`): (1) je Linse ein Film,
  (2) EINE Beschreibung aus denselben Bildern (`vision_event_summary`, ohne Bildnummern), an alle Ereignisse der Menge
  geschrieben (kein Beschreiber frei: Info-Zeile, echter Fehler: Warnung, Burst ohne Beschreibung), (3) nur wenn alle
  Filme da sind, die Einzelbilder löschen und ihre Pfade leeren (`drop_event_frames`; sonst bleiben sie). Danach, nur
  mit Beobachtung, die Zusammenfassung ohne Standbild und Galerie, mit der fertigen Beschreibung (ihr Beschreiber gibt
  sie nur zurück, beschrieben wird nicht neu; im Text nur bei "vlm" in der Regel) und den Filmen. Die Filme: je Linse (Weitwinkel, Zoom) mit
  mindestens einem Bild ein Film aus allen Burst-Bildern (auch denen, auf denen nichts erkannt wurde — sie bleiben als `edge_ai_burst_frame`-Film-Bilder erhalten) samt Vorlauf
  (`vision_film`, MP4 unter `data/vigilantia/films/`, `<Vorkommnis>_<HHMMSS des ersten Bildes>_<Linse>.mp4`, jede Linse in ihrer vollen Auflösung (Leinwand = größtes Bild des Films, der Vorlauf wird mit Rändern hochskaliert), `VISION_FILM_KEYFRAME_SEC` Schlüsselbild-Abstand, als `AlertEvent.attachments` mit der Linse als Beschriftung
  (`vision_film.film_label`, „Weitwinkel“/„Zoom“); Telegram als Album aus bis zu 10 Videos/Fotos (mehr gehen in
  ein weiteres Album), Browser-Session als Player; ein Video über dem 50-MB-Limit der Bot-API schneidet nur Telegram per `lib/video_split.py` ohne Neukodieren an Schlüsselbildern in Teile unter dem Limit: die Teile folgen einander als eigene Nachrichten an seiner Stelle, „Weitwinkel – Teil 2/3“; die Datei auf der Platte bleibt ein Stück. Die Grenze gilt je Anfrage, nicht je Datei: Ein Album, dessen Dateien zusammen darüber liegen, wird zuerst aufgeteilt, in mehrere Alben oder Einzelnachrichten in seiner Reihenfolge, die Bildunterschrift an der ersten, der Rest eines langen Textes nach dem letzten Film; geschnitten wird nur ein Film, der allein über der Grenze liegt; vorher scheiterte am 22.11.2026 ein Weitwinkel- mit Zoom-Film, 44,5 + 13,0 MB, mit „413 Request Entity Too Large“). Der
  Burst ist so der kleine Film des Vorkommnisses von der ersten bis zur letzten
  Detektion — den Verlauf zeigen die Bilder, nicht ein Text pro Zwischenstand.
  Die Kopfzeile nennt den Moment des Vorkommnisses (Beginn, in der Zusammenfassung
  Beginn bis Ende), nicht den des Versands.
  Ohne Burst (Einzel-Alert) sind die Anhänge das Standbild der Subjekt-Ansicht (Zoom) und die Weitwinkel-Ansicht
  desselben Moments; Galerie und Beschreibung wie bisher. Die Versand-Sperre des `BurstReport` (kein zweiter
  Versand gleichzeitig, eine fällige Meldung wird nachgeholt) bleibt, weil auch ein reiner Text über
  Netzwerk-Kanäle und den compose-Modus `llm` Sekunden dauern kann.
- Andere Producer würden eigene Keys liefern (Scheduler → Task-ID,
  System → Metrik-Name).
- Pro Regel optionale `quiet_hours`. Zusätzlich filtert der Vigilantia-Producer
  pro Kamera (Quellen-Settings): `alerts_enabled`, `alert_types`,
  `quiet_enabled` + `quiet_start`/`quiet_end` (beide `"HH:MM"`, über Mitternacht
  korrekt; `vision_autostart.in_clock_window`).

## Regel-Config

Zentral in `data/alert_rules.json` — eine JSON-Liste von Regel-Objekten.
**Fehlt die Datei → keine Regeln → keine Alerts** (sicherer Default; das
Feature aktiviert sich erst, wenn es Regeln gibt). Unbekannte Keys
werden ignoriert (Schema darf wachsen). Beispiel:

```json
[
  {
    "rule_id": "vigilantia-face_unknown",
    "producer": "vigilantia",
    "category": "face_unknown",
    "source_id": null,
    "min_severity": "info",
    "sinks": ["telegram", "freeecho2"],
    "compose": "vlm",
    "quiet_hours": [22, 7]
  }
]
```

`category`/`source_id` = `null` heißt „alle". `sinks` sind Kanalnamen aus
dem `plugin_registry`, optional mit Ziel (`"freeecho2:@unten"`).
`quiet_hours` `[start, end]` (lokal, wraps über Mitternacht). Geladen von
`get_default_dispatcher()`; `reload_rules()` baut den Dispatcher live neu auf
(der Throttle-State wird dabei zurückgesetzt).

**Regel-UI:** Die Vigilantia-Einstellungen (`GET`/`PATCH /api/vigilantia/alert-rules`, `api/vigilantia.py`) zeigen eine
Zeile pro Kategorie von Vigilantia (`person`, `vehicle`, `animal`, `face_known`, `face_unsure`, `face_unknown`;
`vision_alerts.VISION_RULE_CATEGORIES`), je einen Schalter pro eingeschaltetem Kanal und einen „Bild-Text"-Schalter
(`compose: "vlm"`). Die Sicht je Kategorie gehört dem Erzeuger (`vision_alerts.vision_rules`,
`change_vision_rule`); der Bus bietet nur die Regeldatei an (`alert_bus.rule_entries`, `save_rule_entries`, das
`reload_rules()` ruft). Änderungen schreiben `data/alert_rules.json` (`rule_id` = `vigilantia-<category>`) — wirksam ohne
Service-Neustart.

## Künftige Producer (kein Vorbau, nur Andocken)

System-Health (GPU-Temp, Disk, Dienst-Crash), Scheduler/Erinnerungen,
Fertig-Meldungen langer Tasks (Deep-Research, Kalibration), Schwellwert-
Watchdogs, Kalender/EPIM. Jeder = „ein `AlertEvent` `emit`en".

## Arbeitspakete

1. **Kern** — `AlertEvent`, `AlertRule`, `AlertDispatcher` (Matching +
   Drossel). Reine lib, unit-testbar ohne I/O. — erledigt
2. **Live-Clustering** — inkrementeller Clusterer (SSoT), Watcher schreibt
   `cluster_id` bei Erkennung, Batch wird Backfill, Describe entschlackt. — erledigt
3. **Telegram-Proaktiv-Send** — Sink-Fähigkeit „send an Ziel", Text + Foto. — erledigt
4. **Vigilantia-Producer** — `emit` aus dem Watcher (scharf), `dedup_key = cluster_id`. — erledigt
5. **Zentrale Regel-Config** + Verdrahtung. — erledigt
6. **Tests + Checks** (`tests/test_alert_bus.py`, `tests/test_vision_alerts.py`,
   FreeEcho.2-Tests s.o.); Regel-UI — erledigt; weitere Producer/Sinks — offen.

## Status & offene Punkte

Umgesetzt: Kern (Paket 1), Live-Clustering (2), Telegram-Proaktiv-Send (3),
Vigilantia-Producer + Regel-Config + Verdrahtung (4/5), Regel-UI, FreeEcho.2-Sink,
compose-Modi `template`/`llm`/`vlm`/`vlm+llm`. Der Vigilantia-Producer meldet
Gesichter (`face_known`, `face_unsure`, `face_unknown`), Personen (`person`)
und Edge-AI-Objekte (`vehicle`, `animal`) scharfer Kameras; bei Quellen mit
Face-Hunt-Burst gehen Gesichts- und Personen-Erkennungen als Burst-Meldungen (Text, Zusammenfassung mit Film)
raus, sonst als Sofort-Alert.

Offen / später:
- Producer-Registrierung formalisieren (Manifest) — die Regel-UI kennt derzeit
  nur die festen Kategorien von Vigilantia; der Vigilantia-Producer emittiert direkt.
- Weitere Producer (System-Health, Scheduler als Alert-Producer).
- Actions (Webhook, Skript, Kamera scharf/unscharf).
