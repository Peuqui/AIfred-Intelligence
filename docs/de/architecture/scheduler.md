# Scheduler & Proaktive Features

> **English version:** [scheduler.md](../../en/architecture/scheduler.md)

**Stand:** 2026-12-01

Das Horarium (Werkzeuge `horarium_*` in `lib/horarium_tools.py`, die Engine dahinter in `lib/scheduler.py`) ist Kern und kein Plugin mehr (seit 01.12.2026): Die Werkzeuge sind immer da, die Scheduler-Schleife läuft als Hintergrundteil des Kerns (`plugin_background._core_parts`, Name `scheduler`, im Message-Hub-Thread). Anhalten lässt es sich mit dem Schalter „Horarium pausiert“ ([Horarium pausieren](#horarium-pausieren)). Benutzersicht: [Horarium](../guides/horarium.md).

AIfred kann zeitgesteuert eigenständig handeln — ohne dass ein User eine Nachricht schickt.
Jobs laufen in isolierten Sessions mit Security-Tier-Enforcement.

---

## Architektur

```
                    ┌─────────────────────────────────┐
                    │          Message Hub             │
                    │   (Background Worker Manager)    │
                    └──────────┬──────────────────────┘
                               │
          ┌────────────────────┼────────────────────┐
          │                    │                    │
   Channel Workers      Scheduler Worker     Webhook API
   (Email, Discord)     (prüft jede Min)    (/api/agent/trigger)
          │                    │                    │
          └────────────────────┼────────────────────┘
                               │
                    ┌──────────▼──────────┐
                    │  Isolierte Session   │
                    │  (zufällige ID)      │
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
                    │   AIfred Engine     │
                    │   (mit max_tier +   │
                    │  channel="scheduler")│
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
                    │   Delivery Mode     │
                    │   review/announce/  │
                    │   webhook           │
                    └─────────────────────┘
```

---

## Job-Typen

| Typ | Expression | Beschreibung |
|-----|-----------|-------------|
| `cron` | `0 8 * * *` | Klassisches 5-Feld-Cron nach Vixie-Regeln (`lib/cron.py`), Ortszeit |
| `interval` | `300` | Feste Intervalle in Sekunden |
| `once` | `2026-04-01T10:00:00` | Einmalige Ausführung zu ISO-Zeitpunkt |

### Cron-Beispiele

| Expression | Bedeutung |
|-----------|-----------|
| `0 8 * * *` | Täglich um 8:00 |
| `*/30 * * * *` | Alle 30 Minuten |
| `0 9 * * 1-5` | Werktags um 9:00 |
| `0 0 1 * *` | Monatlich am 1. um Mitternacht |
| `0 8,14,20 * * *` | Dreimal täglich (8, 14, 20 Uhr): EIN Job mit einer Liste von Stunden |
| `0 */4 * * *` | Alle 4 Stunden |

### Ende eines Zeitplans

`cron`- und `interval`-Jobs können ein Ende haben (`ends_at`, optional): ein Tag `JJJJ-MM-TT` (der Tag läuft noch bis zum
Abend mit) oder ein Zeitpunkt `JJJJ-MM-TTTHH:MM` (danach kein Lauf mehr). Liegt der nächste Lauf nach dem Ende, wird der Job
nach seinem letzten Lauf ausgeschaltet (`enabled = 0`, wie ein einmaliger Job; Historie und Einstellungen bleiben). Ein
Ende vor dem ersten Lauf lehnt der Scheduler beim Anlegen und Ändern ab, ein abgelaufener Job lässt sich erst nach einem
späteren Ende wieder einschalten. Für `once` gibt es kein Ende. Das Format prüft `parse_ends_at` in `lib/scheduler.py`.

---

## Job Store (SQLite)

Persistiert in `data/scheduler/jobs.db`. Jobs überleben Neustarts.

```sql
CREATE TABLE jobs (
    job_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    schedule_type TEXT NOT NULL,     -- 'cron', 'interval', 'once'
    schedule_expr TEXT NOT NULL,     -- Cron-Expr, Sekunden, oder ISO-Timestamp
    payload TEXT NOT NULL,           -- JSON: message, agent, delivery, channel, ...
    keeps_notes INTEGER NOT NULL,    -- Schalter „Akte führen“ (0/1), siehe „Akte führen“
    max_tier INTEGER NOT NULL,       -- Security-Tier (siehe security-architecture.md)
    enabled INTEGER NOT NULL,
    created_at TEXT,
    last_run TEXT,
    next_run TEXT,
    retry_count INTEGER,
    ends_at TEXT                     -- NULL = kein Ende; JJJJ-MM-TT oder JJJJ-MM-TTTHH:MM
);
```

### Job Payload

```json
{
    "message": "Fasse meine ungelesenen E-Mails zusammen",
    "agent": "aifred",
    "delivery": "announce",
    "channel": "discord",
    "recipient": "",
    "webhook_url": "",
    "metadata": {}
}
```

Optional dazu die Plan-Felder `frame`, `parts`, `columns` (siehe „Jobs mit Teilaufträgen“).

### Akte führen (`keeps_notes`)

Jeder Job hat einen Schalter „Akte führen“, eine eigene Spalte der Tabelle `jobs` (wie `max_tier` und `ends_at`, nicht im
Payload). Die Akte ist die Notizdatei des Jobs im Arbeitsbereich (`lib/job_notes.py`, Ordner `jobs/<name>_job-<id>`), in
der der Job festhält, was er bei späteren Läufen wissen muss: Beobachtungen über Wochen, Preisverläufe, schon Verwendetes,
das sich nicht wiederholen soll. Sie lohnt sich, wenn der Job über Läufe hinweg etwas wissen muss, nicht, wenn jeder Lauf
alles frisch holt (etwa eine Tagesübersicht aus Kalender und Mails).

`_keeps_notes(job)` entscheidet für jeden Lauf an einer Stelle: Der Schalter ist an **und** der Job hat die Stufe
`TIER_WRITE_DATA` **und** sein Agent hat `read_file` und `write_file` (`job_notes.agent_can_keep_notes`). Nur dann bekommt
der Lauf den Notiz-Prompt (`scheduler/notes` bzw. `scheduler/notes_new`, bei Jobs mit Teilen `scheduler/plan_notes_hint`),
wird der Job-Ordner angelegt bzw. nach dem Job-Namen umbenannt (`job_notes.sync`) und trägt der Code neue Quellen in die
Akte ein (`_append_new_sources`). Ist der Schalter aus, geschieht nichts davon: kein Notiz-Prompt, kein `sync`, kein
Anhängen. Schaltet man ihn aus, bleibt eine vorhandene Akte unberührt liegen; das Löschen des Jobs löscht den Ordner wie
bisher.

Datentabellen: Der Notiz-Prompt verlangt für Messwerte und Verläufe eine CSV-Datei mit Kopfzeile und fester Schlüsselspalte im
Job-Ordner. Liegt dort eine Tabelle (`job_notes.data_tables`, Endungen aus `SCHEDULER_DATA_TABLE_SUFFIXES`, derzeit `.csv` und
`.tsv`), hängt `_notes_text` den Baustein `scheduler/notes_data` mit den Dateinamen an: Was jeder Lauf aus der Tabelle braucht
(Tiefstwerte, Trends, Vergleiche), rechnet ein Python-Skript im selben Ordner, das der erste Lauf schreibt und jeder weitere
nur ausführt und bei Bedarf verbessert; Zahlen im Bericht kommen aus seiner Ausgabe. Ein Job ohne Tabelle bekommt den Baustein
nicht. Grund (26.11.2026): Jeder Lauf schrieb seine Auswertung neu, und die Zahlen schwankten von Lauf zu Lauf (falsche Daten
der Tiefstpreise, ein „neuer Tiefstpreis“, der seit Tagen in der Tabelle stand).

`keeps_notes` hat keinen Standardwert: `JobStore.add` und `update` verlangen es, ebenso die API (`JobWrite`) und das
Werkzeug `horarium_create` (Pflicht beim Anlegen, damit das Modell entscheidet oder den Benutzer fragt; bei
`horarium_update` optional). Eine Datenbank aus der Zeit davor bekommt die Spalte einmal beim Start (`_ensure_schema`);
dabei werden alle vorhandenen Jobs ausdrücklich auf an gesetzt, denn bisher führte jeder Job, der die Stufe und die
Werkzeuge hatte, eine Akte. Das Verhalten bestehender Jobs bleibt damit gleich.

### API

```python
from aifred.lib.scheduler import get_job_store

store = get_job_store()

# Job anlegen
job = store.add(
    name="morning_summary",
    schedule_type="cron",
    schedule_expr="0 8 * * *",
    payload={"message": "Fasse meine E-Mails zusammen", "delivery": "announce", "channel": "discord"},
    keeps_notes=False,   # Pflicht: Akte führen ja oder nein
    max_tier=1,
)

# Jobs auflisten
all_jobs = store.list_all()
active_jobs = store.list_all(enabled_only=True)

# Job löschen
store.delete(job.job_id)

# Job aktivieren/deaktivieren
store.enable(job.job_id, enabled=False)
```

---

## Delivery Modes

Wohin geht das Ergebnis eines Jobs?

| Mode | Beschreibung |
|------|-------------|
| `review` | Notification in der Web-UI, User prüft in Session (Default) |
| `announce` | An einen Channel senden (Discord, Telegram, E-Mail) oder auf den FreeEcho-Pucks vorlesen |
| `webhook` | HTTP POST an externe URL (z.B. Home Assistant) |

Die Notification kommt bei jedem Modus, `announce` und `webhook` liefern
zusätzlich aus.

### Ein Job-Lauf

- **Job-Prompt:** `build_job_prompt()` baut die Nachricht an den Agenten aus
  `prompts/<lang>/scheduler/`: Job-Name, wohin die Antwort geht
  (`delivery_<mode>.txt`), die bisherigen Läufe und der Auftrag. Bei einem Job mit Teilaufträgen
  kommen die Ergebnisse der Teile dazu (siehe „Jobs mit Teilaufträgen“); ein Lauf besteht dann aus den Teilen und dem
  Abschluss, bei jedem anderen Job aus genau diesem einen Prompt.
- **Historie pro Job:** Tabelle `job_runs` hält, was jeder Lauf zugestellt hat,
  unabhängig von den Sessions und nur für die neuesten `SCHEDULER_HISTORY_RUNS`
  Läufe pro Job; die Jobs-Seite zeigt sie. In den Prompt gehen nur die Zeiten
  dieser Läufe („Bisherige Läufe dieses Jobs (neueste zuerst): …“,
  `scheduler/history.txt`, `build_job_prompt`), nie die zugestellten Texte; beim
  ersten Lauf steht dort `scheduler/history_empty.txt`. Was ein Job über Läufe
  hinweg exakt behalten muss, soll er laut Job-Prompt in die Notizen oder ins
  Gedächtnis schreiben. Jeder Lauf hat eine eigene Session.
- **Die ganze Antwort:** Zugestellt und protokolliert wird die Antwort, wie
  sie im Browser erscheint, ohne Denkblöcke — derselbe `outbound.text`, den
  jede Kanal-Antwort bekommt. Bis 04.10.2026 ging nur der Text nach dem
  letzten Tool-Call raus; schrieb der Agent die Nachricht zuerst und
  aktualisierte danach sein Gedächtnis, kam nur der Schlusssatz an. Gegen
  Arbeitsnotizen in der Zustellung steht der Job-Prompt, und auf dem eigenen
  Zustellkanal fehlt die Sende-Aktion (die Notizen vom 15.09. stammten aus Versandversuchen
  des Agenten). Liefert der Lauf keinen Text, schlägt der Job fehl.
- **Kein doppelter Versand:** Im Scheduler-Lauf fehlt nur das Sende-Werkzeug des
  eigenen Zustellkanals (`Tool.outbound_channel`, `security.may_send_outbound`,
  die Zustellung steht in den Metadaten unter `DELIVERY_CHANNEL_KEY`), beim
  `email`-Werkzeug die Aktion `send`, wenn per Mail zugestellt wird. Das gilt
  auch für Sub-Agenten des Laufs. Die anderen Kanäle stehen dem Agenten offen,
  laut Job-Prompt aber nur, wenn der Auftrag es ausdrücklich verlangt.
- **Gedächtnis:** Jobs laufen als Owner und dürfen Erinnerungen schreiben;
  das Gedächtnis hängt am Owner-Kontext, nicht am Tier des Jobs (Standard eines
  Jobs: `JOB_DEFAULT_TIER = TIER_WRITE_DATA`, siehe security.md, Gedächtnis nur
  für den Owner).
- **Agent-Einstellungen:** Denken, Reasoning-Stufe und Sampling kommen aus
  den Agent-Einstellungen des Hauptfensters.

### announce

Der Job-Name wird zum Betreff (bei Kanälen mit Betreff, also E-Mail).
Benötigt `channel` und optional `recipient` im Payload:
```json
{"delivery": "announce", "channel": "discord", "recipient": ""}
```

Auf `freeecho2` wird die Antwort in den Räumen vorgelesen, über denselben Weg wie
das Werkzeug `freeecho2_announce` und die Ansage-API (`resolve_announce_targets`, das
die Räume beim Kanal erfragt: `speaks_in_rooms`, `announce_rooms`; `announce_into_rooms`). `recipient` ist ein Raum, `@gruppe` oder `*`; ohne Angabe
gehen alle verbundenen Pucks. `audio_type` wählt den Ton davor (`notification`,
`alarm`), gesprochen wird als der Agent des Jobs, mit dessen Stimme (die Stimme gehört dem Absender). Der Job-Prompt sagt dem Agenten,
dass er zum Hören schreiben soll.

**Fester Text:** Mit `"fixed_text": true` startet kein Modell, `message` geht
wörtlich und pünktlich raus (`_deliver_fixed_text`), auf jedem Kanal, ohne Karte
und ohne Sitzung. Für Wecker und einfache Erinnerungen. Kommt der Text nicht an,
schlägt der Job fehl. Ein Job mit Modell braucht erst den Modellstart (kalt rund
5 Minuten), er muss für eine feste Uhrzeit also früher angesetzt werden.

### webhook

Benötigt `webhook_url` im Payload:
```json
{"delivery": "webhook", "webhook_url": "http://homeassistant.local:8123/api/webhook/aifred"}
```

POST-Body:
```json
{
    "job_name": "morning_summary",
    "job_id": 1,
    "result": "Du hast 3 ungelesene E-Mails...",
    "timestamp": "2026-03-30T08:00:05"
}
```

---

## Jobs mit Teilaufträgen

Ein umfangreicher Auftrag (viele Positionen, mehrere unabhängige Gruppen) passt nicht in einen einzigen Prompt: Das
Modell lässt Positionen still fallen oder kopiert Werte aus früheren Läufen. Deshalb kann ein Job einen Plan tragen. Die
Regie führt dann der Code, nicht das Modell; die Ablaufsteuerung selbst ist die Plan-Engine, die auch das
Chat-Werkzeug `run_task_plan` benutzt und in [Aufgabenpläne](task-plan.md) beschrieben ist. Ein Job ohne `parts`
bleibt ein Lauf mit genau einem Prompt, ohne Sonderweg.

### Payload-Felder

Zusätzlich zu `message` (bei einem Plan der Abschlussauftrag) kennt die Payload drei optionale Felder, alle in
`lib/task_plan.py` (`TaskPlan`, `PLAN_KEYS`):

- `frame`: Text, der für alle Teile gilt (worum es geht, was ein guter Fund ist, was zu meiden ist). Genannte Quellen
  sind Startpunkte, keine Grenze.
- `parts`: Liste von Teilaufträgen mit `id`, `title`, `task` (vollständig, der Teil sieht das Gespräch nicht) und
  `positions`, einer Liste aus `id` und `name`. Jede Position bekommt im Lauf mindestens einen Eintrag.
- `columns`: die typisierten Felder der Einträge dieses Jobs, je `name` und `type` (`text`, `zahl` oder `link`), für
  Werte, die jeder Eintrag festhält (z. B. Shop, Preis, Verfügbarkeit).

`job_problem` prüft die Payload vor dem Speichern und ruft bei jedem dieser Felder `plan_problem` auf, die eine Prüfung
für Horarium und Chat-Werkzeug: Form der Felder, eindeutige Teil-, Positions- und Spaltennamen, kein Teil ohne
Positionen, die Positions-ID `zusatz` ist reserviert (Funde außerhalb der Liste), Spaltennamen dürfen nicht
`position_id`, `status`, `befund`, `quelle` oder `neue_quellen` heißen, bekannte Spaltentypen, und Teile schließen sich mit `fixed_text` aus. Rahmen oder Spalten ohne Teile lehnt die Prüfung ab
(`plan_no_parts`), sie würden im Lauf sonst still übergangen. Gelaufen wird der Plan nur, wenn `parts` nicht leer ist.

### Ablauf eines Laufs

`_execute_job` legt die Sitzung an und macht den ganzen Lauf zu ihrer Pipeline; `_run_job` startet bei einem Job mit Teilen
zuerst `_run_plan_parts`, dann den Abschluss.

1. **Sitzung und Pipeline.** Der Lauf bekommt wie jeder andere eine frische `channel_id`; `_execute_job` legt die Sitzung
   sofort über `message_processor.session_for_channel("scheduler", channel_id)` an, damit die Teile in derselben Sitzung
   arbeiten, die der Abschluss später über seine Route findet, und trägt den Task des Laufs mit `register_pipeline` als
   Pipeline dieser Sitzung ein. Der ganze Lauf (Teile, Abschlusszug, Zustellung) ist damit ein Zug der Sitzung: Eine
   Chat-Nachricht in dieser Sitzung wartet in der Warteschlange (`pending_messages`) und startet danach
   (`start_next_turn` am Ende des Laufs), die Oberfläche zeigt „läuft“ (`is_pipeline_running`), und der Stopp
   (`cancel_pipeline`) bricht den Lauf ab. Ein abgebrochener Lauf zählt als Fehlschlag (`mark_failed`, der nächste
   Termin rückt weiter); die Scheduler-Schleife läuft weiter. Der Abschlusszug läuft inline in diesem Task und lässt die
   Eintragung stehen (`turn_service.run_turn`).
2. **Teile nacheinander.** Die Plan-Engine startet je Teil einen Sub-Agenten mit frischem Kontext (Rahmen und Teil, dazu,
   wenn der Job eine Akte führt, der Hinweis auf die Notizdatei). Er läuft als
   Agent des Jobs, ohne Persona, mit den Stufen des Jobs, aber ohne Senden: erlaubt sind alle Stufen bis `max_tier` des
   Jobs außer `TIER_COMMUNICATE`. Die Plugin-Einstellung „Erlaubte Tiers“ des Sub-Agent-Plugins gilt hier nicht.
   Zugestellt wird allein vom Horarium.
   Zwei Grenzen gelten je Teil. Das Zeitlimit `PLAN_PART_TIMEOUT_SECONDS` (`config.py`, Standard 1800 s = 30:00 min, per
   Umgebungsvariable änderbar) deckt Lauf und Nachforderung des Teils zusammen ab: Danach bricht die Engine den Teil ab,
   er scheitert mit dem Grund „Zeitlimit von … überschritten“ (`task_plan/part_timeout.txt`), die Einträge bis dahin
   bleiben gültig, die nächsten Teile laufen weiter; ein hängender Teil blockiert so nicht mehr die serielle Schleife.
   Jeder Teil hat sein eigenes Werkzeug-Set und damit seinen eigenen Schleifenbrecher
   (`SECURITY_MAX_IDENTICAL_TOOL_CALLS`, gezählt je Anfrage an das Modell); eine feste Obergrenze für die Zahl der
   Werkzeugaufrufe gibt es nicht. Beides gilt auch für `run_task_plan` im Chat.
3. **Eintragen und Abrufprüfung.** Der Teil meldet seine Ergebnisse über das Werkzeug `plan_record`. Ein Eintrag mit
   Status `gefunden` wird nur angenommen, wenn die Quelle in diesem Lauf wirklich abgerufen wurde.
4. **Genau eine Nachforderung.** Bleiben Positionen ohne Eintrag, bekommt derselbe Sub-Agent einmal die Liste der noch
   offenen. Was danach fehlt, gilt als „nicht geprüft“.
5. **Teilfehler.** Wirft ein Teil eine Ausnahme oder überschreitet er das Zeitlimit, steht er mit seinem Grund im
   Ergebnis, und die nächsten Teile laufen weiter. Eine Ausnahme außerhalb der Teile (Notizen) lässt den ganzen Lauf
   scheitern; endet die Engine ohne Ergebnis, ist das ebenfalls ein Fehler.
6. **Bubbles während des Laufs.** Gleich beim Start steht eine Bubble: eine Zeile „Job … gestartet: N Teilaufträge“ und
   ein zugeklappter Block mit den Teilen und ihren Positionen (`_plan_started_bubble`). Nach jedem Teil folgt dessen
   eigene Bubble (`PartDone`-Ereignis der Engine, `_part_bubble_artifacts`): genau ein aufklappbarer Block ohne Text
   drumherum. Seine Titelzeile, auch zugeklappt (Handy) sichtbar, trägt Teil und Stand („Teil 1/4 · Titel: N von M
   Positionen, K Einträge, Dauer“, bei Lücken „, nicht geprüft: …“, bei einem gescheiterten Teil „gescheitert:
   Grund“); aufgeklappt stehen die Transkripte des Teils (ein Collapsible enthält nur Abschnitte aus Text, Denken und Code, die Transkripte stehen
   deshalb als Abschnitte darin, das Denken jedes Sub-Agenten als eigener verschachtelter Block; Seiten und Bilder, die ein Sub-Agent erzeugt hat, folgen als eigene Artefakte unter
   dem Block). Alle Bubbles gehen über `record_chat_only_bubble` nur in den Chatverlauf (das Modell sieht sie nie,
   `llm_history` bleibt unberührt) und erreichen offene Tabs sofort als `message_added`. Die Dauer ab 60 s als
   Minuten:Sekunden. Reihenfolge im Verlauf: Start, Teil 1 … Teil N, Anfrage des Abschlusses, Antwort, Zählzeile.
   **Debug-Konsole der Sitzung.** Jeder Lauf, auch einer ohne Teile, beginnt dort mit einer Kopfzeile („⏰ Horarium job
   '…' (id=N) starts · agent … · N parts one after the other, then the closing turn“ bzw. „one turn“, `_run_job`); die
   Engine meldet jeden Teil beim Start („▶ Part 1/4 starts: Titel (N positions)“), der Scheduler sein Ende („✅ Part 1/4
   '…' done after …“ bzw. „❌ … failed after …: Grund“) und vor dem Abschluss „⏰ All N parts ended · closing turn: …“.
   Vorher begann die Konsole mit der ersten Zeile des Sub-Agenten und seinem Systemprompt, ohne Hinweis auf den Job.
7. **Notizen.** Neue Quellen, die die Teile gemeldet haben (`neue_quellen`), trägt der Code als Abschnitt mit Datum in
   die Job-Notizen ein (nur wenn der Job eine Akte führt, `_keeps_notes`: Schalter `keeps_notes` an und Stufe und Werkzeuge vorhanden). `plan_record` nimmt in `neue_quellen` nur
   einzeilige http(s)-Adressen an (alles andere lehnt es ab, `record_error_new_source`). `_append_new_sources` schreibt
   davon nur die, die in den Notizen noch nicht stehen (verglichen in der Form von `normalize_url`), und nur an
   bestehende Notizen; eine Datei, die es noch nicht gibt, legt das Modell am Ende seines Laufs selbst an
   (`scheduler/notes_new`), denn eine Datei nur aus Adressen würde als „Notizen vorhanden“ gelten.
8. **Abschluss.** Der Abschluss ist der gewohnte Lauf über `process_inbound`. Sein Prompt ist der Job-Prompt
   (`build_job_prompt`) plus der Block aus `scheduler/plan_results.txt`: die Ergebnisse aller Teile
   (`render_results`, einschließlich gescheiterter Teile, nicht geprüfter Positionen, Zusatzfunden und Berichten). Das Modell soll gescheiterte Teile und nicht geprüfte Positionen nennen und nichts dazuerfinden.
9. **Zählzeile.** Zugestellt und im Protokoll abgelegt wird die Antwort des Modells, darunter die feste Zeile aus
    `coverage_line` („N von M Positionen geprüft“, bei Lücken mit Liste, bei gescheiterten Teilen mit Grund). Die Zeile
    hängt der Code an, nicht das Modell. Zusatzfunde zählen nicht zur Vollständigkeit. Die Antwort in der Sitzung hat die
    Zeile nicht, deshalb legt der Code sie dort als eigene Bubble nach der Antwort ab (`record_chat_only_bubble`).

**Scheitert der Abschlusszug** nach den Teilen (Ausnahme, keine Antwort), gehen die Ergebnisse nicht verloren:
`_deliver_unclosed_plan` stellt sie zu, als Text aus `scheduler/plan_closing_failed.txt` (Hinweis mit dem Grund, darunter
die Ergebnisse der Teile) plus Zählzeile. Der Text steht im Protokoll `job_runs` (`add_run`), geht den gewohnten
Zustellweg (`_deliver_result`) und steht als Nachricht in der Sitzung, die das Modell in seinem Verlauf sieht
(`record_autonomous_turn`); dort lässt sich weiterarbeiten, etwa den Bericht aus den Ergebnissen nachholen. Die Zählzeile
steht in der Zustellung und im Protokoll, nicht in der Sitzungsnachricht. Der Lauf zählt trotzdem als gescheitert (die
Ausnahme wird weitergereicht, `mark_failed`), denn der Abschluss fehlt. **Wird der Lauf nach den Teilen gestoppt**, steht
nur in der Sitzung eine Nachricht aus `scheduler/plan_closing_cancelled.txt` mit den Ergebnissen; zugestellt wird nichts,
und es gibt keinen Protokolleintrag. Wird er während der Teile gestoppt, bleiben nur die Bubbles der fertigen Teile im
Verlauf, die Ergebnisse gehen verloren.

Ein Teil kann nur weiter delegieren, wo die Rekursionstiefe des Sub-Agent-Plugins es erlaubt (siehe
[Sub-Agenten](subagent-plugin.md)).

### Jeder Lauf steht für sich

Ein Teil sieht nur Rahmen, Aufgabe, Positionen, Spalten und den Notizen-Hinweis, nie die Funde früherer Läufe, und Teile
sehen einander auch innerhalb eines Laufs nicht; das Horarium bewahrt die Funde nicht über Läufe hinweg auf. Wissen, das über Läufe hinweg gebraucht wird (Quellen, die sich bewährt haben), steht in den Job-Notizen;
neue Quellen der Teile trägt das Horarium dort ein (Schritt 7). Wer Werte über Läufe sammeln will (z. B. Preise), sagt
das im Auftrag: Der Abschluss führt die Tabelle dann selbst in einer Datei im Job-Ordner.

### Sperre gegen Selbständerung

Ein laufender Job ändert seinen eigenen Job nicht: Aus einem Lauf (`source == "scheduler"`, `job_id` in den Metadaten)
lehnen `horarium_update` und `horarium_delete` den eigenen Job mit der Fehlermeldung `own_job_locked` ab. Die `job_id`
des Werkzeugaufrufs wird dafür an einer Stelle als ganze Zahl gelesen (`checked_job_id`, auch `"41"` zählt), damit der
Vergleich mit der Zahl aus den Metadaten nicht an der Schreibweise scheitert. Änderungsvorschläge
schreibt der Lauf in seinen Bericht, der Benutzer gibt sie im Chat frei. Andere Jobs sind nicht gesperrt.

### Bearbeiten im Chat

`horarium_create` nimmt `frame`, `parts`, `columns`, Felder aus demselben Schema wie das
Chat-Werkzeug (`plan_parameters_schema`). `horarium_update` ersetzt `frame` und `columns` ganz und ändert Teile teilgenau: `part_add` fügt einen Teil an, `part_update` ersetzt den Teil
mit derselben `id` (das Modell schickt ihn mit nur der gewünschten Änderung zurück), `part_remove` entfernt einen Teil
nach `id`. Die Operationen laufen in fester Reihenfolge (Rahmen, Spalten, entfernen, ändern, anfügen); die
fertige Payload wird erst danach als Ganzes geprüft, bei einer ungültigen Payload oder einer unbekannten bzw. doppelten
Teil-ID bleibt der Job unverändert. `horarium_list` zeigt den Plan eines Jobs vollständig (Rahmen, Teile mit Aufgabe und
Positionen, Spalten).

---

## Jetzt ausführen (Sofort-Lauf)

Die Horarium-Seite kann einen Auftrag sofort starten, auch außerhalb seiner Zeit: `POST /api/jobs/{job_id}/run`
(`api/jobs.py`, Knopf „Jetzt ausführen“). Der Lauf nimmt denselben Weg wie die Schleife (`_execute_job`), aber
`run_job_now` ruft `mark_executed`/`mark_failed` NICHT auf: Die Termine sind starr — `next_run`, `last_run` und der
Ein-/Aus-Zustand des Plans bleiben, wie sie sind (der nächste reguläre Lauf kommt zu seinem eingetragenen Termin, ein
einmaliger Auftrag wird vom Probelauf nicht verbraucht). Der Lauf erscheint im Protokoll (`add_run`) und im Log; Erfolg
und Fehler werden nur geloggt. Antwort sofort (202 mit `job_id` und `name`), der Lauf geht als FastAPI-BackgroundTask
im Server-Loop weiter — nicht in den Hub-Loop (dasselbe Muster wie `/api/agent/trigger`, dessen Ausführung auch
dort läuft). Abgelehnt (409), wenn das Horarium pausiert (`horarium_paused`, siehe unten) oder der Auftrag gerade läuft; 404 für
einen unbekannten Auftrag; ausgeschaltete Aufträge laufen, weil der Knopf die explizite Absicht ist.

Die Doppelstart-Sperre über Thread-Grenzen (Hub-Loop und Server-Loop): `_running_job_ids` ist ein dict
(job_id → Marker des Halters). `claim_job` prüft und belegt in EINEM Schritt über `dict.setdefault` (unter dem GIL
atomar: True nur, wenn der eigene Marker zurückkommt), `release_job` gibt frei. Die Schleife belegt BEVOR sie den Task
plant (skip bei Fehlschlag), der Endpunkt belegt im Endpunkt-Turn (kein await dazwischen); `_run_due_job` und
`run_job_now` geben im finally frei.

---

## Horarium pausieren

Der Schalter „Horarium pausiert“ auf der Jobs-Seite hält alle Jobs nach Plan an. Der Zustand liegt in `settings.json`
(Schlüssel `horarium_paused`, Vorgabe `false`, `config.DEFAULT_SETTINGS`); `scheduler.set_horarium_paused` schreibt ihn,
`scheduler.horarium_paused` liest ihn bei jedem Aufruf frisch aus der Datei.

- **Schleife:** `scheduler_loop` fragt vor jedem fälligen Job `horarium_paused()`; pausiert, startet sie keinen mehr. Eine
  Pause während eines Laufs hält den nächsten Job an, der laufende läuft zu Ende. Die Jobs einer Runde laufen
  nacheinander; deshalb liest die Schleife jeden vor dem Start frisch und lässt ihn aus, wenn er inzwischen gelöscht,
  ausgeschaltet oder nicht mehr fällig ist (geändert, oder sein Termin entfiel, weil eine Pause während des vorigen Laufs
  endete). Fällige Jobs bleiben fällig, solange die Pause dauert.
- **Sofort-Lauf:** `POST /api/jobs/{job_id}/run` antwortet 409 (`error_horarium_paused`).
- **Chat-Werkzeuge und Jobs-Seite** bleiben nutzbar: Anlegen, Ändern und Löschen geht weiter.
- **Ende der Pause:** `set_horarium_paused(False)` lässt zuerst die Termine der Pause entfallen
  (`JobStore.lapse_missed_runs`, vor dem Schreiben des Schalters, damit die Schleife nichts davon startet): ein
  wiederkehrender Job rückt auf seinen nächsten regulären Termin (oder endet, wenn der nach seinem Ende liegt), ein
  einmaliger wird ausgeschaltet; `last_run` und Laufprotokoll bleiben, denn es lief nichts. Dasselbe tut
  `JobStore.enable` beim Wiedereinschalten eines einzelnen Jobs (rechnet ab jetzt). „Weitermachen“ ohne vorherige Pause lässt
  nichts entfallen. Ein Neustart des Servers ohne Pause verhält sich wie bisher (Überfälliges läuft nach).
- **Unlesbare `settings.json`:** `horarium_paused()` wirft; die Schleife meldet den Fehler im Log (`loop error`), kein Job startet.

**API** (`lib/api/jobs.py`): `GET /api/jobs` liefert `{paused, jobs}` (die Seite liest beides aus einer Antwort);
`PUT /api/jobs/paused` mit `{"paused": true|false}` antwortet `{paused}`. Die Seite zeigt oben einen sichtbaren Hinweis, die
Knöpfe „Jetzt ausführen“ bleiben sichtbar, ausgegraut; der nächste Termin steht ausgegraut mit „pausiert – entfällt, falls
noch in der Pause“.

---

## Webhook-API (externe Trigger)

Externe Systeme können AIfred-Aktionen auslösen:

```
POST /api/agent/trigger
```

### Auth

Token-basiert via Credential Broker (`WEBHOOK_API_TOKEN` in `.env`).

### Request

```json
{
    "sender": "Home Assistant",
    "message": "Was ist das Wetter heute?",
    "agent": "aifred",
    "token": "dein-geheimer-token",
    "max_tier": 0,
    "delivery": "webhook",
    "webhook_url": "http://homeassistant.local:8123/api/webhook/result"
}
```

### Response

```json
{
    "success": true,
    "session_id": "3f9c0a7e5b1d4c28a6e07b91d5f2c834",
    "message": "Agent triggered, running in background"
}
```

### Security

- Token wird gegen `WEBHOOK_API_TOKEN` geprüft (via Broker, nie im LLM-Kontext)
- `max_tier` ist gekappt auf `DEFAULT_TIER_BY_CORE_SOURCE["webhook"]` (Default: 0 = read-only)
- `sender` ist Pflicht (422 ohne) und reine Anzeige: `🪝 Webhook · <sender>` in der Bubble. Webhook und Scheduler gelten immer als Besitzer-Auslöser, die Rechte begrenzt `max_tier`
- Jeder Trigger bekommt eine isolierte Session
- Rate Limiting greift (aus Security-Layer S6)

---

## Worker Auto-Restart

Alle Worker (Channel-Listener, Scheduler) haben automatischen Restart bei Crashes:

- **Exponentieller Backoff:** 5s → 10s → 20s → 40s → 80s → max 300s
- **Max 5 Versuche**, danach permanenter Stopp
- **UI-Notification** bei permanentem Tod (kein Silent Failure)
- **Health-API:** `message_hub.health()` liefert running-Status + restart_count

---

## Dateien

| Datei | Funktion |
|-------|----------|
| `aifred/lib/scheduler.py` | Job Store, Scheduler Loop, Delivery Modes, Ablauf eines Jobs mit Teilen (`_run_plan_parts`) |
| `aifred/lib/task_plan.py` | Plan-Datenmodell und die eine Prüfung (`plan_problem`) |
| `aifred/lib/plan_engine.py`, `plan_record.py` | Plan-Engine, Eintragswerkzeug: [Aufgabenpläne](task-plan.md) |
| `prompts/<lang>/scheduler/plan_*.txt` | Texte des Plan-Ablaufs: `plan_results` (Ergebnisblock), `plan_notes_hint`, `plan_new_sources_heading`, `plan_started_*` (Start-Bubble), `plan_part_*` (Titelzeile eines Teils), `plan_closing_*` (Abschluss gescheitert oder abgebrochen) |
| `aifred/lib/message_hub.py` | Worker-Management mit Auto-Restart |
| `aifred/lib/api/agents.py` | Webhook-API Endpoint (`/api/agent/trigger`) |
| `aifred/lib/credential_broker.py` | WEBHOOK_API_TOKEN Mapping |
| `aifred/lib/horarium_tools.py` | Die Chat-Werkzeuge `horarium_create`, `horarium_list`, `horarium_update`, `horarium_delete` (Kern) |
| `aifred/lib/core_tool_groups.py` | Die eine Verteilstelle der Werkzeuggruppen des Kerns (Bilder, Dokumente, Horarium) für Editor, Werkzeugkasten, Legende, System-Prompt, Statuszeile |
| `aifred/lib/plugin_background.py` | `_core_parts()`: die Scheduler-Schleife als Hintergrundteil des Kerns |
| `prompts/tools/horarium_*`, `prompts/<lang>/horarium_tools/` | Beschreibungen, Parameter und Anleitungen der Werkzeuge |
| `data/scheduler/jobs.db` | SQLite Job-Datenbank |
