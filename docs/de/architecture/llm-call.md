# LLM-Call-Architektur

> **English version:** [llm-call.md](../../en/architecture/llm-call.md)

**Alle LLM-Inferenzpfade in AIfred Intelligence und wie sie zusammenhängen.**

---

## Überblick

Jeder Antwort-Call in AIfred läuft durch eine einheitliche Chunk-Processing-Pipeline (`run_llm_stream()` in `llm_pipeline.py`). Diese Pipeline übernimmt TTFT-Messung, Tool-Call-Tracking, URL-Sammlung, Extraktion der Chat-Ausgabe (Seiten und Plots der Werkzeuge), Verarbeitung der Thinking-Blöcke und Inferenz-Metadaten, egal ob der Zug aus dem Chat der Vue-Oberfläche oder aus einem Kanal (E-Mail, Scheduler, Alarm) kommt und ob ein Agent allein antwortet oder mehrere diskutieren. Der Zug selbst ist `run_turn()` in `turn_service.py`; die Diskussionsmodi liegen in `turn_debate.py`.

```
                +----------------------------+
                |   Chat (Vue)   |  Kanal    |
                | submit_turn()  | process_  |
                |                | inbound() |
                +-------+--------+-----+-----+
                        |              |
                        +------+-------+
                               |
                      +--------v---------+
                      |   run_turn()     |   ein Zug: Nachricht bis zur
                      | turn_service.py  |   fertigen Antwort
                      +--------+---------+
                               |
        Absicht (Automatik-Modell), Moduswechsel, Routing,
        Bilder (_look_at_images), Kompression (_compress)
                               |
              +----------------+-----------------+
              |                                  |
     +--------v---------+              +---------v----------+
     |   _respond()     |              |  run_symposion()   |
     | direkte Antwort  |              |  turn_debate.py    |
     +--------+---------+              +---------+----------+
              |                                  |
     +--------v---------+                        |
     |   run_debate()   |  (nur in den           |
     |  turn_debate.py  |   Debattenmodi)        |
     +--------+---------+                        |
              |                                  |
              +----------------+-----------------+
                               |
                      +--------v---------+
                      |  stream_call()   |   jeder Modell-Call eines Zuges
                      | turn_service.py  |
                      +--------+---------+
                               |
                      +--------v---------+
                      | run_llm_stream() |   <-- EINHEITLICHE PIPELINE
                      | llm_pipeline.py  |
                      +--------+---------+
                               |
                      +--------v---------+
                      |  chat_stream()   |
                      |  llm_client.py   |
                      +--------+---------+
                               |
                      +--------v---------+
                      |  Backend (LLM)   |
                      | Ollama / llama.cpp|
                      | vLLM / Cloud-API |
                      +------------------+
```

**Eine Werkzeugschleife für alle Backends.** `LLMBackend.chat_stream()` ruft `backends/tool_loop.py` (`run_tool_loop`): die Runden, die Werkzeugaufrufe und ihre Ergebnisse, Kontextschutz mit Kompression, Zwischennachrichten des Nutzers, die erzwungene Schlussrunde, die `<think>`-Umhüllung des Denkens, Abschneide-Erkennung, die Metriken des Zuges und das Wiederholungsfenster (`worth_retrying`). Ein Backend liefert nur `stream_round()`: eine Anfrage senden und die Antwort als Stücke (`backends/round_pieces.py`: Text, Denken, Beginn eines Werkzeugaufrufs, am Ende `RoundEnd` mit Aufrufen, Abschlussgrund, Zählern und `InferenceWork`) zurückgeben. Die Nachrichten der Schleife sind OpenAI-förmig; ein Backend mit anderem Format übersetzt beim Senden: Ollama spricht seine native `/api/chat` (kein `/v1`: dort ließe sich `num_ctx` nicht je Anfrage setzen), baut Werkzeugaufrufe mit Objekt-Argumenten und `tool_name` im Ergebnis und erzeugt die Aufruf-Ids selbst, die Ollama nicht liefert.

Jeder Modell-Call eines Zuges läuft durch dieselben drei Schritte: bauen (`AgentCall`), streamen (`stream_call`), abschließen (`finish_call`: Blase und `llm_history` speichern, Clients benachrichtigen). Das gilt für die direkte Antwort (`_respond`) wie für jeden Sprecher einer Diskussion.

---

## Pipeline-Events

`run_llm_stream()` liefert diese Event-Typen:

| Event-Typ | Payload | Beschreibung |
|---|---|---|
| `content` | `text: str` | Token aus der LLM-Antwort |
| `ttft` | `value: float` | Time-to-first-token (Sekunden) |
| `tool_call_start` | `name: str` | Tool-Name bekannt, Argumente werden noch gestreamt |
| `tool_call` | `name: str, arguments: str` | Vollständiger Tool-Call mit Argumenten |
| `tool_progress` | `message: str` | Fortschrittszeile eines streamenden Tools (web_search, search_documents, ...) |
| `tool_artifacts` | `artifacts: list` | Bubble-Artefakte, die ein Tool liefert (an der Stelle platziert, an der das Tool lief) |
| `tool_result` | `name: str, result: str` | Ergebnis der Tool-Ausführung |
| `thinking` | `text: str` | Chain-of-Thought-Block |
| `debug` | `message: str` | Debug-Meldung des Backends (Trunkierungswarnung, Context-Guard, ...) |
| `progress` | `phase: str` | Arbeit des Backends zwischen den Runden: `compress`, solange die Werkzeugschleife komprimiert, `""` beendet sie |
| `tool_round` | `text: str, calls: list` | Eine Werkzeugrunde, deren Aufrufe gelaufen sind: ihr sichtbarer Text und je Aufruf Name, Argumente und der Ergebnistext, den spätere Züge sehen |
| `pipeline_result` | `result: PipelineResult` | Endgültiges, aggregiertes Ergebnis |

`PipelineResult` enthält: vollständigen Antworttext (`text`, inkl. `<think>`-Blöcken), bereinigten Text (`text_clean`), Inferenz-Metadaten (`metadata_dict`, `metadata_display`, `debug_msg`, `metrics`), `ttft`, `inference_time`, die gemessene Arbeit (`work`), Bubble-Artefakte (`artifacts` — Quellen aus `web_fetch`, Chat-Ausgabe, und was ein Plugin per `tool_bubble` aus den Ergebnissen seiner Werkzeuge meldet: Bilder, Filme, VLM-Ausgabe), `answer_text` (Antwort nach dem letzten Tool-Call), `load_time` (Laden des Modells vor der Antwort, 0 = warm) sowie die Flags `silent_reply` und `truncated`. Das `done` des Backends gibt die Pipeline nicht weiter; seine Metriken landen in `PipelineResult.metrics`.

**Werkzeugaufrufe im Verlauf (seit 22.11.2026):** Jede Werkzeugrunde steht nativ in der `llm_history`, so wie das Modell Aufrufe selbst macht. Sobald die Aufrufe einer Runde gelaufen sind, liefert die Werkzeugschleife `tool_round`, und `turn_service.stream_call` schreibt sofort einen Runden-Eintrag (assistant mit Label, sichtbarem Text der Runde und `tool_calls`, Argumente vollständig; kein Werkzeug bekommt Zugangsdaten als Argument, Plugins lesen sie selbst) und je Aufruf einen Ergebnis-Eintrag (`role: tool`). Das geschieht vor einem Einwurf des Nutzers, die Reihenfolge im Verlauf ist also die wirkliche, und ein abgebrochener Zug behält, was gelaufen ist. Das Format hat EINE Stelle: `lib/history_entries.py`. Ein Ergebnis-Eintrag enthält nicht das volle Ergebnis, sondern `function_calling.history_result_text`: die Notiz des Werkzeugs (`{"note": …}`, z. B. `notes/research_result` des Plugins research), sonst bei Fehlschlag `shared/tool_result_failed`, sonst `shared/tool_result_kept`. Eigene Runden gibt der Nachrichtenbau nativ an das Modell, Runden anderer Agenten (und für den Richter alle) als Zeile im Beitrag des anderen (`shared/others_tool_calls`). Die Kompression nimmt Runden nur mit ihren Ergebnissen heraus. Vorher standen Klammerzeilen hinter der Antwort (`[Recherche: …]`, `[Vom System notiert …]`); DeepSeek V4 Flash ahmte sie nach und erfand Recherche, ohne ein Werkzeug aufzurufen (21.11.2026).

---

## Call-Pfade im Detail

### 1. Ein Zug (Chat und Kanäle)

Ein Zug ist eine Nachricht der Sitzung bis zur fertigen Antwort. Er läuft als Task des Servers, unabhängig von einem offenen Tab; die Tabs lesen den Ereignisstrom der Sitzung (`session_events`). Eine Nachricht im Chat (`submit_turn`) und die eines Kanals (`process_inbound`, siehe Abschnitt 5) laufen denselben Weg. Läuft in der Sitzung schon ein Zug, wartet eine Chat-Nachricht in der Warteschlange (`pending_messages`) und startet, wenn er endet. Arbeitet der Agent gerade mit Werkzeugen, nimmt er sie schon zwischen zwei Werkzeugrunden auf (`turn_service.interjection_source`, Abholpunkt in der Werkzeugschleife von `backends/tool_loop.py` nach dem Kontextschutz), wenn der Schalter der Sitzung an ist (`interjections`, Standard an): jede wartende Nachricht, der Reihe nach, in jedem Modus und egal, wen sie nennt (Peuqui 19.11.2026); die anderen Agenten lesen sie danach im Verlauf. Ihre Bilder sieht das Modell des arbeitenden Agenten selbst, wenn es sehen kann, sonst kommt eine Beschreibung des Beschreibers dazu (`_with_description`, derselbe Weg wie bei Bildern zu Beginn eines Zuges). Ein Moduswechsel per Text wird dabei nicht ausgeführt. Nicht in Zügen eines Kanals oder Auftrags: deren Antwort geht an jemand anderen, mit dessen Rechten. Eine aufgenommene Nachricht steht sofort im Verlauf (Ereignis `message_interjected`). Was der Agent bis dahin geschrieben hat, steht als eigene Blase darüber, die Antwort geht in einer neuen darunter weiter (Peuqui 04.12.2026: vorher stand der Einwurf über der ganzen laufenden Blase): Die Schleife meldet vor dem Abholen `interjection_split`, `run_llm_stream` schließt den bisherigen Text samt Artefakten als `bubble_part` ab, `stream_call` speichert ihn nur im Chat (seine Runden stehen schon im Verlauf); die Nachricht eines Kanals löst den laufenden Zug ab (`pipeline_registry.register_pipeline`, der neueste gewinnt).

```
turn_service.py: run_turn() -> _run()
  |-- Bilder der Nachricht (session_images), Prüfung: leer, Kalibrierung, Modell gesetzt
  |-- Nutzer-Eintrag sofort in die Sitzung (chat_history + llm_history)
  |-- _detect_intent(): Adressat, Sprache, Moduswechsel (ein Automatik-Aufruf, Abschnitt 7)
  |     Task eines Systems (Job, Alarm): keine Absicht; nur URL oder nur Bild: übersprungen
  |-- Moduswechsel anwenden; reiner Befehl -> Bestätigung statt Antwort, Zug zu Ende
  |-- _route(): fester Agent (Weckwort, Job) > Adressat > aktiver Agent der Sitzung
  |     (eine ausdrückliche Anrede bleibt als aktiver Agent hängen)
  |-- turn_debate.plan_turn(): wer spricht (TurnPlan)
  |-- _look_at_images(): wer die Bilder ansieht (Abschnitt 2)
  |-- _compress(): History-Kompression vor dem Zug (Abschnitt 3)
  |-- keine Antwort-Rolle (Symposion)   -> turn_debate.run_symposion()
  |   sonst _respond(Antwortender)      -> direkte Antwort
  |     danach, in einem Debattenmodus  -> turn_debate.run_debate()
  |-- _title(): Sitzungstitel, noch im Platz des Zuges an der Modell-Sperre (Abschnitt 6)
```

Die direkte Antwort:

```
turn_service.py: _respond()
  |-- _direct_call(): baut den AgentCall
  |     |-- Modell des Agenten (agent_model: eigenes, sonst das von AIfred)
  |     |-- num_ctx (agent_context)
  |     |-- agent_toolkit() -> prepare_agent_toolkit()
  |     |     -> Memory-Tools + alle Plugin-Tools; abgerufene Erinnerungen kommen
  |     |        als Kontext direkt vor die Frage (inject_before_question)
  |     |-- Denkwahl des Agenten für dieses Modell (thinking_mode, thinking_fields)
  |     |-- System-Prompt: prompt_loader.agent_system_prompt(agent, Situation, lang, ...)
  |     |     Situation aus answer_situation(): die des Kanals (BaseChannel.situation) oder
  |     |     shared/conversation_roles; dazu die Sehanweisung, wenn der Agent Bilder selbst sieht
  |     |-- Messages: build_messages_from_llm_history(..., perspective=agent)
  |     |-- Temperatur des Agenten (resolve_agent_temperature, eigene je Agent)
  |     |-- LLM-Optionen: build_llm_options(view, agent, model, temperature, num_ctx)
  |-- stream_call(): run_llm_stream()  <-- PIPELINE
  |-- finish_call(mode="direct")
```

**Der System-Prompt** entsteht auf jedem Weg im selben Bauer, `prompt_loader.agent_system_prompt(agent_id, situation, lang, *, answer_channel, external, tools, memory, seats, roles, answers_user)`; `_merge_prompt_layers` setzt die Schichten 0–11 zusammen (Reihenfolge im Docstring): Nutzer-Kennung, Identität, Reasoning (Schalter je Agent), Rollen der Plätze (nur mit `seats`), die **Situation** (was der Agent hier tut), Ausgabeformat, Formatregeln, Sicherheitsgrenze, Gedächtnis-Anleitung, Persönlichkeit, Werkzeug-Anleitungen (nur für die Werkzeuge, die der Aufruf wirklich hat), Disziplinen und Rückfrage. Die Dateien eines Agenten sind nur `identity`, `personality`, `reminder` und `memory_context`; was er tun soll, kommt aus der Situation: `shared/conversation_roles` (Direktweg und Kanal), die Aufgabe des Platzes (`debate/*`), `shared/symposion`, `shared/task_run_frame`, oder die eigene Situation eines Kanals (`BaseChannel.situation(lang)`, Standard `None`; AI-Connect antwortet damit einem anderen Assistenten und nicht dem Benutzer: `answers_user=False`, ohne Nutzer-Kennung, Ausgabeformat, Formatregeln, Ankündigung und Rückfrage). Die **Sicherheitsgrenze** (Schicht 7) bekommt nur eine Nachricht, die nicht vom Eigentümer ist (`turn_service.external_sender` = `not security.in_owner_context(source, trust)`: Fremde, Inhalt eines Webhooks; der als Eigentümer erkannte Absender im Browser, auf Telegram und Discord (erste Nutzer-ID der Allowlist), per E-Mail (verifiziert), an einem per Token angemeldeten Puck und seine Scheduler-Aufträge nicht). **Formatregeln** gelten dort, wo die Antwort als Markdown erscheint: `answer_channel` ist der Zustellkanal eines Auftrags, sonst der Kanal der Nachricht (`turn_service.answer_channel`), und ein Kanal mit `markdown_output = False` (FreeEcho2, Telegram) bekommt sie nicht. Die Sprache gilt für den ganzen Zug (`prompt_loader.turn_language`, gesetzt nach der Absichtserkennung); Prompts ohne `lang` folgen ihr, außerhalb eines Zuges der Sprache der Oberfläche.

Sprechen mehrere Agenten, sorgt die **Perspektiv-Transformation** in `build_messages_from_llm_history()` dafür, dass jeder die Unterhaltung aus seiner Sicht sieht: eigene Antworten sind `role: "assistant"` (ohne Namensmarke), alles andere `role: "user"`, Antworten anderer Agenten unter ihrem Anzeigenamen. Der Richter einer Debatte liest als Beobachter (`observer=True`): jede Antwort ist die eines anderen.

Spricht der Nutzer einen Agenten an ("Sokrates, was meinst du?"), liefert die Absichtserkennung dessen Agenten-ID als Adressaten; `_route()` wählt ihn, und derselbe Zug läuft mit diesem Agenten als Antwortendem.

### 2. Bilder eines Zuges

Wer die Bilder ansieht, entscheidet `turn_service._look_at_images()`; wer sie beschreibt, `vision_routing.image_describer()` (Regel A, siehe [Vision-Routing](vision-routing.md)):

- **VL Direct**: Antwortet ein einzelner Agent ohne Debatte und kann sein Modell sehen, bekommt er die Bilder in seiner Anfrage. `_direct_call()` baut dazu die Frage (`turn_images.seeing_question`), den Inhalt (`seeing_content`, Bilder zuerst, dann ein Text) und die Aufgabe im System-Prompt (`seeing_task`). Die Bilder selbst kommen nie in die History; dort steht nur die URL (`image_marker`), damit ein späterer Zug mit `describe_image` noch einmal hinsehen kann.
- **Beschreibung**: In jedem anderen Fall (Debatte, Symposion, Modell ohne Sicht) beschreibt `turn_images.describe_images()` die Bilder einmal; die Beschreibung (`description_block`) wird an den Nutzer-Turn gehängt und in der `llm_history` überschrieben (`_rewrite_user_turn`). So arbeiten alle Agenten des Zuges auf derselben Grundlage. Ein Beschreiber eines anderen Rechners lädt dort (`remote_describers`).
- Findet sich kein Beschreiber (`NoVisionModelError`), läuft der Zug ohne Beschreibung weiter, mit Hinweis an den Nutzer.

Die Bilder eines Zuges lassen sich vor dem Senden drehen und zuschneiden (`rotate_upload`, `crop_upload`).

### 3. History-Kompression

Zwei Stellen komprimieren, beide ab `HISTORY_COMPRESSION_TRIGGER` (85 % des Kontexts) bis `HISTORY_COMPRESSION_TARGET` (30 %):

- **Vor dem Zug** (`turn_service._compress` → `compress_history` → `context_manager.summarize_history_if_needed`): gemessen am kleinsten Kontext der Agenten des Zuges und dem größten ihrer System-Prompts. Das Modell des ersten Sprechers fasst zusammen, damit kein zweites Modell geladen werden muss. In den Debattenmodi prüft `turn_debate._compress_before` vor jedem Sprecher erneut, weil die Debatte selbst den Kontext des nächsten füllen kann.
- **In der Werkzeugschleife** (`tool_loop._Turn._compress`, `LoopCompression`): `stream_call` gibt `run_llm_stream` ein `LoopCompression` mit (Sprache); erreicht der Kontext der Schleife den Trigger, leert sie zuerst ohne Modell die Ergebnisse alter Werkzeugrunden (`context_manager.clear_old_tool_results`, ersetzt durch `history_result_text`, die Aufrufe bleiben; reicht das bis zum Ziel, ist sie fertig). Sonst schreibt das arbeitende Modell seine Übergabe in derselben Anfrage: die Nachrichten unverändert plus eine Anweisung am Ende (Prompt `utility/handover`), dieselben Werkzeuge (Prefix-Cache), aber `forbid_tool_calls` (`tool_choice="none"`, bei Ollama wird ein Aufruf nicht ausgeführt), Denken aus, ohne Längenvorgabe. Neue Nachrichten: System, Übergabe als Kontext-Nachricht, Frage. Nur vor einer Nachricht läuft die Zusammenfassung als eigene Anfrage (`summarize_messages`, gestreamt, feste Abschnitte, Prompt `utility/history_summarization`, dieselbe Abschnittsliste wie die Übergabe). Die Werkzeugschleife loggt je Runde die Zählung des Servers neben der eigenen Schätzung (`📏 Round …`). Die Histories der Sitzung bleiben dabei unberührt; der Pipeline-Event `progress` meldet die Phase `compress`.

Beides meldet die Phase über `debug_bus.report_phase` als Ereignis `turn_phase` an die Tabs.

### 4. Diskussionsmodi (`turn_debate.py`)

Die Modi arbeiten mit **Plätzen** statt mit Namen (`debate_seats.py`): der Verfasser (`SEAT_MAIN`, der Agent, der zuerst antwortet), der Kritiker (`SEAT_CRITIC`) und der Richter (`SEAT_JUDGE`). Wer auf welchem Platz sitzt, ist die **Besetzung des Modus** (`mode_lineups.py`): jeder Diskussionsmodus merkt sich seinen Verfasser, Kritiker und Richter (das Symposion seine Teilnehmer), in der Sitzung (`config["lineups"]`) und als zuletzt Gewähltes global (`settings.json`, `last_lineups`). Jede Wahl gilt sofort (keine Speichern-Taste); wechselt eine Sitzung in einen Modus, für den sie noch keine eigene Besetzung hat, übernimmt sie die globale. Der Standardmodus bleibt unberührt (`active_agent` der Sitzung); ein Agent, der im Debattenmodus beim Namen gerufen wird, wird dessen Verfasser. Es gibt keine Vorgabe: ein nie gewählter Platz ist leer, ein Zug, dem ein Platz fehlt, wird abgelehnt (`lineup`, Text nennt die Plätze); nur „AIfred, …“ beim Namen antwortet allein. `apply_config_changes` ist die einzige Stelle, die die Config einer Sitzung ändert (API, Moduswechsel der Intent-Erkennung, klebende Anrede), `public_config` die einzige, die sie für den aktuellen Modus liest. Jeder Agent spricht mit seiner eigenen Persona; die Aufgabe des Platzes steht in `prompts/<lang>/debate/<key>.txt` (`seat_prompt`) und nennt die anderen Plätze, nie feste Namen. Die Runden-Regeln wählt der Code, nicht das Modell: `round_rules()` lädt `<key>_first` für Runde 1, `<key>_later` für alle weiteren. Ist ein Agent eines Platzes verschwunden, lehnt `plan_turn` den Zug ab, bevor jemand spricht.

Ablauf: Zuerst die direkte Antwort des Verfassers (`_respond`), dann `run_debate(ctx, plan, answer)`:

```
run_debate()
  |-- mode == "tribunal"  -> _tribunal()
  |-- mode == "recensio"  -> _recensio()
  |-- sonst               -> _critique()   (critical_review und auto_consensus)
```

Jeder Sprecher baut seinen Call mit `_call()` (System-Prompt, History aus seiner Sicht, bei Verfasser-Aufgaben die Frage der Runde) und läuft über `stream_call` → `run_llm_stream()` und `finish_call`. Der System-Prompt kommt aus `agent_system_prompt` (`turn_debate._system`) mit den Plätzen der Sitzung und der Rollenbeschreibung des Modus (`_MODE_ROLES`, `TurnPlan.roles`): `shared/multi_agent_roles` im Tribunal und Auto-Konsens (Verfasser, Kritiker, Richter), `shared/multi_agent_roles_critique` in der kritischen Prüfung (zwei Rollen, kein Richter), `shared/multi_agent_roles_review` in der Recensio. Für Kritiker, Mediator, Ankläger und Richter ist die Aufgabe des Platzes (`_seat_system`) die Situation. Der Verfasser hat keine Situation (`_system(…, "", …)`): seine Aufgaben (Überarbeitung, Verteidigung, Correctura) stehen als Frage hinter dem Verlauf. Die Rollen tragen die Nutzer-Kennung des Verlaufs (`message_builder.history_user_label()`: der Name, sonst USER).

#### Kritische Prüfung (critical_review)

Direkte Antwort, dann genau eine Kritik des Kritikers (`_critique`, eine Runde). Der Nutzer entscheidet danach.

#### Auto-Konsens

```
_critique()   (mode = auto_consensus, höchstens max_debate_rounds Runden)
  |
  Schleife je Runde N:
    |-- KRITIKER: Aufgabe critic + round_rules("critic", N == 1) + critic_voting
    |-- RICHTER (Beobachter): Aufgabe mediator + round_rules("mediator", N == 1)
    |
    |-- ABSTIMMUNG: _agrees() je Platz, _consensus(votes, consensus_type)
    |     [LGTM] = Zustimmung; [WEITER] sticht [LGTM]
    |     Runde 1: nur Kritiker und Richter stimmen (die direkte Antwort des Verfassers
    |     wurde nie um eine Stimme gebeten); ab Runde 2 stimmt auch der Verfasser
    |     "majority": mehr als die Hälfte stimmt zu; "unanimous": alle
    |
    |-- Konsens oder letzte Runde -> Ende
    |
    |-- VERFASSER: Überarbeitung (Aufgabe refinement als Frage der nächsten Runde)
```

Die Abstimmungsregel (`critic_voting`) steht nur im Prompt des Kritikers im Auto-Konsens, nicht in `critical_review`. `consensus_type` und `max_debate_rounds` kommen aus den Einstellungen.

#### Tribunal

```
_tribunal()
  |
  Feste Rundenzahl max_debate_rounds (kein vorzeitiger Ausstieg):
    |-- KRITIKER (Ankläger): Aufgabe tribunal + round_rules("tribunal", N == 1)
    |-- VERFASSER (Verteidigung): Aufgabe defense als Frage (darf bleiben oder ändern),
    |     nicht in der letzten Runde
  |
  Nach allen Runden:
    |-- RICHTER (Beobachter): Aufgabe judge, Urteil
```

#### Recensio (Code-Prüfung)

Der Prüfer (Censor, Platz des Kritikers) liest und testet die Dateien, die der Verfasser (Auctor) in diesem Zug geändert hat (`_author_files`, aus `ToolKit.changed_documents`; Listen neu/geändert/gelöscht über `_file_lists`).

```
_recensio()
  |-- Censor-Toolkit: toolkit.for_checking()  (nur Werkzeuge mit Tool.checks_work: lesen und testen)
  |-- _review(Runde 0): Prüfung der Antwort, gehört zu keiner Runde
  |     System-Prompt: agent_system_prompt(..., Situation = Aufgabe review, roles=REVIEW_ROLES,
  |     tools=die des Censor-Toolkits): die Prüfung ersetzt die Alltags-Aufgabe des Agenten,
  |     Identität und Persönlichkeit bleiben, Anleitungen nur für die Werkzeuge des Censors
  |
  Schleife je Runde N (höchstens max_debate_rounds):
    |-- [LGTM] der Prüfung (und kein [WEITER]) -> bestanden, Ende
    |-- VERFASSER: Korrektur (Aufgabe review_fix), ändert die Dateien selbst
    |-- _review(Runde N): neue Prüfung
```

#### Symposion

```
run_symposion()
  |
  Je Runde bis max_debate_rounds, je Agent der Tischrunde (jede Runde neu aus der Sitzung gelesen):
    |-- System-Prompt: agent_system_prompt mit den Regeln shared/symposion als Situation
    |     (+ shared/symposion_reflection als Frage ab Runde 2)
    |-- Messages: die ganze bisherige Unterhaltung, eigene Beiträge als assistant
    |-- Erinnerungen nur in Runde 1
    |-- stream_call() -> run_llm_stream()
```

Kein Sieger, keine Abstimmung. Ein abgeschalteter Agent verlässt die Runde; bleibt nur einer, antwortet er direkt (`plan_turn`).

### 5. Message Hub (eingehende E-Mail, Scheduler, Alarme)

Vollständig zustandslos. Die Nachricht läuft als Zug des Zug-Dienstes (`lib/turn_service.py`), derselbe, den die Vue-Oberfläche für den Chat nutzt: Absicht, Moduswechsel, Kompression, Diskussionsmodi und dieselbe Blase wie im Browser.

```
email_channel/__init__.py: listener_loop() — E-Mail über IMAP IDLE empfangen
  |
  v
message_processor.py: dispatch_inbound() -> process_inbound(InboundMessage)
  |
  |-- 1. Kalibrier-Sperre (Absage über den Kanal), Stufe des Absenders,
  |       Bereinigung, Nutzer-Zuordnung
  |-- 2. Session finden oder anlegen (routing_table)
  |       hub_notification_scope: Toast "received" im Browser
  |-- 3. _turn_origin(): Blase (build_inbound_chat_entry), was das Modell liest
  |       (Kontext des Plugins, `build_context` aus dessen `prompts/<lang>/context/inbound.txt`, eingepackt mit wrap_external_message — der Zaun
  |       bleibt in der llm_history), Stufe, Vertrauen, Kanal-Metadaten,
  |       metadata["wake_agent"] als fester Agent (nur wenn konfiguriert)
  |-- 4. turn_service.run_turn(TurnRequest(origin=...)) im Task des Kanals
  |       |-- Ablauf wie in Abschnitt 1; je Agent agent_toolkit() ->
  |       |     prepare_agent_toolkit mit Stufe, Vertrauen und Metadaten der Herkunft
  |       |-- run_llm_stream()  <-- PIPELINE (Token-Ereignisse an offene Tabs;
  |       |     vorgelesen wird im Browser nicht, der Kanal spricht selbst)
  |       |-- Antworten als Blasen gespeichert, Titel im Hintergrund
  |       v
  |       TurnOutcome: Status, Agent, Antworten (TurnReply: text_clean, silent)
  |
  |-- 5. outbound_text(): alle Antworten des Zugs, bereinigt; mit Namenszeile,
  |       wenn ein anderer Agent als AIfred oder mehrere sprachen
  |-- 6. Auto-Reply über plugin.send_reply() (wenn der Channel always_reply
  |       hat oder sein Auto-Reply-Schalter an ist — E-Mail: SMTP)
```

### 6. Sitzungstitel

Verwendet **nicht** `run_llm_stream()`: einfaches, nicht streamendes `client.chat()` mit hartem Timeout (`SESSION_TITLE_TIMEOUT_SECONDS`, 300 s). Nach dem ersten Austausch erzeugt `turn_service._title()` den Titel, wenn die Sitzung noch keinen hat, und zwar direkt nach dem letzten Aufruf des Zuges, solange der Zug seinen Platz an der Modell-Sperre hält und dessen Modell das geladene ist (als eigene Aufgabe hinter der Sperre wechselte das Backend die Modelle mit, 16.11.2026); der fertige Titel kommt als Ereignis `session_title`, `turn_finished` folgt um die Titelzeit später.

```
session_title.py: first_exchange() + generate_session_title()
  |-- Eingabe: erste Nutzer-Nachricht + erste Antwort (je max. 500 Zeichen; HTML-Tags des
  |     Nutzertexts und Thinking-Blöcke der Antwort entfernt; die Sprechermarke "[AIFRED]: " fällt weg)
  |-- Prompt: load_prompt("utility/chat_title")
  |-- Modell: das Modell des letzten Calls des Zuges samt dessen num_ctx
  |     (es ist das geladene, nichts wird für den Titel neu geladen);
  |     ohne Überschreibung das Automatik-Modell aus den Einstellungen
  |-- Optionen: temperature=0.3, num_predict=SESSION_TITLE_NUM_PREDICT (2000),
  |     enable_thinking=False, num_ctx
  |-- llm_client.chat() (NICHT streamend, Timeout SESSION_TITLE_TIMEOUT_SECONDS)
  |-- Bereinigung: Thinking-Blöcke, Anführungszeichen, Satzzeichen am Ende, max. 80 Zeichen
  |-- update_session_title(session_id, title)
```

### 7. Intent-Erkennung

Verwendet ebenfalls **nicht** `run_llm_stream()`: nutzt das kleine Automatik-Modell, aufgerufen von `turn_service._detect_intent()`.

```
intent_detector.py: detect_query_intent_and_addressee()
  |-- Modell: Automatik-Modell (effective_automatik_id), Prompt immer englisch
  |-- Context: AUTOMATIK_LLM_NUM_CTX (12288), wenn sich das Automatik-Modell
  |     von AIfreds unterscheidet; beim selben Modell AIfreds max_context (kein Reload)
  |-- Optionen: temperature=0.2, enable_thinking=False
  |-- Liefert: (addressee, detected_language, mode_switch_updates,
  |            is_pure_command, raw_response, load_time)
  |     addressee: eine Agenten-ID oder None
  |     language aus: de, en
  |     mode_switch_updates: gewünschte Konfigurationsänderung ({} wenn keine)
  |     is_pure_command: Nachricht ist NUR ein Modus-Wechsel-Befehl
```

Übersprungen wird der Aufruf bei einer Nachricht, die nur aus einer URL oder nur aus Bildern besteht, und bei Aufgaben des Systems (Job, Alarm): dann gilt die Sprache der Oberfläche.

---

## Thinking-Modi & Reasoning-Effort-Stufen

Jeder Agent hat statt eines einfachen An/Aus-Schalters ein Thinking-Modus-Dropdown (🧠).
Die Optionsliste zeigt nur, was das Chat-Template des Modells kann: `off`, wo
sich das Denken abschalten lässt, `on` (die Standard-Stufe des Templates) und
die Stufen des Templates, wo das Modell denkt, und nur `off` bei einem Modell
ohne Denkphase. Bei einem Modell, das sich nicht abschalten lässt, gibt es kein
`on`: Der Standard steht als Stufe an seinem Platz, mit dem Zusatz „Standard“.
Beispiele: GLM-5.3 denkt immer → `low`, `high`, `max (Standard)`;
DeepSeek-V4 → `off`, `on`, `max`; Qwen3-VL Instruct → `off`. Modelle ohne
llama-swap-Eintrag (Ollama, Cloud) bieten `off`/`on`.

Der Mechanismus ist modellagnostisch, mit einer Ausnahme: Der llama.cpp-Weg schaltet das Denken bei Modellen mit „instruct“ im Namen ab, auch gegen die Wahl des Nutzers (`backends/llamacpp.py`; ein Namens-Sonderfall, zur Entfernung vorgeschlagen). Sonst gilt:

```
GGUF (tokenizer.chat_template)
  |-- gguf_utils.detect_reasoning_levels()
  |     Durchsucht das eingebettete Jinja-Template nach Vergleichen mit der
  |     Variable `reasoning_effort` (== / != / in [...]). Wogegen das
  |     Template vergleicht, IST die Menge der unterstützten Stufen, weil
  |     chat_template_kwargs 1:1 als Jinja-Variablen übergeben werden.
  |
  |-- gguf_utils.detect_reasoning_info() -> ReasoningInfo
  |     Stufen + Standard, dazu `thinks` (das Template hat eine Denkphase:
  |     <think>, Stufen oder ein Schalter) und `switchable` (das Template liest
  |     den Schalter, den AIfred schickt: `enable_thinking`; ein mitgelieferter
  |     Prompt-Encoder verzweigt nach `thinking_mode`, den vLLMs Tokenizer
  |     daraus ableitet).
  |
  |-- model_vram_cache.json: reasoning_levels, reasoning_default, thinks,
  |     thinking_switchable (persistiert; resolve_reasoning_info, Cache zuerst)
  |     Wird beim ersten Gebrauch befüllt (Header lesen, ms) und bei der
  |     Kalibrierung zwangsweise aufgefrischt (ein erneuter Download kann es ändern).
  |
  |-- Einstellung: agent_tuning[agent].thinking_by_model {Modell: Wahl}
  |     Eine Wahl je Zeile UND Modell: "off", "on" (Stufe, die das Template
  |     selbst wählt) oder eine Stufe. Das Modell zählt als Basismodell
  |     (agent_settings.thinking_model_key: ohne llama-swap-Varianten wie
  |     -visiond/-tts-…/-vlm-…/-speed, ohne Rechner-Präfix). Ein Modell ohne
  |     Eintrag denkt, wie toggles.thinking des Agenten in agents.json sagt.
  |     Lesen nur über agent_settings.thinking_mode / persisted_thinking_mode
  |     (mit dem Modell, an das die Anfrage geht), Schreiben nur über
  |     set_thinking_mode (das Dropdown). Ein Modellwechsel kopiert nichts:
  |     das andere Modell hat seinen eigenen Eintrag. effective_thinking_mode
  |     macht aus der gespeicherten Wahl eine, die das Modell ausführen kann
  |     (keine Denkphase → off; off bei einem immer denkenden Modell → dessen
  |     Standard; unbekannte Stufe → Standard), ohne das Gespeicherte umzuschreiben.
  |
  v
build_llm_options(view, agent, model, temperature, num_ctx) -> LLMOptions;
thinking_fields(Wahl) -> enable_thinking, reasoning_effort
  |-- llamacpp/_build_extra_body(): chat_template_kwargs =
  |     {"enable_thinking": ..., "reasoning_effort": "<level>"}
  |-- ollama: ignoriert effort (nur bool `think`)
```

Jedes Modell, dessen Template `reasoning_effort` mit String-Literalen vergleicht
(DeepSeek-V4 `max`, `low/medium/high` im Stil von gpt-oss, künftige
Modelle), bekommt seine Stufen automatisch erkannt. Templates mit einem
anderen Variablennamen bräuchten eine Erweiterung in
`detect_reasoning_levels()` — bewusst konservativ, um Fehlalarme
zu vermeiden.

---

## Zusammenfassung: Was durch die Pipeline läuft

| Pfad | Einstiegspunkt | Pipeline? | Hinweise |
|---|---|---|---|
| Direkte Antwort (Chat, Kanal, Anrede) | `turn_service._respond` | `stream_call` -> `run_llm_stream` | Volles Toolkit, Agent entscheidet |
| Bild, Hauptmodell sieht | `turn_service._look_at_images` + `_direct_call` | `stream_call` -> `run_llm_stream` | Bilder in der Anfrage (VL Direct) |
| Bild, anderer Beschreiber | `turn_images.describe_images` | **Nein** — `llm_client.chat()` | Eine Beschreibung im Nutzer-Turn, danach normaler Zug |
| Kritische Prüfung, Auto-Konsens | `turn_debate._critique` | `stream_call` -> `run_llm_stream` | Kritiker, Richter, Verfasser; Abstimmung nur im Auto-Konsens |
| Tribunal | `turn_debate._tribunal` | `stream_call` -> `run_llm_stream` | Runden Angriff und Verteidigung, Richter zuletzt |
| Recensio | `turn_debate._recensio` | `stream_call` -> `run_llm_stream` | Censor mit eingeschränktem Toolkit, Auctor korrigiert |
| Symposion | `turn_debate.run_symposion` | `stream_call` -> `run_llm_stream` | N Agenten nacheinander |
| Message Hub | `process_inbound` | `turn_service.run_turn` -> `stream_call` -> `run_llm_stream` | Zustandslos, derselbe Zug wie der Vue-Chat, Auto-Reply |
| Kompression | `turn_service.compress_history`, `_Turn._compress` | **Nein** — Zusammenfassung durch das Modell des nächsten Sprechers | Vor dem Zug, zwischen den Sprechern, in der Werkzeugschleife |
| Titel | `session_title.generate_session_title` | **Nein** — `client.chat()` | Nicht streamend, 300 s Timeout |
| Intent | `detect_query_intent_and_addressee` | **Nein** — `client.chat()` | Automatik-Modell |

---

## Wichtige Dateien

| Datei | Rolle |
|---|---|
| `aifred/lib/turn_service.py` | Zug des Servers (Vue-Chat, Kanäle, Scheduler, Alarme): `run_turn`, `TurnOrigin`, `TurnOutcome`, `stream_call`, `finish_call`, `compress_history` |
| `aifred/lib/turn_debate.py` | Diskussionsmodi: `plan_turn`, `run_debate`, `run_symposion` |
| `aifred/lib/debate_seats.py` | Plätze (Verfasser, Kritiker, Richter): `seat_prompt`, `round_rules`, `SPEAKING_SEATS`, `chosen_seats` |
| `aifred/lib/mode_lineups.py` | Besetzung je Modus: `apply_config_changes`, `public_config`, `mode_lineup` |
| `aifred/lib/turn_images.py` | Bilder eines Zuges: Anfrage des sehenden Modells, Beschreibung, Drehen und Zuschneiden |
| `aifred/lib/llm_pipeline.py` | Einheitliche Chunk-Processing-Pipeline (`run_llm_stream`, `PipelineResult`) |
| `aifred/lib/context_manager.py` | History-Kompression (`summarize_history_if_needed`, `clear_old_tool_results`, `handover_request`, `messages_after_handover`, `LoopCompression`) |
| `aifred/lib/session_title.py` | Sitzungstitel (`first_exchange`, `generate_session_title`) |
| `aifred/lib/message_processor.py` | Message-Hub-Pipeline (`process_inbound`, `outbound_text`) |
| `aifred/lib/llm_client.py` | `LLMClient`, `build_llm_options()`, Backend-Abstraktion |
| `aifred/lib/message_builder.py` | `build_messages_from_llm_history()` — Perspektiv-Transformation |
| `aifred/lib/prompt_loader.py` | Prompt-Schichten: `agent_system_prompt` (ein Bauer für alle Wege), `_merge_prompt_layers`, `answer_situation`, `turn_language` |
| `aifred/lib/agent_memory.py` | `prepare_agent_toolkit()` — Memory- + Plugin-Tools |
| `aifred/lib/agent_config.py` | Agenten-Konfiguration (Anzeigenamen, Emojis, Modelle) |
| `aifred/lib/intent_detector.py` | Erkennung von Sprache, Adressat und Moduswechsel |
