# Message Hub — Architektur & Implementierungsplan

> **English version:** [message-hub.md](../../en/architecture/message-hub.md)

**Stand:** 2026-03-28
**Status:** Paket 1-5 implementiert — E-Mail-Kanal bereit zum Testen

---

## Konzept

AIfred wird zum zentralen Dispatcher für alle Kommunikationskanäle.
Jeder Kanal (E-Mail, Discord, Telegram, Signal) ist ein Plugin mit eigener Identität.
AIfred ist ein eigenständiger Teilnehmer — er überwacht NICHT die Kanäle des Users,
sondern hat eigene Adressen (eigene E-Mail, eigener Discord-Bot, etc.).

---

## Architektur-Übersicht

```
                        ┌──────────────────────────┐
                        │      Message Hub          │
                        │   (Background Workers)    │
                        └────────────┬─────────────┘
                                     │
              ┌──────────────────────┼──────────────────────┐
              │                      │                      │
    ┌─────────▼────────┐  ┌─────────▼────────┐  ┌─────────▼────────┐
    │  IMAP Listener   │  │  Discord Bot     │  │  Telegram Bot    │
    │  (IMAP IDLE)     │  │  (WebSocket)     │  │  (Bot API)       │
    └─────────┬────────┘  └─────────┬────────┘  └─────────┬────────┘
              │                      │                      │
              └──────────────────────┼──────────────────────┘
                                     │
                                     ▼
                          ┌─────────────────────┐
                          │  InboundMessage      │
                          │  (Envelope)          │
                          │  - channel           │
                          │  - channel_id        │
                          │  - sender            │
                          │  - text              │
                          │  - target_agent      │
                          │  - metadata          │
                          └──────────┬──────────┘
                                     │
                          ┌──────────▼──────────┐
                          │   Routing Table     │
                          │   (SQLite)          │
                          │   channel+id → session │
                          └──────────┬──────────┘
                                     │
                          ┌──────────▼──────────┐
                          │   AIfred Engine     │
                          │   (oder Sokrates/   │
                          │    Salomo je nach   │
                          │    target_agent)    │
                          └──────────┬──────────┘
                                     │
                          ┌──────────▼──────────┐
                          │   Outbound Reply    │
                          │   (zurück über      │
                          │    selben Kanal)    │
                          └─────────────────────┘
```

---

## Envelope-Normalisierung (InboundMessage)

Jede eingehende Nachricht wird in ein einheitliches Format normalisiert.
Die AIfred Engine sieht nie kanal-spezifische Details — sie bekommt Text rein
und gibt Text raus. Die Kanal-Plugins kümmern sich um den Rest.

```python
@dataclass
class InboundMessage:
    channel: str            # "email", "discord", "telegram", "freeecho2", "scheduler"
    channel_id: str         # Thread-ID, Channel-ID, Conversation-ID
    sender: str             # E-Mail-Adresse, Discord-User, Telegram-User
    text: str               # Der eigentliche Nachrichteninhalt
    timestamp: datetime
    metadata: dict          # Kanal-spezifisch (Subject, Attachments, etc.)
    target_agent: str = "aifred"  # Welcher Agent soll antworten?

@dataclass
class OutboundMessage:
    channel: str            # Zurück über selben Kanal
    channel_id: str         # An selben Thread/Channel
    recipient: str          # An selben Sender
    text: str               # Antworttext
    media: str | None = None  # Optionales Bild (lokaler Pfad oder URL) als Anhang
    metadata: dict          # Kanal-spezifisch (Subject für E-Mail, etc.)
```

---

## Routing Table (SQLite)

Einfaches Mapping: Welche Konversation auf welchem Kanal gehört zu welcher AIfred-Session.

```sql
CREATE TABLE routes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL,           -- "email", "discord", etc.
    channel_id TEXT NOT NULL,        -- Thread-ID, Channel-ID
    session_id TEXT NOT NULL,        -- AIfred Session-ID
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(channel, channel_id)
);
```

- Neue Nachricht → Route nachschlagen → Session gefunden? Weiterleiten.
- Keine Route? → Neue Session erstellen, Route anlegen.
- Session gelöscht (in den Papierkorb gelegt)? → Route löschen. Bei nächster Nachricht: neue Session. Eine Session, die aus dem Papierkorb zurückkommt, hat keine Route mehr.

---

## Agent-Routing

Wenn eine Nachricht an einen bestimmten Agenten gerichtet ist, antwortet dieser.
Es gibt keine Funktion pro Agent: Die Nachricht läuft als Zug des Zug-Dienstes
(`turn_service.run_turn`, seit 07.11.2026 derselbe wie im Vue-Chat); das gilt für
AIfred, Sokrates, Salomo und jeden Custom Agent aus der Agenten-Konfiguration.
Danach setzt `process_inbound()` `message.target_agent`.

Die Erkennung läuft im Zug (`detect_query_intent_and_addressee()`, dieselbe wie
im Browser): Adressat, Sprache, Moduswechsel. Routing-Priorität (höchste gewinnt):

1. `metadata["wake_agent"]` — interne Trigger und Kanäle pinnen den Agenten so
   hart (z.B. der Scheduler, siehe `scheduler.py`, oder das FreeEcho.2-Wake-Word),
   als `TurnOrigin.pinned_agent`. Die Erkennung läuft trotzdem, ihr Adressat
   wird aber überschrieben (nur wenn der Wake-Agent konfiguriert ist).
2. Der vom LLM erkannte Adressat der aktuellen Nachricht
3. `active_agent` der Session (bleibt vom vorigen Turn hängen; jede Ansprache
   und jeder feste Agent wird der neue)

Steht die Session in einem Diskussionsmodus, sprechen mehrere Agenten; an den
Kanal gehen alle Beiträge des Zugs nacheinander, jeder mit „— Name —“
(`outbound_text`; Peuqui 07.11.2026: wer eine Diskussion will, will sie hören).
Ein sprechender Kanal bekommt dazu jeden Beitrag mit Sprecher und Blase
(`OutboundMessage.parts`, `outbound_parts`): FreeEcho.2 liest jeden mit der Stimme
seines Agenten, beim Sprecherwechsel eine Pause (`SPEAKER_CHANGE_PAUSE_MS`), und
jede Blase behält ihr Gesprochenes. Die Bestätigung eines Moduswechsels spricht
der angesprochene Agent, eine Ansage AIfred. Ein abgeschalteter Agent antwortet nicht, auch kein anderer
an seiner Stelle. Einen Text, den AIfred selbst als Aufgabe baut (geplanter
Auftrag, Alarm: `InboundMessage.task`), liest die Erkennung nicht: Er enthält
keine Worte eines Menschen, sein Agent steht fest, er spricht die Sprache der
Oberfläche (07.11.2026: die Vorlage eines Auftrags galt als „Wechsel in den
Standard-Modus“, der Auftrag lieferte nur die Bestätigung).

---

## Auto-Reply Toggle

- Default: **AUS** (`auto_reply` in `settings.json` → `channel_toggles`)
- Schalter pro Kanal im Plugins-Tab der Einstellungsseite (siehe
  [Aktivierung](#aktivierung)). Er erscheint nur bei Kanälen ohne
  `always_reply` — derzeit E-Mail. Discord, Telegram und FreeEcho.2 setzen
  `always_reply = True` und antworten immer (kein Schalter).
- Wenn AN: AIfred antwortet sofort automatisch über den Kanal
  (`plugin.send_reply()`)
- Wenn AUS: Die Antwort wird erzeugt und in der Session gespeichert, aber nicht gesendet

---

## User-Zuordnung

AIfred ist ein **Single-Owner-System** für den Message Hub:
- Alle eingehenden Nachrichten landen in Sessions des **Betreibers** (Owner)
- AIfred überwacht das Postfach des Owners, nicht die Postfächer anderer User
- Wenn jemand dem Owner eine E-Mail schickt, ist das eine Nachricht an den Owner
- Multi-User-Routing (verschiedene User bekommen eigene Sessions) ist Zukunftsmusik

AIfred hat zwar ein User-System (accounts.json, Whitelist, Session-Owner-Binding),
aber für den Message Hub ist erstmal nur der Hauptnutzer relevant.

---

## Allowlist / Security

- Pro Kanal konfigurierbar: Wer darf AIfred anschreiben?
  - E-Mail: `EMAIL_ALLOWED_SENDERS` — Adressen oder `@domain`; leer = niemand,
    `*` = alle
  - Telegram/Discord: numerische User-IDs; leer = niemand, `*` wird blockiert
- Unbekannte Sender werden ignoriert (nur geloggt, keine Antwort)
- Später erweiterbar: Pairing-Mechanismus wie OpenClaw

---

## Implementierungspakete

### Paket 1: Background Worker Infrastruktur + Envelope ✅
- [x] `aifred/lib/message_hub.py` — Worker-Management (register, start, stop)
- [x] `aifred/lib/envelope.py` — InboundMessage / OutboundMessage Dataclasses
- [x] Lifecycle: Start mit App, Stop bei Shutdown (Lifespan des Servers, `message_hub_lifespan` in `lib/server_startup.py`)
- [x] Logging ins bestehende Debug-Log

### Paket 2: Routing Table ✅
- [x] `aifred/lib/routing_table.py` — SQLite-basiert
- [x] CRUD: get_route(), set_route(), delete_route(), delete_routes_for_session()
- [x] Auto-Cleanup wenn Session gelöscht wird (`session_trash.py` ruft
  `delete_routes_for_session()`, wenn es die Session in den Papierkorb legt)

### Paket 3: IMAP IDLE Listener ✅
- [x] `aifred/plugins/channels/email_channel/` — IMAP IDLE für Push-Notifications
- [x] Eingehende Mails erkennen (In-Reply-To Header für Thread-Zuordnung)
- [x] UID-basierte Erkennung neuer Mails
- [x] Auto-Reconnect bei Verbindungsfehlern
- [x] Integration mit Message Hub als Worker registrieren
- [x] Allowlist-Check (wer darf mailen?) — `EMAIL_ALLOWED_SENDERS`

### Paket 4: Processing Pipeline + Auto-Reply ✅
- [x] `aifred/lib/message_processor.py` — Bridge zwischen Hub und Engine
- [x] Eingehende Nachricht → Routing Table → Session erstellen/finden
- [x] AIfred Engine direkt aufrufen (call_llm)
- [x] Antwort per SMTP zurücksenden (bei Auto-Reply AN)
- [x] Session mit Konversation aktualisieren (update_chat_data)
- [x] Agent-Routing (Sokrates/Salomo wenn im Text angesprochen)
- [x] Config: MESSAGE_HUB_OWNER (Auto-Reply später nach `channel_toggles` verlagert)

### Paket 5: Settings & UI ✅
- [x] Schalter persistiert in `settings.json` → `channel_toggles` (`monitor`,
  `listener`, `auto_reply` pro Kanal) statt der ursprünglich geplanten
  Config-Keys MESSAGE_HUB_ENABLED, EMAIL_MONITOR_ENABLED, AUTO_REPLY_*
- [x] Abschnitt "Channels" im Plugins-Tab der Einstellungsseite
  (`aifred/ui/agent_editor/plugins.py`)
- [x] Toggle pro Kanal: Plugin An/Aus, Monitor An/Aus, Auto-Reply An/Aus
- [x] Allowlist-Konfiguration (Zugangsdaten-Seite über das Zahnrad)

### Paket 6: Weitere Kanäle
- [x] Discord Bot Plugin (`plugins/channels/discord_channel/`)
- [x] Telegram Bot Plugin (`plugins/channels/telegram_channel/`)
- [x] FreeEcho.2 Voice-Kanal (`plugins/channels/freeecho2_channel/`)
- [x] Auto-Discovery + Registrierung via `plugin_background.sync_background_parts()` (Start und nach jedem Umschalten)
- [ ] Kanalübergreifendes Routing

---

## Sprach-Weichen (FreeEcho.2)

Ein Wake-Wort kann statt zur LLM-Pipeline zu einem externen Dienst führen (z. B. „Hallo Orc“ →
Agent-Orc). `voice_routes.json` im FreeEcho.2-Plugin (maschinenlokal, Vorlage
`voice_routes.example.json`) ordnet den Agentennamen aus dem Wake-Frame einem Ziel zu
(`label`, der lesbare Name des Dienstes, `url`, `token_file`, `timeout_seconds`); bearbeitet wird sie in den Einstellungen des FreeEcho.2-Plugins als Tabelle (Dienst, Name, Adresse, Token-Datei, Zeitlimit), `voice_routes.save_voice_routes` prüft wie `load_voice_routes` und schreibt die Datei atomar, die Änderung gilt ab der nächsten Äußerung. Der Name `intercom` ist den Durchsagen vorbehalten (siehe unten) und wird als Weiche abgelehnt. Nach der Spracherkennung schickt `_route_voice`
`room`, `text` (der Text NACH dem Wake-Wort), `route` (der Name der Weiche, damit das Ziel ihn bei seinen Ansagen zurückmeldet), `wake` (die Wake-Phrase aus dem Feld `phrase` des Wake-Frames; nur dort ist sie eingestellt, das Ziel nennt sie in seinen Ansagen) und die Aufnahme des Pucks unverändert
(`audio`, WAV, 16 kHz, mono, 16 Bit) als multipart/form-data per `POST` mit Bearer-Token aus der Token-Datei und schließt
die Runde am Puck mit `done` (`reason=routed_to_<name>`). Bei jedem Fehler, auch einem Wake-Frame ohne `phrase`: laut loggen,
`reason=route_failed`, KEIN Rückfall in die LLM-Pipeline.

Der Austausch wird wie bei den anderen Kanälen dokumentiert, aber in einer eigenen Sitzung je Raum und Weiche
(Titel „FreeEcho.2 <Raum> · <Dienst>“ mit dem `label` der Weiche, einmal beim Anlegen geschrieben; Routing-Schlüssel
`voice:<Weiche>:<Raum>`, `routing_table.channel_route_key`),
nicht in der Sitzung des Raums, damit AIfreds eigenes Gespräch den Dialog mit dem Ziel nicht als Kontext liest;
auch die Aufnahme samt Debug-Zeilen der Spracherkennung gehört dorthin
(`message_processor.record_routed_voice_turn`): Chat-History (wer hat was gesagt, wohin ging es,
was kam zurück) UND llm_history (Nutzer-Nachricht im External-Message-Rahmen, Ergebnis als autonomes
Ereignis). Ansagen über `POST /api/audio/announce` mit dem Feld `route` landen über `record_autonomous_turn` in derselben
Weichen-Sitzung, ohne `route` in der Sitzung des Raums.

---

## Durchsagen zwischen den Pucks (FreeEcho.2, `intercom.py`)

Eine Gegensprechanlage ohne Sprachmodell: Der Nutzer spricht in einen Puck, die Aufnahme läuft als Ansage in einem
anderen Raum. Einrichtung am Puck: ein eigenes Wake-Wort („Hallo Durchsage“) mit dem Agentennamen `intercom`
(`INTERCOM_AGENT`); AIfred erkennt die Durchsage allein an diesem Namen im Wake-Frame, vor den Sprach-Weichen.

Nach der Spracherkennung nennen die ersten Wörter das Ziel, ein führendes „an“ wird übergangen („an Küche, das Essen
ist fertig“; die Füllwörter je Sprache stehen in `intercom_filler_words` der i18n):

- ein Raumname eines bekannten Pucks (Räume kommen aus dem Register-Frame; `_known_rooms` hält jeden Raum, der sich seit
  dem Start von AIfred registriert hat, auch wenn sein Puck gerade aus ist), nie der eigene Raum;
- ein Raum eines **anderen Kanals**, der Aufnahmen abspielen kann (etwa die Türen des Kanals Portal): nur mit seinem
  Namen, nie über „alle“ (eine Durchsage „an alle“ soll nicht an der Haustür nach draußen schallen). Die Namen fragt der
  Kern (`message_processor.recording_rooms_of_other_channels`, siehe unten), das Plugin kennt keinen der Kanäle; trägt
  ein Puck-Raum denselben Namen, gewinnt der Puck;
- „alle“: jeder andere bekannte Raum (nur Pucks);
- „Antwort“: der Raum, der diesem Raum zuletzt eine Durchsage geschickt hat, wenn das nicht länger her ist als das
  Antwortfenster (Einstellung „Durchsage: Antwort gilt so lange“, Standard 10 min);
  sonst spricht der Absender-Puck „Es gibt nichts zu beantworten“.

Der Name wird nach Buchstaben und Klang verglichen (`lib/name_matching.py`: Kölner Phonetik, dieselbe Methode wie die
Agentenansprache in Agent-Orc, nicht importiert); die ersten ein bis drei Wörter zählen als Name („Buero Puck 2“),
ab der Einstellung „Mindest-Ähnlichkeit des Raumnamens“ (Standard 0,75) ist es ein Treffer. Ein unbekannter Raum
wird mit dem gehörten Wort gemeldet („Raum Keller nicht gefunden“), gespielt wird dann nichts.

Räume anderer Kanäle (`intercom.other_rooms`: Raum → Kanal) werden nicht geprobt, die Probe gilt Pucks. Im Modus `recording`
spielt `intercom.play_in_other_rooms` die zugeschnittene WAV dort über `message_processor.play_recording_in_room` (die
Aufnahme des Pucks, 16 kHz; der fremde Kanal wandelt sie selbst; `reply_to` nennt Kanal und Raum des Absenders, damit ein
Kanal, der danach zuhört, die Antwort dorthin zurückgeben kann), im Modus `voice` geht der Text über `announce_to_channel`
an den fremden Kanal, und zwar **nur die Nachricht**, ohne „Durchsage aus <Absenderraum>“: wer draußen steht, soll nicht
hören, aus welchem Zimmer gesprochen wird. Scheitert die Zustellung dort (Kamera nicht erreichbar, Raum inzwischen
entfernt, Kanal aus), gilt der Raum als nicht erreicht und steht in der Rückmeldung bei den nicht erreichbaren; für
„Antwort“ gemerkt wird ein Raum eines anderen Kanals erst, wenn sein Kanal die Antwort dorthin zurückspielt (siehe
unten). Die Aufnahme als Eintrag im Chat „Durchsagen“ entsteht im Modus `recording` nur, wenn sie irgendwo lief.

**Hin und her mit einem Kanal, der zuhört** (etwa die Tür des Portals, „Gegensprechen mit dem Puck“ in seiner Doku):
Kann der fremde Kanal Aufnahmen abspielen (`plays_recordings`), spielt FreeEcho.2 auch seine Aufnahme in einem
Puck-Raum ab (`FreeEchoChannel.play_recording`, derselbe Weg wie eine Durchsage im Zielraum: ins Puck-PCM gebracht,
in die Alarm-Queue, mit Beginn- und Ende-Ton laut Plugin-Einstellung). Kam die Aufnahme mit `reply_to`, merkt sich
der Raum den fremden Raum als letzten Rufer (`intercom.remember_callers`, dasselbe Antwortfenster): „Hallo
Durchsage, Antwort, …“ am Puck geht danach an ihn — der Kanal wird dabei nie beim Namen genannt, der Raum kommt als
(Kanal, Raum) mit der Aufnahme. FreeEcho.2 hört nach einer fremden Aufnahme selbst nicht zu; das Zuhören und die
Antwort sind Sache des fremden Kanals.

Erreichbarkeit: Vor dem Senden probt `_shared.probe_room` jeden Zielraum der Pucks parallel (ein WebSocket-PING, das PONG des Pucks
löst die Probe auf, höchstens `FREEECHO2_PROBE_TIMEOUT_S`). Gespielt, gemerkt und im Chat dokumentiert wird nur in den
erreichbaren Räumen; die anderen meldet die Rückmeldung („Küche nicht erreichbar“, bei „alle“: „an alle gesendet, Bad
nicht erreichbar“). Dazu trennt der Server tote Verbindungen selbst: Der Puck pingt alle 10 s; kommt
`FREEECHO2_SILENT_DISCONNECT_S` (30 s) lang kein Frame, räumt `_handle_ws` den Raum ab (`_devices` usw., `_known_rooms`
bleibt) und schließt erst danach den halb offenen Socket. PINGs des Pucks beantwortet der Lese-Loop selbst
(`autoping=False`).

Wie die Durchsage im Zielraum läuft, ist eine Plugin-Einstellung (`FREEECHO2_INTERCOM_PLAYBACK`, gelesen von
`_shared.intercom_playback_mode`, ein unbekannter Wert ist ein lauter Fehler):

- `recording` (Standard): die Aufnahme des Nutzers selbst (seine Stimme, der Raumname am Anfang bleibt drin);
- `voice`: der erkannte Text („Durchsage aus <Absenderraum>: <Text>“, Text `intercom_spoken`), gesprochen mit der Stimme
  der Zeile „Ansagen“ (Seite Audio). `intercom.speak_in_rooms` schickt ihn je Raum über `announce_to_channel` (Absender
  `intercom_sender()`: kein Agent, Name wie der Chat „Durchsagen“), also mit denselben Metadaten wie eine Ansage in Räume
  (Art „notification“, Beginn- und Ende-Ton laut Plugin-Einstellung, Alarm-Queue des Raums). Gesendet gilt nur, wohin
  die Zustellung nicht scheiterte; ein Raum, in dem sie scheiterte, steht in der Rückmeldung bei den nicht erreichbaren.
  Einen Ausfall der Sprachausgabe erfährt die Durchsage dabei nicht (`send_reply` meldet ihn nur im Log).

Der Zuschnitt ist in beiden Arten gleich: `intercom.trim_to_speech` schneidet die Aufnahme in place auf die Sprache zu. Die STT-Suite meldet auf Wunsch (`speech_span`, nur für Durchsagen) Beginn des ersten und
Ende des letzten Wortes (`Transcription.speech`), die Aufnahme behält davon `FREEECHO2_INTERCOM_SPEECH_LEAD_S` davor und
`FREEECHO2_INTERCOM_SPEECH_TRAIL_S` danach (config.py des Plugins); das „Ping“ des Pucks und die Stille an den Rändern fallen weg.
Im Modus `recording` bringt `intercom.play_in_rooms` die 16-kHz-WAV des Pucks mit `speech_synthesis.convert_to_pcm` auf das PCM der Pucks
und legt sie in die Alarm-Queue des Zielraums (`enqueue_alert`, Art „notification“, Beginn- und Ende-Ton laut
Plugin-Einstellung): dieselbe Warteschlange wie jede Ansage, sie wartet auf eine laufende Antwort oder Musik. Der
Absender hört eine kurze Rückmeldung über `announce_to_channel` (gesendet an <Raum> / an alle, Raum nicht gefunden,
nichts zu beantworten; Texte `intercom_*` in der Sprache des Kanals), gesprochen mit der Stimme „Ansagen“ (Absender
ohne Agent: die Stimme gehört dem Absender) und die Runde am Puck schließt mit `done`
(`reason=intercom_sent`, `intercom_unreachable`, `intercom_room_not_found`, `intercom_nothing_to_answer`, `intercom_no_other_room`).

Dokumentiert wird jede gesendete Durchsage in EINEM Chat „Durchsagen“ für alle Räume (Kanal `intercom`, ein Nebenkanal des Plugins:
`FreeEchoChannel.side_channels` mit Emoji 📣 und Namen, Routing-Schlüssel `intercom/rooms`): ein Eintrag „<von> → <nach>“ mit dem erkannten Text
und zum Nachhören dem, was im Zielraum lief. Im Modus `recording` ist das die zugeschnittene Aufnahme, an den Eintrag
gelegt, nachdem sie in die Alarm-Queue ging (`intercom.keep_recording`). Im Modus `voice` die gesprochene Fassung: Der
Eintrag entsteht zuerst (Feld `voice` = die Ansagen-Stimme), und `speak_in_rooms` gibt ihn der ersten Zustellung mit, die
nicht scheitert (`session_id` und `bubble` an `announce_to_channel`); deren Lesung legt das Gesprochene am Ende dort ab
(`speech_synthesis.keep_spoken_audio`). Die übrigen Räume sprechen ohne Eintrag, so trägt er auch bei „alle“ genau eine
Fassung. Erreicht der Text keinen Raum, bleibt der Eintrag ohne Ton (geloggt), wie eine Ansage, die nicht ankam
(`announce_into_rooms`). Nur Chat-Verlauf: weder `llm_history` dieses Chats noch die eines Raums bekommt etwas,
es gibt keinen Zug des Sprachmodells. Die Kanal-Kennung der Sitzung entscheidet nichts über die Zustellung; sie
bestimmt nur Emoji und Namen in der Liste.

Stufe 2 (nicht gebaut): ein Gespräch in beide Richtungen zugleich (Duplex), der Puck sendet Audio laufend, der Server
reicht es live an den Zielraum durch. Dafür fehlt ein Live-Strom von Puck zu Puck (heute nur Aufnahme nach dem
Wake-Wort und Wiedergabe über die Alarm-Queue).

---

## Design-Prinzipien

- Envelope-Normalisierung (InboundMessage/OutboundMessage)
- Eigene Identität pro Kanal (kein Mitlesen von User-Accounts)
- Allowlist/Security als First-Class-Feature
- Mention-Gating in Gruppen (Discord: nur auf @AIfred reagieren)

---

## Setup & Workflow

### Voraussetzungen

1. **E-Mail Credentials** werden aus Umgebungsvariablen gelesen. Normalerweise
   trägst du sie auf der Zugangsdaten-Seite ein (Zahnrad in der E-Mail-Zeile,
   siehe [Aktivierung](#aktivierung)): Speichern schreibt das Passwort und
   `EMAIL_ENABLED=true` in `.env`, die übrigen Felder in
   `aifred/plugins/channels/email_channel/settings.json` (wird beim Start in die
   Umgebung geladen und hat Vorrang vor `.env`). Direkt in `.env` setzen
   funktioniert ebenfalls:
   ```
   EMAIL_ENABLED=true
   EMAIL_IMAP_HOST=imap.example.com
   EMAIL_IMAP_PORT=993
   EMAIL_SMTP_HOST=smtp.example.com
   EMAIL_SMTP_PORT=587
   EMAIL_USER=aifred@example.com
   EMAIL_PASSWORD=geheim
   EMAIL_FROM=aifred@example.com
   EMAIL_ALLOWED_SENDERS=du@example.com, @familie.example
   EMAIL_SENT_FOLDER=Gesendet   # optional, das ist der Default
   ```
   Ohne `EMAIL_ALLOWED_SENDERS` wird jede Mail blockiert (leer = niemand).

2. **Message Hub Owner** (Pflicht, setzt `scripts/install-all.sh` mit dem
   ersten Benutzer):
   ```
   MESSAGE_HUB_OWNER=deinname
   ```
   Das AIfred-Konto, dem die vom Hub erstellten Sessions gehören und das bei
   Scheduler- und Webhook-Läufen als Owner gilt. Ohne den Wert startet AIfred nicht.

### Aktivierung

1. AIfred starten (oder neu starten, wenn du `.env` von Hand geändert hast)
2. In der Web-UI: Menü-Symbol (☰, oben rechts) → **Einstellungen** → Tab
   **Plugins** → Abschnitt **Channels** → Zeile **E-Mail**: Schalter ON (ist das
   Plugin noch nicht konfiguriert, öffnet sich die Zugangsdaten-Seite)
3. Darunter: **Monitor: ON** (startet den IMAP-IDLE-Listener)
4. Optional: **Auto-Reply: ON** (erscheint erst bei Monitor ON; AIfred antwortet automatisch per E-Mail)

### Ablauf: Eingehende E-Mail

```
Neue E-Mail im Postfach
  │
  ▼
IMAP IDLE Listener erkennt neue UID
  │
  ▼
E-Mail wird gefetcht → InboundMessage (Envelope)
  ├── channel: "email"
  ├── channel_id: Message-ID / In-Reply-To (Thread)
  ├── sender: Absender
  ├── text: Body (max 10.000 Zeichen)
  └── metadata: Subject, Message-ID, References
  │
  ▼
Absender-Gate: Allowlist (EMAIL_ALLOWED_SENDERS), SPF/DKIM/DMARC "fail",
maschinell erzeugte Mail (RFC 3834) → verworfen, nur geloggt
  │
  ▼
Routing Table (SQLite): Thread bekannt?
  ├── JA → Bestehende Session laden
  └── NEIN → Neue Session erstellen (owner = MESSAGE_HUB_OWNER)
  │
  ▼
Zug des Servers: turn_service.run_turn() (derselbe wie im Vue-Chat)
  ├── Session sofort: Chat-History "[E-Mail] sender — subject" + Body
  │   (Kanalname in der UI-Sprache, build_user_chat_content()),
  │   LLM-History: der Text eingepackt in <external_message>
  ├── Absicht, Agent-Routing: "Sokrates, ..." → Sokrates antwortet
  ├── Modell, Kontext, Temperatur, Denken je Agent aus settings.json
  └── Antwort(en) als Blase, Diskussionsmodus der Session gilt
  │
  ▼
Auto-Reply aktiv?
  ├── JA → SMTP senden (Re: Subject, In-Reply-To Header)
  └── NEIN → Nur in Session sichtbar
```

### Ablauf: Monitor ein-/ausschalten zur Laufzeit

Der E-Mail Monitor kann über die UI **ohne Neustart** ein-/ausgeschaltet werden:

- **Einschalten:** Worker wird registriert + asyncio Task gestartet
- **Ausschalten:** Worker wird abgemeldet + Task gecancelt
- **Persistenz:** Einstellung wird in `settings.json` gespeichert,
  beim nächsten App-Start automatisch wieder aktiv

### Datenbank

Die Routing Table liegt in `data/message_hub/routing.db` (SQLite).
Wird automatisch erstellt beim ersten Zugriff.

---

## Modul-Übersicht

| Modul | Datei | Funktion |
|-------|-------|----------|
| Envelope | `aifred/lib/envelope.py` | InboundMessage / OutboundMessage Dataclasses |
| Message Hub | `aifred/lib/message_hub.py` | Worker-Lifecycle (register, start, stop) |
| Routing Table | `aifred/lib/routing_table.py` | SQLite: (channel, channel_id) → session_id |
| IMAP Listener | `aifred/plugins/channels/email_channel/__init__.py` | IMAP IDLE, erkennt neue Mails (IMAP-/SMTP-Helfer in `client.py`) |
| Processor | `aifred/lib/message_processor.py` | Session-Management, Engine-Aufruf, Auto-Reply |
| Lifespan | `aifred/aifred.py` | Startup/Shutdown Hook + Worker-Registrierung |
| Settings | `aifred/state/_settings_mixin.py` | UI-Toggles + Persistenz |
| UI | `aifred/ui/agent_editor/plugins.py` | Kanal-Toggles (Listener, Auto-Reply) im Plugins-Tab |
| Config | `aifred/lib/config.py` | MESSAGE_HUB_OWNER (Auto-Reply kommt aus `channel_toggles` in `settings.json`) |
| i18n | `aifred/lib/i18n/` | Übersetzungen (DE/EN, `de.json` / `en.json`) |

---

## Dependencies

Keine neuen System-Dependencies für Paket 1-5.
- `sqlite3` — Python Standardbibliothek
- `imaplib` — Python Standardbibliothek
- `smtplib` — Python Standardbibliothek (schon genutzt)
- `asyncio` — Python Standardbibliothek

Für spätere Pakete:
- `discord.py` — Discord Bot (pip install)
- `python-telegram-bot` — Telegram Bot (pip install)
- `signal-cli-rest-api` — Signal (Docker Container)
