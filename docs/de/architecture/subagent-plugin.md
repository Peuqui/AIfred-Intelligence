# Sub-Agenten als Plugin

> **English version:** [subagent-plugin.md](../../en/architecture/subagent-plugin.md)

Architektur, Stand 20.09.2026, umgesetzt als Plugin `aifred/plugins/tools/subagent/`.
Diese Seite beschreibt, was gebaut wurde und warum; die Nutzeranleitung steht
unter [docs/de/guides/plugins/subagent.md](../guides/plugins/subagent.md). Englische Fassung:
[docs/en/architecture/subagent-plugin.md](../../en/architecture/subagent-plugin.md).

## Ziel

Ein Hauptagent (AIfred, Codine, jeder Agent aus `data/agents.json`) kann
während seiner Tool-Schleife eine abgegrenzte Aufgabe an einen Sub-Agenten
delegieren. Der Sub-Agent ist ein frischer Modellaufruf mit eigenem
Kontextfenster, eigenem Werkzeugkasten und eigener Tool-Schleife. Zurück
kommt nur sein Abschlussbericht, als gewöhnliches Werkzeug-Ergebnis. Der
innere Ablauf bleibt dem Hauptmodell verborgen und wird dem User als
aufklappbarer Block in der Chat-Bubble gezeigt.

Das Ganze ist ein Plugin wie Calculator oder Narrator: ein Verzeichnis
unter `aifred/plugins/tools/`, ein- und ausschaltbar im Plugin-Modal, keine
Sonderarchitektur. Leitbild ist das Manager-Arbeiter-Muster aus dem
GVS5H-Paper: Planung oben, Teilaufgaben mit frischem Kontext unten,
gemeinsames Gedächtnis über Dateien im Dokumentenordner.

## Was AIfred schon hat und was der Entwurf wiederverwendet

| Baustein | Wo | Rolle im Entwurf |
|---|---|---|
| Plugin-Protokoll `ToolPlugin`, `PluginContext` | `aifred/lib/plugin_base.py` | Das Plugin ist ein gewöhnliches Tool-Plugin, Kontext liefert Agent, Sprache, Session, State, `max_tier`, `source` |
| Werkzeugkasten pro Agent `prepare_agent_toolkit` | `aifred/lib/agent_memory.py` | Baut den Werkzeugkasten des Sub-Agenten, inklusive Tier-Filter und Agent-Whitelist |
| Ereignis-Pipeline `run_llm_stream` | `aifred/lib/llm_pipeline.py` | Führt den Sub-Agenten aus, mit eigenem Werkzeugkasten; Modell, Kontext und Temperatur kommen über dieselben Helfer wie im Browser-Turn (`multi_agent`) und im Zug des Servers (`turn_service`, Vue-Chat und Message Hub). `call_llm` kam nicht in Frage, weil es den Persona-Reminder in die Nutzernachricht einbaut |
| Tool-Schleife mit Guards | `aifred/backends/base.py`, `aifred/lib/function_calling.py` | Der Sub-Agent bekommt sie geschenkt: Kettentiefe, Schleifenbrecher, Kontext-Wächter, erzwungene Schlussrunde |
| Async-Generator-Executor mit `progress`-Ereignissen | `function_calling.py`, Präzedenz `research` | Das Delegations-Werkzeug streamt Fortschritt in die Statuszeile, ohne den Bericht zu blockieren |
| Aufklappbare Blöcke | `aifred/lib/formatting.py`, `llm_pipeline.PipelineResult` | Der innere Ablauf wird wie die Recherche-Quellen als HTML neben dem Text in die Bubble gehängt |
| Token-Schätzung ignoriert `<details>` | `aifred/lib/context_manager.py` | Der Ablauf-Block kostet in der History nichts und geht nie ans Modell |
| Prompt-Schichten und Plugin-Anleitungen | `aifred/lib/prompt_loader.py`, `plugin_base.load_plugin_instructions` | Der Sub-Agent bekommt einen schlanken Prompt, gebaut von `agent_system_prompt` (`answers_user=False`) aus Rahmen, Werkzeug-Anleitungen und `disciplines`; der Aufrufer bekommt eine Anleitung, wann Delegieren sinnvoll ist und was in die Übergabe gehört |
| Debug-Bus mit `session_scope` | `aifred/lib/debug_bus.py` | Debug-Zeilen des Sub-Agenten landen in derselben Session, ContextVar-basiert und damit verschachtelungssicher |

Neu gebaut wird nur das Plugin selbst, ein generischer Rahmen-Prompt in
beiden Sprachen und eine kleine, generische Erweiterung der Pipeline, damit
ein Werkzeug einen aufklappbaren Block liefern kann.

## Das Plugin

Verzeichnis `aifred/plugins/tools/subagent/`, Name `subagent`, zwei Werkzeuge:
`delegate_task` (dieser Abschnitt) und `run_task_plan` (siehe unten).

**Parameter des Werkzeugs**

| Parameter | Pflicht | Bedeutung |
|---|---|---|
| `task` | ja | Die vollständige Aufgabe mit allem Kontext, den der Sub-Agent braucht. Er sieht weder die Konversation noch das Gedächtnis. |
| `expected_result` | ja | Was der Bericht enthalten soll, damit der Aufrufer weiterarbeiten kann |
| `agent` | nein | Nur wenn die Plugin-Einstellung „Sub-Agent als anderer Hauptagent“ an ist: Agent-ID, als die der Sub-Agent läuft: Identity und Personality, Modell, Tuning und Werkzeugliste dieses Agenten. Die erlaubten Werte werden bei jedem Turn beim Bau des Werkzeugkastens abgeleitet: alle Hauptagenten außer dem Aufrufer. Jeder bringt seine eigene Identity und Personality mit, deshalb ist auch ein Agent mit dem Modell und der Whitelist des Aufrufers eine sinnvolle Wahl (bis 20.09.2026 wurden solche Agenten ausgefiltert). Systemagenten (`role: system`) sind ausgenommen. Gibt es keinen, fehlt der Parameter im Schema. Die Beschreibung des Parameters enthält eine Legende, ebenfalls pro Turn abgeleitet (`delegation_legend`): je Kandidat die Werkzeug-Gruppen, die sein Sub-Agent hätte (Plugins über `collect_plugin_tools`, dieselbe Auswahlregel wie die Werkzeug-Fabrik, gefiltert nach Whitelist, Tier-Decke und erlaubten Tiers), und je Gruppe Name und Beschreibung aus der `i18n.json` des Plugins in der Sprache des Turns. Neue, geänderte oder abgeschaltete Plugins erscheinen dadurch von selbst. Vorgabe: der Aufrufer selbst |

Ein Sub-Agent „nach Codine“ unterscheidet sich von einem „nach AIfred“ in
vier Dingen: Identity und Personality, Modell, Tuning, Werkzeugliste. Der
Wert eines Hauptagenten liegt oft im Prompt und nicht im Modell: Codines
Personality enthält ihre Fachrolle und den Pflicht-Workflow für Änderungen
an bestehendem Code, HALs die Prüfmethodik (er ist der Prüfer an Bord). Nur den Werkzeugkasten
mitzugeben wäre der halbe Sinn, deshalb lädt ein Sub-Agent mit `agent`
Identity und Personality des gewählten Agenten (geändert am 20.09.2026,
vorher lief er ohne Persona). Der Parameter steht hinter einem Schalter mit
Vorgabe aus: Ist der Schalter aus, steht `agent` nicht im Werkzeug-Schema,
und das Modell kann ihn gar nicht erst benutzen.

Ruft AIfred so Codine, arbeitet der Sub-Agent als Codine, aber ohne
Konversation und Gedächtnis, ohne Reminder und ohne die Situation des
Gesprächs (`shared/conversation_roles`). Im Chat erscheint keine Codine-Bubble und kein Wortwechsel,
AIfred bleibt das Gegenüber des Users, Codines Bericht geht als
Werkzeug-Ergebnis an AIfred und ihr Transkript in den aufklappbaren Block
von AIfreds Antwort. Das ist Arbeitsteilung im Hintergrund und bewusst
nicht das Symposion, in dem Personas als eigene Gesprächsteilnehmer mit
eigenen Bubbles diskutieren.

Tier des Werkzeugs: `TIER_READONLY`. Der Werkzeugkasten des Sub-Agenten
erbt Quelle `source` und Obergrenze `max_tier` des Aufrufers und wird
zusätzlich durch die Plugin-Einstellung „erlaubte Tiers“ gefiltert (siehe
unten). Ein Telegram-Kanal, der heute keine Schreib-Werkzeuge bekommt,
bekommt sie auch über einen Sub-Agenten nicht.

**Ablauf eines Aufrufs**

1. `TaskSession` baut den Werkzeugkasten des Sub-Agenten über
   `build_task_toolkit`, das `prepare_agent_toolkit` mit der Agent-ID des
   Aufrufers aufruft (oder, bei eingeschaltetem Schalter und gesetztem `agent`,
   der des gewählten Agenten), Memory aus, Tiefe um eins erhöht. Aus
   dem Kasten fliegen alle Werkzeuge, deren Tier nicht
   in der Plugin-Einstellung „erlaubte Tiers“ steht. `delegate_task` und `run_task_plan`
   fehlen ab der eingestellten Tiefe, weil `get_tools` des Plugins dann nichts liefert;
   bei Tiefe 1 ist die Rekursionsgrenze damit strukturell, ohne Zähler und ohne Lock. Die
   Einstellung „Rekursionstiefe“ (Vorgabe 1) erlaubt später mehr; die
   aktuelle Tiefe wandert dann als Feld in `PluginContext.metadata`.
2. System-Prompt des Sub-Agenten (`task_run.task_messages`), bewusst
   schlank: derselbe Bauer wie überall, `prompt_loader.agent_system_prompt`,
   mit `answers_user=False` (die Antwort geht an den Aufrufer, nicht an den
   Benutzer: kein User-Präfix, kein Ausgabeformat, keine Formatregeln, keine
   Ankündigung der Werkzeugaufrufe, keine Rückfrage) und `memory=False`. Er
   besteht aus dem Rahmen `prompts/<lang>/shared/task_run_frame.txt` als
   Situation, den Werkzeug-Anleitungen nur für die Werkzeuge, die der
   Sub-Agent tatsächlich hat, und der geteilten Schicht `disciplines`. Die
   Sicherheitsgrenze kommt, wenn die Nachricht des Aufrufers nicht vom
   Eigentümer ist (`not in_owner_context(ctx.source, ctx.trust)`). Kein
   Reminder, kein Memory-Kontext. Ohne `agent` (`agent_id=None`) auch keine
   Identity, kein Reasoning und keine Personality: Ein Sub-Agent des
   Aufrufers selbst ist ein Arbeiter ohne Persona. Mit `agent` kommen
   Identity, Reasoning-Schalter und Personality des gewählten Agenten dazu
   (der Persönlichkeits-Schalter des Agenten gilt also auch hier), in der
   Schichten-Reihenfolge von `_merge_prompt_layers`: Identity, Reasoning,
   Rahmen, Sicherheitsgrenze, Personality, Werkzeug-Anleitungen,
   `disciplines`. Der Rahmen sagt: du bist ein Sub-Agent,
   du hast keinen Zugriff auf Gespräch und Gedächtnis, du stellst keine
   Rückfragen, du lieferst am Ende einen Bericht mit genau dem, was
   `expected_result` verlangt, ohne ganze Dateien, Code oder lange Ausgaben
   hineinzukopieren (Datei oder URL nennen genügt), und du delegierst nur weiter, wenn du das
   Werkzeug `delegate_task` hast (also nur unterhalb der Rekursionstiefe).
3. User-Nachricht des Sub-Agenten: `task` und `expected_result` aus
   `prompts/<lang>/shared/task_run_task.txt`, mit dem Zeitstempel jeder
   Nutzernachricht (`stamp_user_turn`; die Disziplinen versprechen Datum und
   Uhrzeit daraus). History: leer. Das ist der Kern
   der Kontextentlastung, und es zwingt den Aufrufer zu einer vollständigen
   Übergabe. Die Anleitung an den Aufrufer (Plugin-Fragment `delegate_task.txt`) sagt genau das.
4. Ausführung über `run_llm_stream` mit dem eigenen Werkzeugkasten; Modell,
   Sampling, Thinking und Kontextgröße aus dem Tuning des Aufrufers
   beziehungsweise des gewählten Agenten, über dieselben Helfer wie bei jedem
   seiner Turns (`resolve_run_params` in `task_run.py` bündelt Browser- und Hub-Pfad).
5. Während der Ausführung yieldet der Executor `progress`-Ereignisse: welche
   Werkzeuge der Sub-Agent gerade ruft. Die Statuszeile zeigt also
   „Codine (Sub-Agent) ruft read_file auf“, nicht den inneren Text.
6. Ergebnis: der Abschlusstext des Sub-Agenten, durch `cap_tool_output`
   auf das bestehende Werkzeug-Ausgabebudget gekappt. Er geht als
   `role=tool`-Nachricht an das Hauptmodell, das damit weiterdenkt. Keine
   Rekursion, kein Rücksprung: die Tool-Schleife wartet auf das Ergebnis
   wie bei jedem anderen Werkzeug.
7. Das Transkript des Sub-Agenten, also der Auftrag, sein Denken, sein
   Text, jeder Werkzeugaufruf mit Argumenten und Ergebnis und der Bericht,
   wird als aufklappbarer Block geliefert (siehe unten). Er besteht aus
   Abschnitten (`sections`): Text in normaler Schrift, das Denken als eigener
   verschachtelter Block „Denkprozess“ wie beim Hauptagenten. Nur das Ergebnis
   von Werkzeugen mit `Tool.transcript_without_result` fehlt, der Aufruf mit
   seinen Argumenten bleibt: `web_search` und `web_fetch` (Seitentexte bis
   45.000 Zeichen; die gelesenen Seiten stehen im Block „Web-Quellen“) und
   `read_file` (der Dateiinhalt, z. B. die Notizen eines Jobs mit 113 KB; die
   Datei lässt sich selbst öffnen).
   Der Preis ist Größe in der Session-Datei, nicht im Kontext.

**Budget.** Keine neue Budgetierung und kein eigener Schalter für die
Kappung. Der Sub-Agent hat seinen eigenen `ToolKit` und damit automatisch
eigene Kettentiefe und eigenen Schleifenbrecher. Sein Kontextfenster ist die
harte Grenze; seine Tool-Schleife komprimiert mit dem eigenen Modell, wenn sie den Trigger erreicht,
und der Kontext-Wächter des Backends greift wie bei jedem Turn.
Der Bericht läuft beim Aufrufer durch die bestehende Kappung, die nur
greift, wenn er den freien Kontext des Hauptmodells sprengen würde. Beim
Aufrufer zählt die Delegation als ein Werkzeugaufruf.

**Wer delegieren darf.** Wie jedes Werkzeug müssen `delegate_task` und
`run_task_plan` in der Tool-Liste des Agenten in `agents.json` stehen
(`agent_memory.py` filtert den Werkzeugkasten auf diese Liste). Kein Sonderfall im
Code. Stand dieser Datei: AIfred hat beide, Sokrates, Salomo, Pater, Codine, Hal
und Rabbi haben `delegate_task`, aber nicht `run_task_plan`. Die Liste ist Pflicht und
immer ausdrücklich (`tools` fehlt oder `null`: der Agent wird beim Laden abgelehnt); die
Systemagenten Vision und Kalibrierung haben eine leere Liste und werden nie als
Sub-Agent angeboten.

**Plugin-Einstellungen**, gespeichert in der `settings.json` des Plugins und
über das Zahnrad im Plugin-Modal erreichbar:

| Einstellung | Vorgabe | Bedeutung |
|---|---|---|
| Erlaubte Tiers | 0 und 2 | Lesen, Recherche, Dateien schreiben, Sandbox. Nicht 1: kein Senden von E-Mail, Telegram, Discord. Senden bleibt beim Hauptagenten, der es im Gespräch verantwortet. Nicht 3: kein Löschen. |
| Rekursionstiefe | 1 | Ob ein Sub-Agent selbst delegieren darf |
| Sub-Agent als anderer Hauptagent | aus | Schaltet den Parameter `agent` frei. Kein Automatismus: Der Schalter hängt nicht davon ab, ob ein anderer Agent ein anderes Modell fährt. Bewusst zu treffen, weil ein anderes Modell über llama-swap einen Modellwechsel je Delegation bedeutet, Minuten pro Aufruf. Die Anleitung an den Aufrufer nennt diese Kosten. |

Memory ist für Sub-Agenten aus und keine Einstellung: Alles, was der
Sub-Agent wissen muss, kommt in der Übergabe vom Hauptagenten, der das
Gespräch und das Gedächtnis hat. Ein Sub-Agent, der Erinnerungen anlegt,
würde Dinge festschreiben, die niemand im Gespräch gesehen hat.

## Der Lauf in der lib: `TaskSession`

Der eigentliche Lauf liegt nicht im Plugin, sondern in `aifred/lib/task_run.py` (bis Paket 6a, 01.12.2026,
`lib/subagent_run.py` mit `SubagentSession`; der neutrale Name zeigt, dass er Kern ist), weil ihn zwei Aufrufer
brauchen: das Plugin (`delegate_task`, `run_task_plan`) und die Plan-Engine ([Aufgabenpläne](task-plan.md)), die ihn
für jeden Teil eines Plans startet. Die Lib importiert kein Plugin; was dem Plugin gehört (erlaubte Tiers,
Rekursionstiefe), kommt als Parameter herein: `TaskSession(ctx, allowed_tiers=…, depth=…, target_agent=…, task=…,
expected_result=…, with_persona=False, extra_tools=())`.

- `run()` ist die erste Anfrage. Der Generator liefert `progress` (was der Sub-Agent gerade ruft), `work` (die
  Inferenzarbeit für die Metriken des Aufrufers), genau ein `artifacts` mit dem Transkript samt allen Artefakten der
  eigenen Werkzeuge und zuletzt `result`, den Bericht. Den Werkzeugkasten baut `build_task_toolkit`, die
  Nachrichten `task_messages`, Modell und Kontext `resolve_run_params`.
- `follow_up(text)` schickt eine weitere Nutzernachricht in denselben Lauf: dasselbe Toolkit (dieselbe Instanz,
  also bleibt auch das, was es sich gemerkt hat, etwa die gelesenen Adressen), die bisherigen Nachrichten mit dem
  früheren Bericht als Zug des Assistenten. Das Ergebnis ist der neue Bericht. Vor `run()` ist der Aufruf ein Fehler.
  Die Plan-Engine nutzt das für die eine Nachforderung fehlender Positionen.
- `extra_tools` sind Werkzeuge des Aufrufers, die dem Werkzeugkasten unabhängig von den erlaubten Tiers
  hinzugefügt werden (die Plan-Engine gibt so `plan_record` mit).
- `toolkit` ist nach `run()` lesbar. `plan_record` holt sich darüber die Menge der gelesenen Adressen
  (`ToolKit.read_urls`).

Die Beschriftungen des Transkripts (Titel, Aufgabe, Werkzeug, Ergebnis, erwartetes Ergebnis, Bericht, kein Bericht,
Nachforderung) stehen als `task_run_transcript_*` in `aifred/lib/i18n/de.json` und `en.json`, eine Quelle für beide
Aufrufer (`transcript_labels`).

## Zweites Werkzeug: `run_task_plan`

Das Plugin bietet neben `delegate_task` ein zweites Werkzeug, `run_task_plan` (Tier `TIER_READONLY`). Es ist für große
Aufträge, die in mehrere unabhängige Gruppen zerfallen (etwa Preise vieler Produkte in mehreren Shops); für kleine
Aufgaben bleibt `delegate_task` oder die Antwort aus eigener Kraft. Die Felder `frame`, `parts`, und `columns`
haben ein einziges Schema, `plan_parameters_schema()` in `aifred/lib/task_plan.py` (Quelle
`prompts/tools/task_plan.params.json`); im Werkzeug sind `frame` und `parts` Pflicht. Der Executor `run_task_plan`
prüft den Plan mit `plan_problem` (und dass es mindestens einen Teil gibt) und gibt sonst einen Fehler als Ergebnis
zurück. Dann ruft er `run_plan` der Plan-Engine mit den erlaubten Tiers und der Tiefe des Plugins. Das Ergebnis des
Werkzeugs ist die feste Zeile, wie viele Positionen geprüft wurden (`coverage_line`), und darunter der Text aller
Einträge (`render_results`). Die Zeile steht vorn, weil die Kappung eines langen Ergebnisses den Schwanz abschneidet und
der Hinweis auf nicht Geprüftes erhalten bleiben muss; die Transkripte der Teile kommen wie bei `delegate_task` als aufklappbare Blöcke in die
Bubble. Einen Plan aus dem Chat kann das Modell unverändert mit `horarium_create` als Job speichern. Ablauf und
Grenzen: [Aufgabenpläne](task-plan.md).

Die Rekursionsgrenze gilt für beide Werkzeuge gemeinsam: `get_tools` liefert ab der eingestellten Tiefe weder
`delegate_task` noch `run_task_plan`. Die Sub-Agenten eines Plans können also nur weiter delegieren oder planen, wo die
Tiefe es erlaubt.

Jeder Teil läuft mit eigenem Zeitlimit (`PLAN_PART_TIMEOUT_SECONDS`, Standard 30:00 min; ein Teil, der es überschreitet,
scheitert mit Grund, die anderen laufen weiter) und eigenem Werkzeugkasten, also eigenem Kettenzähler
(`SECURITY_MAX_TOOL_CHAIN_DEPTH`, geteilt von Lauf und Nachforderung des Teils). Beides gilt für den Chat-Aufruf
ebenso wie für einen Horarium-Lauf.

## Der aufklappbare Block

Alles, was die Werkzeuge eines Turns für die Bubble liefern, ist ein
Bubble-Artefakt (`aifred/lib/bubble.py`): Sub-Agenten-Transkripte, Quellen,
Sandbox-Seiten und -Bilder, Kamerabilder (auch ganze Serien) und die
VLM-Beschreibung. Was ein Plugin aus dem Ergebnis seiner eigenen Werkzeuge liest (Bilder, Filme, VLM-Beschreibung),
meldet es über `tool_bubble` (`ToolBubble`); aus einem Ergebnis liest der Kern nur sein eigenes Protokoll (`function_calling.SILENT_REPLY`, die Fehlerform `{"error": …}`).
`llm_pipeline` sammelt sie in `PipelineResult.artifacts`,
jedes mit einem Anker an der Stelle des Turns, an der sein Werkzeug lief.
`render_bubble` ist die eine Stelle, die Text und Artefakte in Turn-Reihenfolge
zur Bubble macht; Browser-Pfad (`multi_agent`), `call_llm` und der Zug des Servers
(`turn_service`, auch für den Message Hub) nutzen sie. Der Hub zeigt keine Tag-Blöcke wie Denkprozess oder
VLM-Beschreibung, die übrigen Artefakte schon.

Ein Werkzeug liefert Artefakte als Ereignis `artifacts`; die Tool-Schleife
reicht es als `tool_artifacts` weiter. Der Sub-Agent nutzt genau diesen Weg:
sein Transkript und alle Artefakte seines eigenen Turns gehen als eine Liste
an den Aufrufer und erscheinen dort, wo delegiert wurde, wie eigene. Jedes
Kamerabild und jede Sandbox-Seite erscheint je Turn einmal.

Kamerabilder bleiben zusätzlich als Markdown-Referenz am Anfang des Texts:
Tool-Ergebnisse werden nicht gespeichert, nur über diese Referenz im Verlauf
kann ein späterer Turn ein Bild erneut analysieren. `render_bubble` blendet
die Referenzen aus, das Bild zeigt sein Artefakt.

## Was Codine daraus macht

Codine ist heute ein normaler Agent mit 32 Werkzeugen (Whitelist in `data/agents.json`). Sie wird nicht
umgebaut. Bekommt sie `delegate_task` in ihre Whitelist, kann sie eine
Aufgabe zerlegen, Teilaufgaben an Arbeiter mit frischem Kontext und ihrer
eigenen Werkzeugliste geben, das Ergebnis in Dateien des Dokumentenordners halten und
mit der Sandbox prüfen. Das ist das Manager-Arbeiter-Muster aus dem Paper,
ohne dass Codine ein neuer Agententyp wird.

## Dateien

| Datei | Neu oder Änderung |
|---|---|
| `aifred/plugins/tools/subagent/__init__.py` | neu, Plugin (Einstellungen, Werkzeug, Delegationsregeln); der Lauf selbst ist `TaskSession` in der lib |
| `aifred/lib/task_run.py` | der Kern: Toolkit bauen, Nachrichten, Modelllauf, Transkript, Bericht. `TaskSession.run()` für die erste Anfrage, `follow_up(text)` für eine weitere Nutzernachricht im selben Lauf (gleiches Toolkit, Bericht als Assistenten-Zug), `extra_tools` für Werkzeuge des Aufrufers, `toolkit` für den Zugriff danach. Die Beschriftungen des Transkripts stehen in `lib/i18n` (`task_run_transcript_*`). Aufrufer: das Plugin und die Plan-Engine |
| `aifred/plugins/tools/subagent/prompts/tools/delegate_task.txt` | neu, Werkzeugbeschreibung für das Modell |
| `aifred/plugins/tools/subagent/prompts/de/delegate_task.txt`, `en/delegate_task.txt` | neu, Anleitung an den Aufrufer: wann delegieren, was in `task` gehört (Fragment, nur wenn `delegate_task` freigeschaltet) |
| `aifred/plugins/tools/subagent/prompts/tools/run_task_plan.*`, `prompts/de/run_task_plan.txt`, `en/run_task_plan.txt` | zweites Werkzeug `run_task_plan`: führt einen Aufgabenplan (frame, parts, columns) über `lib/plan_engine.run_plan` aus; Schema der Felder aus `lib/task_plan.plan_parameters_schema()` (`prompts/tools/task_plan.params.json`), gleiche Rekursionsgrenze wie `delegate_task` |
| `prompts/de/shared/task_run_frame.txt`, `prompts/en/shared/task_run_frame.txt` | neu, Rahmen für den Sub-Agenten |
| `aifred/plugins/tools/subagent/settings.json` | entsteht beim ersten Speichern über das Zahnrad: erlaubte Tiers, Rekursionstiefe, Sub-Agent als anderer Hauptagent (`credential_fields`, nicht geheim) |
| `aifred/lib/bubble.py` | Bubble-Artefakte und `render_bubble`, die eine Stelle für den Aufbau der Bubble |
| `aifred/lib/function_calling.py`, `aifred/backends/base.py`, `aifred/lib/llm_pipeline.py` | Executor-Ereignis `artifacts` → `tool_artifacts` durch die Tool-Schleife, gesammelt mit Anker in `PipelineResult.artifacts` |
| `aifred/lib/multi_agent.py`, `aifred/lib/llm_engine.py`, `aifred/lib/message_processor.py` | Bubble über `render_bubble` |
| `data/agents.json` | `delegate_task` und `run_task_plan` in die Whitelist der gewünschten Agenten |
| `tests/test_subagent_plugin.py` | neu: Name gleich Ordnername, Werkzeug und Tier, Rekursionsfilter, Tier-Filter aus der Einstellung, Vererbung von `max_tier` und `source`, Memory aus, Ergebnis als Bericht, Block-Ereignis; `call_llm` gemockt |
| `docs/de/guides/plugins/subagent.md`, `docs/en/guides/plugins/subagent.md` | neu, Nutzerdoku in beiden Sprachen |
| `README.md`, `README.de.md`, `docs/<lang>/guides/plugins-overview.md` | Eintrag im Abschnitt Multi-Agent System und in der Plugin-Übersicht, im selben Commit wie der Code |

## Bewusst nicht im Entwurf

- Keine parallelen Sub-Agenten. Auf Single-User-Hardware, mit einer
  llama.cpp-Instanz oder knappem KV-Speicher unter vLLM, bringt Parallelität
  nichts; die Tool-Schleife arbeitet ohnehin nacheinander.
- Keine Zeitgrenze nach der Wanduhr für `delegate_task`. Kettentiefe und Kontextfenster
  begrenzen den Sub-Agenten (die Teile eines Plans haben dagegen ein Zeitlimit, siehe oben). Das vorhandene Lebenszeichen der Tool-Schleife,
  alle zwanzig Sekunden während eines stillen Werkzeugaufrufs, deckt auch
  lange Delegationen ab; nichts Neues nötig.
- Keine Weitergabe von Konversation oder Gedächtnis. Der Aufrufer packt,
  was nötig ist, in `task`.
- Kein Weg, den inneren Ablauf ans Hauptmodell zu geben. Es sieht den
  Bericht, der User sieht alles.
- Kein Schalter für die Kappung, keine Memory-Einstellung (Begründungen
  oben).

## Entschieden (13.09.)

- Jeder Agent, dem `delegate_task` eingetragen wird, darf delegieren; kein
  Sonderfall im Code.
- Sub-Agent ohne Gedächtnis; Modell und Werkzeuge des Aufrufers und dann
  ohne Persona, oder per Schalter als anderer Agent (`agent`). Seit
  20.09.2026 bringt `agent` auch Identity und Personality des gewählten
  Agenten mit, vorher nur Modell, Tuning und Werkzeugliste.
- Rekursionstiefe konfigurierbar, Vorgabe 1.
- Aufklappbarer Block mit dem vollständigen Transkript.
- Keine parallele Delegation, kein Kappungs-Schalter.
- Erlaubte Tiers als Vorgabe 0 und 2, konfigurierbar in der
  Plugin-Einstellung.
- Doku: Architekturseite jetzt in beiden Sprachen; Nutzeranleitung,
  Plugin-Übersicht und README-Eintrag zusammen mit dem Code.
