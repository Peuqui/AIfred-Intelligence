# Leitfaden zur Plugin-Entwicklung

> **English version:** [plugin-development.md](../../en/guides/plugin-development.md)

AIfred nutzt ein einheitliches Plugin-System. Alle Plugins liegen in `aifred/plugins/`. System-Code (Interfaces, Registry, Security) liegt in `aifred/lib/`.

> **Sicherheit:** Vollständige Sicherheitsarchitektur: [docs/de/architecture/security.md](../architecture/security.md).
> TL;DR: Jedes Tool braucht einen `tier`, Credentials nur über `broker.get()`.

---

## Plugin-Typen

### Tool-Plugins (`plugins/tools/`)

Stellen Tools bereit, die das LLM während einer Unterhaltung aufrufen kann (Websuche, EPIM, Sandbox usw.).

**Pflicht-Interface** (`ToolPlugin`-Protocol in `aifred/lib/plugin_base.py`):

```python
# aifred/plugins/tools/my_plugin/__init__.py
from dataclasses import dataclass
from typing import Any

from ....lib.function_calling import Tool
from ....lib.plugin_base import PluginContext, load_tool_description, load_tool_parameters
from ....lib.security import TIER_READONLY

@dataclass
class MyPlugin:
    name: str = "my_plugin"  # MUSS dem Ordnernamen entsprechen
    # Keine display_name/description-Attribute: beide stehen in i18n.json (siehe Plugin-i18n)

    def is_available(self) -> bool:
        """Prüft, ob dieses Plugin laufen kann (Config, Dienste usw.)."""
        return True

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        """Gibt Tool-Instanzen für das LLM zurück."""
        async def _execute(query: str) -> str:
            return f"Result for {query}"

        return [Tool(
            name="my_tool",
            tier=TIER_READONLY,  # PFLICHT: Security-Tier deklarieren
            # Text steht in prompts/tools/my_tool.txt (fehlt/leer → RuntimeError)
            description=load_tool_description(__file__, "my_tool"),
            # Schema steht in prompts/tools/my_tool.params.json (fehlt/ungültig → RuntimeError)
            parameters=load_tool_parameters(__file__, "my_tool"),
            executor=_execute,
        )]

    def get_prompt_instructions(self, lang: str, granted_tools: "set[str] | None" = None) -> str:
        """Anleitung für den System-Prompt, aus den Fragmenten in prompts/<de|en>/."""
        from ....lib.plugin_base import load_plugin_instructions
        return load_plugin_instructions(self, lang, granted_tools)

    def get_ui_status(self, tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
        """UI-Statustext des Aufrufs: erscheint, solange der Aufruf läuft, und bleibt danach als kleine Notiz an dieser Stelle der Blase stehen. Leer = nicht zuständig."""
        return ""

# Instanz auf Modulebene (wird von der Registry gefunden)
plugin = MyPlugin()
```

**Wichtige Punkte:**
- Ein Plugin ist ein Verzeichnis `aifred/plugins/tools/<name>/` — siehe [Verzeichnisaufbau eines Plugins](#verzeichnisaufbau-eines-plugins)
- Muss ein Attribut `plugin` auf Modulebene bereitstellen; `plugin.name` muss dem Ordnernamen entsprechen (sonst loggt die Registry eine Warnung, und das Plugin ist im Plugin Manager unsichtbar)
- **Name und Beschreibung kommen aus der eigenen `i18n.json` des Plugins** (`plugin_display_name`, `plugin_description`, jeweils DE und EN) — siehe [Plugin-i18n](#plugin-i18n)
- **Jedes Tool MUSS einen `tier` deklarieren**, mit den benannten Konstanten aus `security.py`
- `PluginContext` stellt bereit: `agent_id`, `lang`, `session_id`, `state`, `user_query`, `max_tier`, `source`, `llm_history`, `metadata` (kanalspezifisch, z. B. die Telegram-`chat_id`)
- Tool-Executors sind async-Funktionen, die Strings zurückgeben (JSON bei Fehlern)
- **Kein hardcodierter LLM-Text:** Tool-Beschreibungen kommen per `load_tool_description()` aus `prompts/tools/<tool>.txt`, die Parameter-Schemas per `load_tool_parameters()` aus `prompts/tools/<tool>.params.json`, Prompt-Anweisungen per `load_plugin_instructions()` aus `prompts/<de|en>/` — beide Dateien liegen im Plugin-Verzeichnis
- `get_prompt_instructions()` bekommt `granted_tools` (die für den aktuellen Agenten freigeschalteten Tool-Namen, immer eine Liste, auch leer; es gibt kein „alle“) und liefert nur die Anleitung dieser Tools
- **Credentials über den Broker**, niemals über `os.environ` oder `config.py`

### Merkmale eines Werkzeugs

Der Kern kennt kein Werkzeug beim Namen; was er von einem Werkzeug wissen muss, sagt es selbst über Felder von
`Tool` (`aifred/lib/function_calling.py`):

| Feld | Bedeutung |
|------|-----------|
| `tier` | Sicherheitsstufe (Pflicht), siehe oben |
| `read_only` | Ändert nichts, auch wenn die Stufe höher ist (die Stufe bewertet die Daten, nicht die Wirkung) |
| `owner_gated` | Nur im Kontext des Besitzers, unabhängig von der Stufe |
| `outbound_channel` | Der Kanal, auf dem das Werkzeug sendet (leer: sendet nichts) |
| `observes` | Schaut bei jedem Aufruf neu hin (Kamera, Ereignisprotokoll): dieselbe Antwort ist keine Schleife |
| `transcript_without_result` | Das Transkript eines Sub-Agenten zeigt den Aufruf ohne das (umfangreiche) Ergebnis |
| `page_url_argument` | Das Argument, das die Webseite nennt, die das Werkzeug abruft: Der Quellenblock des Zugs führt den Abruf, auch einen fehlgeschlagenen (Beispiel: `web_fetch` → `"url"`) |
| `checks_work` | Liest oder prüft fremde Arbeit, ohne etwas zu ändern: Der Prüfer der Rezension (Censor) behält genau diese Werkzeuge (`ToolKit.for_checking`). Gesetzt in Plugins an `execute_code`, `render_html`, `web_search`, `web_fetch`, `calculate`, `calculate_date`, `convert_units` und im Kern an `read_file`, `search_in_file`, `list_files`, `describe_image`, `read_memory` |

## Verzeichnisaufbau eines Plugins

Jedes Plugin, ob Tool oder Channel, ist ein Python-Paket. Die Dateien, die die
vorhandenen Plugins verwenden (z. B. `tools/calculator/`, `tools/vigilantia/`,
`channels/telegram_channel/`):

```
aifred/plugins/tools/my_plugin/
    __init__.py            # Plugin-Code + Instanz auf Modulebene (Pflicht)
    i18n.json              # plugin_display_name + plugin_description, DE und EN (Pflicht)
    settings.json          # Nicht geheime Einstellungen (optional, schreibt das Settings-Modal)
    prompts/
        tools/
            my_tool.txt    # Tool-Beschreibung für das Modell, nur Englisch
            my_tool.params.json  # JSON-Schema der Parameter, nur Englisch
        de/
            _intro.txt     # Plugin-weite Anleitung, sobald mindestens ein Tool freigeschaltet ist
            my_tool.txt    # Nur sichtbar, wenn my_tool freigeschaltet ist
            my_tool+other_tool.txt  # Nur sichtbar, wenn BEIDE Tools freigeschaltet sind
        en/
            ...            # Dieselben Dateinamen wie in de/
    tools.py, db.py, …     # Weitere Module nach Bedarf (z. B. epim, email_channel)
```

| Datei | Gelesen von | Verhalten |
|-------|-------------|-----------|
| `prompts/tools/<tool>.txt` | `load_tool_description(__file__, "<tool>")` | Bei jedem Toolkit-Build frisch gelesen; fehlende oder leere Datei → `RuntimeError`, kein Fallback-Text. Nur Englisch — Empfänger ist das Modell |
| `prompts/tools/<tool>.params.json` | `load_tool_parameters(__file__, "<tool>", enums=…, values=…)` | Siehe [Tool-Parameter](#tool-parameter-promptstoolsparamsjson) |
| `prompts/<de\|en>/*.txt` | `load_plugin_instructions(plugin, lang, granted_tools)` | Dateiname = benötigte(s) Tool(s), mit `+` verknüpft (UND); `_intro.txt` wird vorangestellt, sobald mindestens ein Tool des Plugins freigeschaltet ist. Derselbe Lader (`prompt_loader.load_tool_instructions`) liest die Anleitung der Kern-Dateiwerkzeuge aus `prompts/<de\|en>/document_tools/` |
| `i18n.json` | `plugin_display_name()`, `plugin_description()`, Settings-Modal | Siehe [Plugin-i18n](#plugin-i18n) |
| `settings.json` | Channels: `BaseChannel.load_settings()` / `save_settings()`; Tools: `load_plugin_settings(__file__)` / `save_plugin_settings(__file__, …)` | Siehe [Credential-Speicherung](#credential-speicherung-secrets-gegen-settings) |

Größere Plugins teilen sich zusätzlich in Unterpakete auf (z. B. `google_suite/` mit
`calendar/`, `contacts/`, `drive/`, `tasks/`). Plugin-eigene Datendateien sind ebenfalls
in Ordnung (z. B. `bible/book_aliases/de.json`). Gemeinsame Logik mehrerer Plugins gehört
nach `aifred/lib/`, niemals in einen Import aus einem anderen Plugin.

### Hilfsskripte und Bibliotheks-Bezeichnungen

Ein Plugin bringt seine Hilfsskripte (Aufbau eines Bestands, Prüfen, Neu-Indexieren, Messen) in `scripts/` seines Ordners mit, nicht in das `scripts/` des Projekts (Beispiele: `bible/scripts/build_bible.py`, `judaica/scripts/download_judaica.py`, `audio_player/scripts/scan_loudness.py`). Aufruf mit dem Dateipfad, z. B. `venv/bin/python aifred/plugins/tools/judaica/scripts/verify_judaica.py`.

Ein Plugin bringt auch seine Installation mit (seit Paket 8c, 02.12.2026): `requirements.txt` mit den Python-Paketen, die der Kern nicht schon mitbringt, fest gepinnt (`name==version`; braucht ein zweites Plugin dasselbe Paket, mit demselben Pin), `requirements-nodeps.txt` für Pakete, die ohne ihre eigenen Abhängigkeitslisten zuletzt installiert werden, und `install.sh` für Systempakete, eigene Container und Prüfungen. `scripts/setup-python.sh` installiert die Requirements aller Plugins mit denen des Kerns in einem pip-Lauf, `scripts/install-all.sh` sourct jedes `install.sh` in Schritt 2g (mit `PLUGIN_DIR`; es nutzt die Helfer des Installers `install_one`, `verify_step`, `warn_step`, `ask`, `docker_run` und ruft kein `exit`); eingesammelt wird über `scripts/plugin-files.sh`. Ein eigener Container ist ein eigenes Compose-Projekt im Ordner des Plugins (Beispiel: `research/searxng/`). Eine Bibliothek ohne Typ-Stubs bekommt ihre Ausnahme am Import im Plugin (`# type: ignore[import-untyped]`), nicht in `mypy.ini`. Wächter: `tests/test_plugin_installation.py`.

Hat ein Plugin eigene Dokumente, die die Bibliothek (`scripts/bibliothek_server.py`) in Treffern anzeigt, liegt die Bezeichnung dieser Bestände in `source_labels.json` im Plugin-Ordner: ein Objekt mit der Liste `patterns` aus Paaren `[Anfang des Dateinamens unter data/documents/, Bezeichnung]`; es gewinnt der längste passende Anfang (Beispiel: `bible/source_labels.json`, `["bibel/Luther/", "Bibel — Luther"]`). Die Bibliothek sammelt die Dateien nur der eingeschalteten Plugins (`plugin_registry.files_of_tool_plugins_on`) und liest sie bei jeder Antwort neu; der Kern nennt keinen Bestand.

Was ein Plugin von der Welt kennt (Anbieter, Dienste, Protokolle, Geräte, seinen Anzeigenamen als Kanal), nennt es in `foreign_names.json` seines Ordners, eine JSON-Liste (Beispiel: `research/foreign_names.json` mit `Brave`, `Tavily`, `SearXNG`, `r.jina.ai`). Der Wächter `tests/test_core_names_no_plugin.py` prüft, dass der Kern keinen dieser Namen als eigenes Wort nennt (Groß- und Kleinschreibung zählt) und dass jeder Name im Plugin selbst vorkommt. Keine allgemeinen Wörter („Google“, „E-Mail“).

### Channel-Plugins (`plugins/channels/`)

Empfangen und senden Nachrichten über externe Dienste (E-Mail, Discord, Telegram usw.).

Jedes Channel-Plugin ist ein **in sich geschlossenes Verzeichnis**:

```
aifred/plugins/channels/my_channel/
    __init__.py     # Plugin-Code (BaseChannel-Unterklasse + Instanz auf Modulebene)
    i18n.json       # Name, Beschreibung, Credential-Labels (DE und EN, Pflicht)
    settings.json   # Automatisch erzeugt: nicht geheime Einstellungen (Ports, Hosts usw.)
    prompts/tools/  # Beschreibungen der kanaleigenen Tools (z. B. telegram_send.txt)
```

Code, Texte und nicht geheime Einstellungen liegen alle im Ordner — in den zentralen
UI-Übersetzungen (`aifred/lib/i18n/`) wird nichts eingetragen. Nur geheime Felder
(`is_secret=True`) landen in der `.env`.

**Pflicht-Interface** (`BaseChannel`-ABC in `aifred/lib/plugin_base.py`):

```python
from ....lib.plugin_base import BaseChannel, CredentialField
from ....lib.credential_broker import broker

class MyChannel(BaseChannel):
    # ── Identität (Pflicht) ──────────────────────────
    @property
    def name(self) -> str: return "my_channel"

    # Name und Beschreibung: plugin_display_name / plugin_description in i18n.json

    @property
    def icon(self) -> str: return "message-circle"  # Name des Lucide-Icons

    # ── Credentials (Pflicht) ───────────────────────
    @property
    def credential_fields(self) -> list[CredentialField]:
        return [
            # Secrets → .env (is_password=True impliziert is_secret=True)
            CredentialField(env_key="MY_TOKEN", label_key="my_token_label", is_password=True),
            # Config → settings.json des Plugins (is_secret=False, der Default)
            CredentialField(env_key="MY_PORT", label_key="my_port_label", placeholder="8080"),
        ]

    def is_configured(self) -> bool:
        return broker.is_set("my_channel", "token")

    def apply_credentials(self, values: dict[str, str]) -> None:
        broker.set_runtime("my_channel", "enabled", "true")
        broker.set_runtime("my_channel", "token", values.get("MY_TOKEN", ""))

    # ── Listener (Pflicht) ──────────────────────────
    async def listener_loop(self) -> None:
        """Dauerhaft laufende Schleife. CancelledError für sauberes Beenden behandeln."""
        token = broker.get("my_channel", "token")  # Credential erst bei Verwendung holen
        ...

    # ── Antwort (Pflicht) ─────────────────────────────
    async def send_reply(self, outbound, original) -> None:
        """Sendet eine Antwort auf eine eingehende Nachricht.

        Wichtig: Agenten erzeugen Markdown. Den Text vor dem Senden durch
        `self.format_outbound(outbound.text)` schicken, damit der
        Empfänger ein Format sieht, das sein Client darstellen kann — siehe unten.
        """
        rendered = self.format_outbound(outbound.text)
        # ... rendered["text"] verwenden (und rendered["html"] bei E-Mail) ...

    # ── Kontext (Pflicht) ───────────────────────────
    def build_context(self, message) -> str:
        """Baut den LLM-Prompt-Kontext. Dateien aus prompts/ verwenden, keinen hardcodierten Text."""
        from ....lib.plugin_base import load_plugin_prompt
        return load_plugin_prompt(__file__, "context/inbound", sender=message.sender, text=message.text)

    # ── Ausgangsformatierung (optional überschreibbar) ──────
    def format_outbound(self, text: str) -> dict[str, str]:
        """Wandelt Agenten-Markdown in kanalspezifische(s) Format(e) um.

        Default-Verhalten (Passthrough): gibt ``{"text": text}`` zurück.
        Überschreiben für Kanäle, deren Empfänger kein Markdown darstellen können.
        Die gemeinsamen Konverter in ``aifred/lib/markdown_render.py`` verwenden:
            * ``md_to_html(text)`` — vollständiges HTML (z. B. für den text/html-Teil einer E-Mail)
            * ``md_to_plain(text)`` — Markdown-Markierungen entfernt

        Konventionen für das zurückgegebene Dict:
            * ``{"text": ...}``               — Klartext-/gerenderte Darstellung
            * ``{"text": ..., "html": ...}``  — Multipart im E-Mail-Stil
            * ``{"text": ..., "parse_mode": ...}`` — Hinweis im Telegram-Stil
        """
        # Discord-Beispiel (Markdown ist nativ — keine Umwandlung):
        return {"text": text}

        # E-Mail-Beispiel (multipart/alternative):
        # from ....lib.markdown_render import md_to_html, md_to_plain
        # return {"text": md_to_plain(text), "html": md_to_html(text)}

        # Telegram/EPIM-Beispiel (Klartext, robust):
        # from ....lib.markdown_render import md_to_plain
        # return {"text": md_to_plain(text)}

    # ── Optional ─────────────────────────────────────
    def build_reply_metadata(self, message) -> dict:
        return {}

    def get_tools(self, ctx) -> list:
        """Optional: Tools, die dieser Kanal bereitstellt (z. B. discord_send)."""
        return []

# Instanz auf Modulebene (wird von der Registry gefunden)
MyChannel_instance = MyChannel()
```

**Wichtige Punkte:**
- Das Plugin liegt in `aifred/plugins/channels/{name}_channel/` (`BaseChannel` leitet den Pfad der `settings.json` aus diesem Ordnernamen ab)
- Muss eine `BaseChannel`-Instanz auf Modulebene bereitstellen (die Registry übernimmt jede `BaseChannel`-Instanz im Modul)
- `listener_loop()` muss unbegrenzt laufen und `asyncio.CancelledError` behandeln
- `build_context()` lädt den Rahmen der Nachricht aus dem eigenen Plugin-Ordner (`prompts/<de|en>/context/inbound.txt`, `load_plugin_prompt`), nicht aus dem Kern-Baum `prompts/shared/`. Antwortet der Kanal nicht dem Benutzer (wie AI-Connect einem anderen Assistenten), gibt `situation(lang)` die eigene Situation zurück (`context/situation.txt`); `markdown_output = False` lässt die Formatregeln weg, wenn die Antwort gesprochen oder als reiner Text ausgeliefert wird
- **Credentials über `broker.get()`**, niemals über `os.environ` oder globale Variablen aus `config.py`
- `broker` löst `(service, key)` zur Umgebungsvariable `<SERVICE>_<KEY>` auf; einen Eintrag in `credential_broker.py: _CREDENTIAL_MAP` brauchst du nur, wenn der Variablenname davon abweicht
- Channel-Tools MÜSSEN benannte Tier-Konstanten verwenden (typischerweise `TIER_COMMUNICATE`) und ihre Beschreibung per `load_tool_description(__file__, "<tool>")` laden
- Optionale Properties: `always_reply` (Default `False`; `True` blendet den Auto-Reply-Schalter aus) und `has_allowlist` (Default `True`; `False` blendet die Allowlist-Zeile aus, z. B. FreeEcho.2)
- **Ausgangsformatierung**: `outbound.text` in `send_reply()` durch `self.format_outbound()` leiten. Agenten erzeugen Markdown — nur Discord stellt es nativ dar. E-Mail/Telegram/EPIM usw. brauchen eine Umwandlung über `md_to_html` / `md_to_plain` aus `aifred/lib/markdown_render.py`.

## Tool-Parameter (`prompts/tools/*.params.json`)

Das JSON-Schema der Parameter eines Tools liegt, wie seine Beschreibung, nicht im
Code, sondern im Plugin-Verzeichnis: `prompts/tools/<tool>.params.json`. Die
Parameter-Beschreibungen sind Prompt-Material für das Modell (sie steuern, wie es
die Argumente füllt) und stehen deshalb nur auf Englisch in der Datei.

`load_tool_parameters(__file__, "<tool>")` (`aifred/lib/plugin_base.py`) liest die Datei
bei jedem Toolkit-Build frisch — Datei editieren und der nächste Turn reicht. Die Datei
enthält ein Objekt-Schema (`"type": "object"`, `properties`, `required`). Ein Tool
ohne Parameter bekommt `{"type": "object", "properties": {}, "required": []}`.

Was der Code bestimmt, setzt er beim Laden ein, statt es in der Datei zu doppeln:

- `enums={"param": [...]}` — erlaubte Werte aus den Konstanten des Plugins. Die Datei markiert die Stelle mit `"enum": []`.
- `values={"name": wert}` — ersetzt `{name}`-Platzhalter in der Datei (z. B. Grenzwerte aus der Config in einer Beschreibung).

Fail-loud, kein Fallback: fehlende oder ungültige Datei, kein Objekt-Schema, ein
Platzhalter oder Parameter, den die Datei nicht kennt → `RuntimeError` beim Toolkit-Build.

**Ein Werkzeug ergänzen:**

1. `prompts/tools/<tool>.txt` (Beschreibung) und `prompts/tools/<tool>.params.json` (Schema) anlegen.
2. Im Plugin `Tool(..., description=load_tool_description(__file__, "<tool>"), parameters=load_tool_parameters(__file__, "<tool>"), ...)` eintragen.
3. Die Namen der Executor-Argumente müssen zu `properties` passen; `required` darf nur dort beschriebene Parameter nennen.

`tests/test_tool_parameters.py` lädt jede `*.params.json` unter `aifred/plugins/`
und prüft, dass `required` nur beschriebene Parameter nennt und die zugehörige
`<tool>.txt` existiert.

## Markdown-Umwandlung für ausgehende Nachrichten

Agenten in AIfred erzeugen standardmäßig Markdown — gut für die Browser-UI und Discord (stellt Markdown nativ dar), aber unlesbar in E-Mail-Clients (`**fett**` erscheint als Rohtext), Telegram, EPIM und ähnlichen Zielen.

Der Hook `BaseChannel.format_outbound(text) -> dict[str, str]` ist die einzige Stelle, an der jeder Kanal entscheidet, wie das Markdown des Agenten für seinen Empfänger dargestellt wird. Default ist Passthrough (`{"text": text}`). Überschreiben, wenn dein Kanal eine Umwandlung braucht.

**Gemeinsame Konverter** (`aifred/lib/markdown_render.py`):

| Funktion | Zweck |
|----------|---------|
| `md_to_html(text)` | Vollständiges HTML-Rendering. Wird von E-Mail für den MIME-Teil `text/html` verwendet. Basiert auf mistune (CommonMark + GFM-Tabellen/Durchstreichen/Task-Listen). In Markdown eingebettetes HTML wird automatisch escaped (XSS-sicher). |
| `md_to_plain(text)` | Entfernt Markdown-Markierungen, erhält Inhalt + Struktur (Listen werden zu `•`, Links zu `text (url)`, Überschriften behalten ihren Text ohne `#`, Fenced Code behält den Inhalt ohne Backticks). Tabellen bleiben unverändert — in Monospace bleiben sie lesbar. |

**Rezepte nach Kanaltyp:**

```python
# Kanal, der Markdown nativ darstellt (Discord):
def format_outbound(self, text: str) -> dict[str, str]:
    return {"text": text}  # Passthrough — der Default funktioniert auch

# Kanal, der HTML neben Klartext unterstützt (E-Mail):
def format_outbound(self, text: str) -> dict[str, str]:
    from ....lib.markdown_render import md_to_html, md_to_plain
    return {"text": md_to_plain(text), "html": md_to_html(text)}

# Kanal, der robusten Klartext will (Telegram, EPIM):
def format_outbound(self, text: str) -> dict[str, str]:
    from ....lib.markdown_render import md_to_plain
    return {"text": md_to_plain(text)}
```

In `send_reply()` `self.format_outbound(outbound.text)` aufrufen und die passenden Felder an deinen Transport übergeben (SMTP, REST-API usw.). Konkrete Überschreibungen: siehe `email_channel/__init__.py` und `telegram_channel/__init__.py`; `discord_channel` nutzt den Default-Passthrough.

**Warum ein Dict als Rückgabetyp?** Verschiedene Kanäle brauchen verschiedene Beigaben: E-Mail braucht sowohl `text` als auch `html` für `multipart/alternative`, Telegram unterstützte früher ein `parse_mode`-Flag, künftige Kanäle brauchen vielleicht andere Hinweise. Ein Dict hält das Interface flexibel, ohne dass die Parameter explodieren.

## Credential-Speicherung: Secrets gegen Settings

`CredentialField` hat ein Flag `is_secret`, das steuert, wo Werte gespeichert werden:

| `is_secret` | Speicherort | Beispiel |
|-------------|---------|---------|
| `True` | `.env`-Datei + `os.environ` | Passwörter, API-Keys, Bot-Tokens |
| `False` (Default) | `settings.json` des Plugins | Ports, Hosts, Pfade, Engine-Auswahl |

`is_password=True` setzt automatisch `is_secret=True`.

**Beim Start (Channels):** Findet die Registry einen Kanal, ruft sie `load_settings_to_env()` auf. Das kopiert die nicht leeren Werte aus der `settings.json` des Kanals nach `os.environ` (sie haben Vorrang vor der `.env`), sodass `credential_broker` und `is_configured()` nahtlos funktionieren.

**Tool-Plugins** lesen ihre `settings.json` direkt über `load_plugin_settings(__file__)` aus `aifred/lib/plugin_base.py` (Gegenstück: `save_plugin_settings(__file__, settings)`).

**Tabellen:** Hält ein Plugin eine Liste von Zeilen in einer eigenen Datei (nicht in `settings.json`), bietet es sie über die Eigenschaft `table_settings` als Tabelle in seinem Einstellungsformular an (`TableSetting` mit `TableColumn` aus `plugin_base`). `load` liefert die Zeilen (ein Dict je Zeile, nach Spaltenschlüssel), `save` prüft sie, wirft `Invalid` mit dem Grund und schreibt die Datei; das Formular schickt die Tabellen mit „Speichern“, eine abgelehnte Zeile zeigt ihren Grund und schreibt nichts anderes. `<label_key>` ist die Überschrift der Tabelle und `<label_key>_hint` ihre Erklärung als sichtbarer Text; beide und die Spaltenüberschriften stehen in der `i18n.json` des Plugins. Beispiel: die Sprach-Weichen des FreeEcho.2-Kanals (`voice_routes.py`).

**Passwortspalten in Tabellen:** Eine Spalte mit `TableColumn(..., is_password=True)` verhält sich wie ein einzelnes Passwortfeld. Das Plugin hält den Wert selbst (etwa im Credential-Broker); sein `load` liefert ihn in der Zeile oder `""`, der Kern schickt ihn aber nie an den Browser: In der Ansicht ist jede Passwortzelle leer, und `stored` (parallel zu `rows`, je Zeile die Schlüssel der Passwortspalten mit gespeichertem Wert) sagt der Oberfläche, wo sie „gespeichert“ anzeigt. Beim Speichern reicht der Kern die Zeilen unverändert an `save` durch: Eine leere Passwortzelle heißt „das gespeicherte behalten“, eine gefüllte ist ein neues Passwort. Der Kern kennt keine Zeilenidentität; das Plugin ordnet die leere Zelle selbst seiner Zeile zu (etwa über den Namen) und lehnt mit `Invalid` eine Zeile ab, für die es keines gespeichert hat und die keines mitschickt. Ein Passwort darf in keiner `Invalid`-Meldung, keinem Log und keiner anderen Ausgabe des Plugins stehen.

**Zahlenfelder:** `CredentialField(number=NumberRange(minimum, maximum, integer=…))` macht ein Feld zum Zahlenfeld (`PORT_NUMBER` für einen TCP-Port): Das Formular zeigt es als `<input type="number">` mit diesen Grenzen, und `save_form` lehnt einen Wert außerhalb (oder keine Zahl) mit 422 und dem Namen des Feldes ab, bevor etwas geschrieben wird. Leer bleibt erlaubt (der Standard des Plugins).

**Status-Listen:** Was ein Plugin nur zur Laufzeit weiß (die gerade verbundenen Pucks), meldet es über die Eigenschaft `status_tables` (`StatusTable` mit `StatusColumn`): `rows` liefert die Zeilen, `<label_key>` ist die Überschrift, `<label_key>_hint` die Erklärung und `<label_key>_empty` der Text ohne Zeilen. Das Formular zeigt die Liste schreibgeschützt mit „Aktualisieren“ (`GET /plugins/{name}/status`); eine Zelle ist ein String, ein bool (ja/nein) oder, bei `is_time=True`, ein ISO-Zeitstempel in der Ortszeit des Betrachters. Auf einem schmalen Bildschirm (bis 760 px, wie die übrige Oberfläche) wird jede Zeile zu einer Karte mit „Spaltenname: Wert“ untereinander, damit keine Spalte waagerecht verschwindet; das Plugin muss dafür nichts tun. Beispiel: „Verbundene Pucks“ des FreeEcho.2-Kanals.

## Plugin-i18n

Jedes Plugin, ob Tool oder Channel, bringt seine nutzersichtbaren Texte in seiner eigenen `i18n.json` mit. Zwei Keys sind **Pflicht**, jeweils in DE und EN:

| Key | Verwendet von |
|-----|---------|
| `plugin_display_name` | Plugin-Liste, Tool-Pill-Gruppen, Titel des Settings-Modals, Channel-Label im Message Hub, Sub-Agent-Legende |
| `plugin_description` | Glühbirne in der Plugin-Liste, Sub-Agent-Legende (`delegate_task` → `agent`) |

Sie werden **ausschließlich** über `plugin_display_name(plugin, lang)` und `plugin_description(plugin, lang)` in `aifred/lib/plugin_base.py` gelesen. Eine fehlende Datei, ein fehlender Key oder eine fehlende Sprache löst einen `RuntimeError` aus (kein Fallback-Text); `tests/test_plugin_i18n.py` prüft jedes Plugin-Paket. Debug-Meldungen verwenden `lang="en"`.

Credential-Labels und Erklärungen der Felder stehen in derselben Datei:

```json
{
  "plugin_display_name": {
    "de": "Mein Plugin",
    "en": "My Plugin"
  },
  "plugin_description": {
    "de": "Was das Plugin kann, in ein bis zwei Sätzen.",
    "en": "What the plugin does, in one or two sentences."
  },
  "my_token_label": {
    "de": "API Token",
    "en": "API Token"
  },
  "my_port_label": {
    "de": "Server Port",
    "en": "Server Port"
  },
  "my_port_label_hint": {
    "de": "Port auf dem der Server lauscht.",
    "en": "Port the server listens on."
  }
}
```

**Konvention:** Die Erklärung eines Felds heißt `{label_key}_hint` und ist die einzige Art Erklärung je Feld; Tooltip-Keys gibt es nicht (auf dem Handy gibt es kein Mouse-Over). Hat mindestens ein Feld eine Erklärung, zeigt das Formular oben eine Glühbirne: Ein Tipp blendet die Erklärungen aller Felder als Text unter dem jeweiligen Feld ein, ein zweiter blendet sie aus (Standard: aus, nichts wird gespeichert). Die Hinweise von Tabellen und Status-Listen (`{label_key}_hint` der Tabelle) sind dagegen immer sichtbar.

Das Settings-Modal löst Credential-Labels, Erklärungen und die Labels von Dropdown-Optionen **ausschließlich** über die eigene `i18n.json` des Plugins auf (Tool- wie Channel-Plugins). Ein Key, den die Datei nicht enthält, wird so angezeigt, wie er geschrieben ist; eine fehlende Erklärung bleibt leer (dann gibt es für das Feld keine). Einen Rückfall auf die zentralen UI-Übersetzungen gibt es nicht — die liegen im Paket `aifred/lib/i18n/` (`de.json`, `en.json`, `TranslationManager` in `__init__.py`) und sind nicht für Plugin-Texte gedacht.

Channel-Plugins haben zusätzlich `translate(key, lang="de")` (siehe unten): Es liefert den Eintrag für `lang`, sonst den `de`-Eintrag, sonst den Key selbst.

## Hilfsmethoden von BaseChannel

Jedes Channel-Plugin erbt diese Methoden von `BaseChannel`:

| Methode | Beschreibung |
|--------|-------------|
| `load_settings()` | `settings.json` des Plugins lesen |
| `save_settings(dict)` | `settings.json` des Plugins schreiben |
| `load_settings_to_env()` | Nicht leere Werte der `settings.json` nach `os.environ` kopieren (ruft die Registry beim Discovery auf) |
| `load_i18n()` | `i18n.json` des Plugins lesen |
| `translate(key, lang="de")` | Key über die `i18n.json` des Plugins übersetzen (Default-Sprache `de`, Rückfall auf `de`, dann auf den Key) |
| `format_outbound(text)` | Agenten-Markdown für den Kanal umwandeln (Default: Passthrough) |
| `channel_log(msg, level="info")` | In Log-Datei + stderr loggen (journalctl), innerhalb eines `session_scope` zusätzlich in die Debug-Konsole im Browser |

Tool-Plugins nutzen stattdessen die Hilfsfunktionen auf Modulebene aus `aifred/lib/plugin_base.py`: `load_plugin_settings()`, `save_plugin_settings()`, `load_plugin_i18n()`, `load_tool_description()`, `load_tool_parameters()`, `load_plugin_instructions()`.

## Was ein Plugin dem Kern meldet

Der Kern importiert kein Plugin und nennt keins beim Namen. Was ein Plugin zu einer Kernstelle beiträgt, meldet es
selbst; der Kern fragt nur ab (Plugin → Kern ist erlaubt, Kern → Plugin nicht). Gewollt atomar: Ein Plugin, das fehlt
oder sich nicht importieren lässt, meldet nichts, und mit ihm fallen alle seine Meldungen weg (Endpunkte, Upload-Ordner,
GPU-Elemente, Hooks), geloggt, während der Kern und die anderen Plugins weiterlaufen.

| Hook | Wo | Wofür |
|------|----|-------|
| `api` → `PluginApi(router, service_token=None, privacy=None)` | `BaseChannel`-Property (Default `None`), bei Tool-Plugins optionales Attribut | Die HTTP-Endpunkte, die nur dieses Plugin bedient (Pfade unter `/api`). `api/app.mount_plugin_routers()` hängt jeden Router ein, ob das Plugin an oder aus ist: Zuerst wird der Aufrufer geprüft, dann der Schalter des Plugins (Kanal: `require_channel_on`, Tool-Plugin: `require_plugin_enabled`; bei aus 409), dann läuft der Endpunkt. Wer nicht aufrufen darf, erfährt so nicht, ob das Plugin an ist. `service_token`: der Dienst im Credential-Broker (`<SERVICE>_API_TOKEN`), dessen `Authorization: Bearer`-Token jeder Endpunkt des Routers statt des Login-Cookies verlangt (für Aufrufer außerhalb des Browsers); der Kern prüft es und lässt genau diese Endpunkte (Pfad und Methode) am Cookie vorbei, eine andere Methode auf demselben Pfad nicht, das Plugin nennt seine Pfade nirgends sonst. Ohne `service_token` gilt das Login-Cookie wie für jede Seite. Das Einhängen ist ein Bauschritt (`api.build_api()`, aufgerufen vom Server, von `scripts/export_openapi.py` und der conftest der Tests), kein Import: Das Plugin importiert sein Routen-Modul wie jedes andere. Schlägt die Meldung fehl, fehlen nur die Endpunkte dieses Plugins, geloggt. Beispiel: `POST /api/audio/announce` des FreeEcho.2-Kanals (`announce_api.py`, Token `announce`). `privacy`: ein zweiter Router **nur für den Datenschutz**, nämlich Einsicht in die gespeicherten Daten des Plugins über Menschen und deren Löschen, nichts anderes. Er wird vor `router` und ohne Schalter-Prüfung eingehängt (antwortet also auch bei aus, kein 409), immer hinter dem Login-Cookie, nie hinter dem `service_token`: So kann der Nutzer gespeicherte Daten jederzeit sehen und löschen. Beispiel: die Einsicht in die gespeicherten Personen, Ereignisse und Bilder von Vigilantia und deren Löschen (`GET /vigilantia/stored`, `GET /vigilantia/face/list`, `GET /vigilantia/face/{id}/details`, `GET /vigilantia/face/{id}/embeddings`, `GET /vigilantia/face/open`, `GET /vigilantia/casus/events`, `GET /vigilantia/casus/choices`, `GET /vigilantia/casus/events/{id}/film`, `GET /vigilantia/frame`, `DELETE /vigilantia/face/{id}`, `POST /vigilantia/face/delete`, `DELETE /vigilantia/face/embedding/{id}`, `DELETE /vigilantia/casus/events/{id}`, `POST /vigilantia/casus/events/delete`); was etwas ändert, ohne zu löschen (umbenennen, zuordnen, verwerfen), bleibt beim Haupt-Router |
| `speaks_in_rooms` + `announce_rooms(target)` | `BaseChannel` (Default `False`) | Ein Kanal, dessen Ansagen in Räumen gesprochen statt an jemanden geschickt werden. `announce_rooms` liefert die Räume einer Ansage an `target` (leer oder `*` = alle, `@<gruppe>` = eine Gruppe, sonst ein Raum; nur erreichbare, leer, wenn keiner); `message_processor.resolve_announce_targets` und `announces_in_rooms` fragen nur das ab, Horarium und Meldungen gehen dann über `announce_into_rooms` |
| `plays_recordings` + `play_recording(room, wav_path, label)` | `BaseChannel` (Default `False`; setzt `speaks_in_rooms` voraus) | Ein Kanal, der in einem seiner Räume eine fertige Aufnahme (WAV-Datei) abspielt, nicht nur einen Text. So erreicht eine Aufnahme, die ein anderer Kanal gemacht hat (die Durchsage am Puck), auch diese Räume, ohne dass beide Kanäle voneinander wissen: `message_processor.recording_rooms_of_other_channels(fragender_kanal)` liefert (Kanal, Raum) aller anderen Kanäle, die an sind, in Räumen sprechen und Aufnahmen abspielen; `play_recording_in_room(kanal, raum, wav_pfad, label)` prüft, dass der Kanal an ist und den Raum hat (sonst `Conflict` bzw. `Missing`), und ruft dessen `play_recording`. Das scheitert laut mit Grund (Kamera nicht erreichbar …): eine Aufnahme, die nicht läuft, gilt nicht als gesendet. Der Kanal serialisiert selbst, was seine Räume brauchen (Portal: eine Ansage zur Zeit je Tür, gemeinsam mit `send_reply`) |
| `side_channels` → `SideChannel(name, emoji, label_key)` | `BaseChannel`-Property (Default `[]`), bei Tool-Plugins optionales Attribut | Chats, die das Plugin unter einem eigenen Kanalnamen führt, ohne dass das ein Kanal ist (kein Listener, keine Antworten), z. B. der Chat „Durchsagen“ des FreeEcho.2-Kanals oder der Chat, in dem die Meldungen eines Tool-Plugins landen (der `producer` einer Meldung ist der Kanal ihrer Sitzung; Beispiel: der Chat „Vigilantia“ mit 📷). Sitzungsliste und Blasen zeigen ihn mit `emoji` und dem Text von `label_key` aus der `i18n.json` des Plugins, ob es an oder aus ist; fehlt das Plugin, steht die Sitzung unter dem Kanalnamen ohne Emoji. Der Kern führt nur die Emojis seiner eigenen Kanäle (`NON_PLUGIN_CHANNEL_EMOJIS`: Horarium, Webhook, Inject) |
| `audio_output` → `AudioOutputChannel` | `BaseChannel`-Property (Default `None`) | Die Audio-Senke eines Kanals mit eigenen Lautsprechern: Ziele `<name>:<raum>` für den, der abspielt (die Schnittstelle: `lib/audio_channels/base.py` mit `ResolvedSource`, dem Track, den eine Senke bekommt; `target_for(ctx)` nennt das Ziel, das die Senke für eine Anfrage ist, etwa der Raum, aus dem sie kam, damit wer abspielt keinen Kanal beim Namen kennt). Der Kern spielt selbst nichts und fragt die Kanäle bei jedem Aufruf ab (`audio_channels.channel_sinks()` über `plugin_registry.on_channels()`): Ist der Hauptschalter aus, löst kein Ziel des Kanals auf, keins wird angeboten, das Abschalten des Players erreicht ihn nicht; es gibt nichts an- oder abzumelden. Ein Tool-Plugin, das abspielt (der Player), nimmt diese Senken neben seinen eigenen. Die eigenen Wege des Plugins (Antwort, Ansagen, Befehle vom Gerät) nehmen die Senke direkt, nicht über den Kern. Gemeinsame PCM-Bausteine (Format 48 kHz mono int16, Frame-Größe, Stille, der wachsende `TTSBuffer`, den `speech_synthesis` füllt) liegen im Kern in `lib/pcm_buffer.py`. Beispiel: `FreeEchoChannel.audio_output` → `freeecho2_channel/audio_channel.AUDIO_CHANNEL` |
| `media_library` → `MediaLibrary` | Tool-Plugin-Attribut (optional) | Die Bibliothek, aus der Medien gespielt werden, vom Kern den Kanälen angeboten (`lib/media_library.media_library()`; nur das Plugin, das an und verfügbar ist): `track_progress`, `track_completed`, `set_last_position`, `resume_last(target_id, ctx, pre_roll_sec)` → `ResumeResult` (mit dem eigenen Fall `nothing_unfinished`). Die Senke eines Kanals meldet dort, wo ein Track steht, der Befehl des Kanals zum Weitermachen setzt dort fort; ist das Plugin aus oder fehlt, liefert der Kern `None`, und der Kanal bekommt nichts; melden zwei Plugins eine, ist das ein Fehler. So erreicht ein Plugin ein anderes, ohne es zu importieren. Beispiel: `library.py` des Players |
| `on_startup()` (async) | Tool-Plugin (optional) | Was das Plugin einmal beim Start des Servers tut: `plugin_background.start_up_plugins` wartet nach dem Start der Hintergrundteile und vor der ersten Anfrage der Reihe nach auf jedes Tool-Plugin, an oder aus (abgeschaltet entscheidet das Plugin selbst, nichts zu starten); ein Fehler wird geloggt, die Hooks der anderen und der Server laufen weiter. Beispiel: Vigilantia startet die Hintergrund-Beobachtung der Kameras mit `auto_start` (aus oder nicht scharf: nur eine Log-Zeile) |
| `on_shutdown()` (async) | Tool-Plugin (optional) | Was das Plugin schließt, wenn der Server endet (eine Anmeldung an einem Gerät): `plugin_background.shut_down_plugins` wartet nach dem Stopp des Message Hubs der Reihe nach auf jedes Tool-Plugin, an oder aus (was es an geöffnet hat, kann seinen Schalter überdauern); ein Fehler wird geloggt, die Hooks der anderen laufen weiter. Beispiel: Vigilantia beendet jede Beobachtung und meldet die Kamera-Clients ab |
| `file_areas` → `{name: FileArea}` | Tool-Plugin-Attribut (optional) | Bereiche des Dateiauswählers, die das Plugin mitbringt (`/api/files/{bereich}`); `lib/file_areas.file_area` fragt jedes Tool-Plugin, an oder aus, und antwortet mit 409, solange der Eigentümer aus ist; ein Name zweier Plugins oder einer des Kerns (`voices`, `documents`, `chat-output-…`, `source-…`) ist ein Fehler. Beispiel: `audio` des Players (die Sandbox der Quellen) |
| `tool_bubble(tool_name, result)` → `ToolBubble \| None` | Tool-Plugin (optional) | Was ein Ergebnis eines eigenen Werkzeugs zur Sprechblase beiträgt (`lib/bubble.ToolBubble`): `artifacts` (Bubble-Artefakte, z. B. die Galerie `vision_images` oder der Film `vision_film`, an der Stelle des Zugs, an der das Werkzeug lief; jedes Bild einmal je Zug), `image_descriptions` (URL → Beschriftung, Text: ein `<image_descriptions>`-Block über den Bildern und Filmen, die die Antwort tatsächlich zeigt) und `debug_lines` (Zeilen für die Debug-Konsole). `None` für ein fremdes Werkzeug. `llm_pipeline` fragt bei jedem `tool_result` jedes eingeschaltete Tool-Plugin; aus einem Ergebnis liest der Kern nur sein eigenes Protokoll: `function_calling.SILENT_REPLY` (`"silent_reply": true` = das Werkzeug hat schon durch Handeln geantwortet, etwa eine Wiedergabe gestartet; ein Kanal sagt dann nichts mehr) und die Fehlerform `{"error": …}`. Beispiel: `plugins/tools/vigilantia/bubble.py` (Foto, Serie, Film, VLM-Beschreibung mit Fußzeile, Ereignis-Beschreibungen) |
| `upload_folders` → `[UploadFolder]` | Tool-Plugin-Attribut (optional) | Ordner, die das Plugin unter `/_upload/` ausliefert (`lib/upload_files.py`: URL-Pfad, Ordner, Routenname, Login nötig). `upload_files.mount_upload_folders` hängt sie, an oder aus, beim Bau der Server-App ein, wie die Kern-Ordner, bevor die erste Anfrage kommt; dieselbe Meldung speist die Pfadtabellen von `vision_utils` (Pfad ↔ URL, ein Ordner des Plugins gilt systemweit, nicht je Sitzung) und die Aufräumung einer Sitzung: `session_parent` = Ordner mit einem Unterordner je Sitzung, der mit dem Chat der Sitzung geht; `sendable` = ein Sende-Werkzeug eines Kanals darf seine Dateien anhängen; `thumbnails` = kleine Bilder, die die Galerie einer Meldung nebeneinander in einen Absatz stellt; `films` = seine Filme (`.mp4`) spielt eine Sprechblase ab, wo ihr Text sie nennt (an oder aus, `GET /plugins` → `film_folders`). Ein URL-Pfad oder Routenname des Kerns oder eines anderen Plugins ist ein Fehler. Beispiel: `/_upload/vigilantia` und `/_upload/face_crops` von Vigilantia |
| `gpu_release_items` → `{name: GpuReleaseItem}` | Tool-Plugin-Attribut (optional) | Was vom Plugin eine Grafikkarte belegen kann, als Element der Freigabe-API für GPU-Orc (`GET /api/gpu/holders`, `POST /api/gpu/release`, Token `GPU_RELEASE_API_TOKEN`): `holders()` nennt, was es gerade auf den Karten hält (nichts starten), `release(force=, reason=)` beendet es und weist die Karte frei (`GpuReleaseResult`); beide blockieren und laufen in einem Thread. `lib/gpu_release.gpu_release_items` fragt jedes Tool-Plugin, an oder aus (ein abgeschaltetes kann noch eine Karte halten); ein Name zweier Plugins ist ein Fehler. Beispiel: `face-worker` von Vigilantia |
| `needs_image_model` | Tool-Plugin-Attribut (optional, Default `False`) | Ob das Plugin, solange es an ist, das Bildmodell jederzeit braucht (ein Werkzeug sieht mitten in einer Antwort eine Kamera an). Der Kern hält dann den Platz des Bildmodells auf den Karten frei (`lib/image_model.space_held`: die Kern-Einstellung `image_model.reserve` oder ein eingeschaltetes Plugin mit diesem Bedarf; die Kalibrierung wählt dann die `-vlm-<key>`-Varianten, „Immer geladen“ lädt). Ein abgeschaltetes Plugin zählt nicht; die Einstellungen nennen die Plugins, die den Platz halten. Wie das Bildmodell bleibt (Modus, Host, Keep-Alive, Kontext), ist Kern-Einstellung, nicht Sache des Plugins. Beispiel: Vigilantia |
| `separate_document_folders` → `tuple[str, ...]` | Tool-Plugin-Attribut (optional) | Ordner des Dokumentenordners, die nur die eigenen Werkzeuge des Plugins durchsuchen (ein eigener Bestand): `search_documents` ohne Ordnerangabe lässt sie samt Unterordnern aus, mit Ordnerangabe werden sie durchsucht (`document_store.separate_document_folders`, an oder aus; ein abgeschaltetes Plugin hält seinen Bestand also weiter aus der allgemeinen Suche, ein fehlendes nicht). Ein Ordner, den zwei Plugins melden, ist ein Fehler, der den Start des Servers abbricht (`create_app`). Seit Paket 6a (01.12.2026) statt einer Liste im Kern. Beispiel: `bible` meldet `bibel`, `judaica` meldet `judaica` |
| `background_parts() -> dict[str, BackgroundPart]`, `on_switched_off()` / `on_switched_on()` | Tool-Plugin (optional) | Was das Plugin im Hintergrund am Laufen hält, genau solange es an ist (`lib/plugin_background.sync_background_parts`, beim Start und nach jedem Umschalten), und was es beim Umschalten selbst tun muss (z. B. Wiedergabe beenden). Einzelheiten: [Aktivieren / Deaktivieren](#aktivieren--deaktivieren) |
| `document_source` → `DocumentSource \| None`, `document_source_key` | Tool-Plugin-Attribut (optional) | Eine weitere Quelle der Dokumentenseite neben dem lokalen Dokumentenordner (`lib/document_sources.py`; `None`, solange das Modul aus ist). `document_source_key` ist ihr stabiler Schlüssel; im Dateiauswähler erscheint sie als Bereich `source-<Schlüssel>`. Beispiele: die Dateien von Nextcloud, Google Drive |
| `address_book` → `AddressBook \| None` | Tool-Plugin-Attribut (optional) | Das Adressbuch des Besitzers (`lib/address_books.AddressBook`: `knows_mail_address(address)`; `None`, solange das Modul aus ist). Der Kern fragt damit, ob eine Mailadresse einem Kontakt gehört (`address_books.known_mail_address`: E-Mail- und Horarium-Werkzeuge). Beispiel: die Kontakte von Nextcloud |
| `groupware` → `Groupware \| None` | Tool-Plugin-Attribut (optional) | Der Server mit Terminen, Kontakten und Aufgaben des Besitzers (`lib/groupware.Groupware`: `events`, `contacts`, `tasks` liefern Zeilen der Suche mit `id`, `delete_event`, `delete_contact`, `delete_task` löschen eine davon; `None`, solange er nicht eingerichtet ist). Der Kern bietet ihn an (`groupware.groupware()` über `plugin_registry.offered_by_one_tool_plugin`, denselben Helfer wie `media_library`; nur das Plugin, das an und verfügbar ist); ist es aus oder fehlt, liefert er `None`, melden zwei Plugins einen, ist das ein Fehler. Wer fragt: ein Plugin, das dieselben Einträge in einem eigenen Programm führt und dessen Löschungen nachträgt (der Hintergrundteil `epim_deletion_sync` von EPIM). Beispiel: der Store von Nextcloud |
| `oauth_provider` → `OAuthProvider` | Tool-Plugin-Attribut (optional) | Der Anmelde-Anbieter (OAuth), den das Plugin mitbringt (`lib/oauth/broker.py`; der Kern kennt keinen eigenen). Das Einstellungsfenster des Plugins bietet dann Verbinden und Trennen (`plugin_admin.oauth_link`, `oauth_disconnect`), seine Werkzeuge holen das Token mit `oauth_broker.get_token(anbieter)`. Beispiel: Google (`google_suite/oauth.py`) |
| `aggregated_scopes() -> list[str]`, `oauth_grant_current(granted) -> bool` | Tool-Plugin (optional, zusammen mit `oauth_provider`) | Die Rechte, die eine Anmeldung anfragt, und ob die gewährten Rechte für die Einstellungen des Plugins reichen (ohne `oauth_grant_current` genügt jede Anmeldung). Beispiel: `google_suite` (Rechte der eingeschalteten Dienste) |
| `reading_proxy_hosts` → `tuple[str, ...]` | Tool-Plugin-Attribut (optional) | Rechner eines Lese-Proxys, über den die Werkzeuge des Plugins Seiten holen (`https://<Rechner>/<Adresse>` liest die Seite `<Adresse>`). Der Kern zählt eine solche Adresse als die Seite, für die sie steht (`url_utils.strip_reader_proxy`, an oder aus). Beispiel: `research` |
| `default_tier` | `BaseChannel`-Attribut (Default `TIER_COMMUNICATE`) | Die höchste Werkzeug-Stufe einer Nachricht auf diesem Kanal, solange der Nutzer im Plugin Manager keine andere einstellt (`security.default_tier`). Der Kern kennt nur die Stufen seiner eigenen Quellen (`DEFAULT_TIER_BY_CORE_SOURCE`: Browser, Scheduler, Webhook). Beispiel: AI-Connect `TIER_READONLY` |
| `default_rate_limit` | `BaseChannel`-Attribut (Default `0` = unbegrenzt) | Werkzeug-Aufrufe je Zeitfenster (`SECURITY_RATE_LIMIT_WINDOW_SEC`) für diesen Kanal (`security.rate_limit`). In `.env` überschreibbar als `SECURITY_RATE_LIMIT_<NAME>`, für jeden Kanal gleich benannt |
| `is_owner(sender, metadata) -> bool` | `BaseChannel` (Default: niemand) | Ob die Nachricht vom Eigentümer kommt: hebt die Stufe auf mindestens `OWNER_TIER` und gibt das Vertrauensetikett `owner` (`security._is_owner`, `resolve_tier_for_sender`, `resolve_trust_label`). Es zählt nur, was der Kanal prüfen kann, nie ein Name, den ein Absender frei wählt: E-Mail die SPF/DKIM/DMARC-Bewertung `pass` plus die erste Zeile der Allowlist, Telegram `metadata["user_id"]`, Discord `metadata["author_id"]` (je die erste Zeile der Allowlist), FreeEcho.2 ein per Token angemeldeter Puck |
| `verified_senders` | `BaseChannel`-Attribut (Default `False`) | Ob jeder Absender, der den Kanal erreicht, einer ist, den der Besitzer an einem Merkmal zugelassen hat, das der Absender nicht wählen kann (eine Zahlen-ID auf einer Allowlist, die bei Fehlern schließt; ein Gerät im Haus, per Token angemeldet). `security.senders_verified(source)` antwortet damit, für die eigene Quelle des Kerns (`VERIFIED_CORE_SOURCES`: der Browser) entscheidet der Kern. Gilt je Kanal, nicht je Nachricht: Auf einem Kanal, auf dem sich ein Absender als ein anderer ausgeben kann (das From einer Mail), zählt auch die Nachricht des Besitzers nicht. Ein Plugin fragt es, bevor es anbietet, was nur der Besitzer selbst sehen darf. Beispiel: Telegram, Discord und FreeEcho.2 `True`; Vigilantia bietet nur dort die Kamera-Werkzeuge an |
| `recipient_from_mapping(entry) -> str` | `BaseChannel` (Default: erste ID unter dem Kanalnamen) | Wohin eine selbständige Sendung (Ergebnis eines Auftrags, Meldung) an einen Nutzer geht, aus dessen Eintrag in `user_mapping.json`; leer, wenn er auf diesem Kanal keinen hat. Der E-Mail-Kanal nimmt zuerst `email_out` (`message_processor._resolve_channel_recipient`) |
| `fallback_recipient() -> str` | `BaseChannel` (Default leer) | Das Ziel einer selbständigen Sendung, wenn niemand genannt ist und `user_mapping.json` niemanden auf diesem Kanal kennt: bei E-Mail und Telegram die erste Zeile der Allowlist, bei Discord der erste beobachtete Kanal (`channel_ids`); leer heißt, es wird nicht gesendet |
| `VoiceRoute(name, label)` | `lib/routing_table.py` | Eine Sprach-Weiche: ein Wake-Wort, dessen Worte an einen externen Dienst gehen. Der Kanal übergibt sie an `open_routed_session`, `session_for_channel`, `record_autonomous_turn`, `announce_into_rooms` und `record_routed_voice_turn`; `name` ist der Schlüssel der Route (`channel_route_key`), `label` der lesbare Name des Dienstes (Titel der Sitzung, Absender). Der Kern liest keine Routentabelle |
| `metadata["calibration_gate"]` | `send_reply` | Während einer GPU-Kalibrierung schickt `process_inbound` jedem Kanal eine Absage mit diesem Marker. Ein Kanal, der die Antwort sprechen würde, gibt stattdessen sein eigenes Zeichen (der FreeEcho.2-Kanal einen lokalen Ton), denn eine Sprachausgabe belegte die GPU |
| `UserError(key, catalog=<Plugin-Ordner>, …)` | `lib/user_error.py` | Eine Ablehnung des Plugins selbst (`Invalid`, `Missing` …): Der Text `error_<key>` steht in der `i18n.json` des Plugins, nicht in den Kern-Texten. Die API und `message(lang)` lesen ihn dort (`plugin_i18n_text`) |

Eigene Texte liest ein Plugin mit `plugin_text(<Plugin-Ordner>, key, lang=None, count=None, **werte)` aus
`plugin_base` aus seiner `i18n.json`, nicht mit dem `t()` des Kerns: Platzhalter werden gefüllt, mit `count` gilt die
Plural-Regel von `t()` (`<key>_plural` für jede Zahl außer eins, `i18n.plural_key`). `lang` nimmt es wie `t()`
(`TranslationManager.resolve_lang`): ohne Sprache die der Oberfläche, `auto` als Deutsch, eine unbekannte als die
Standardsprache. Keine eigenen Text- oder Sprach-Helfer in Plugins.

## Meldungen an die Kanäle (Alarmbus)

Eine Meldung, die ein Plugin von sich aus an die Kanäle schickt (eine Kamera sieht jemanden, ein Gerät meldet einen
Fehler), gibt es dem Alarmbus des Kerns: `alert_bus.get_default_dispatcher().emit(AlertEvent(...))`. Die Regeln in
`data/alert_rules.json` entscheiden, wohin sie geht; der Kern liest nur die neutralen Felder der Meldung:
`producer`, `category`, `source_id`, `severity`, `title`, `body`, `dedup_key`, `attachments` (Liste
`envelope.Attachment(path, label)`: die Dateien in Anzeigereihenfolge, jede mit der Beschriftung, die das Plugin ihr
gibt), `media_gallery` (Bild-URLs für die Sitzung), `describe` (optional: ein eigener Beschreiber
`async () -> str | None`, den der Bus nur fragt, wenn eine Regel eine Beschreibung will, und dessen Fehler nur die
Beschreibung kostet), `session_key`, `session_title`, `timestamp`. Was nur das Plugin weiß (welcher Cluster, welche
Linse, wohin die Beschreibung zurückgeschrieben wird), steckt es in seine Anhänge und seinen Beschreiber, nicht in
den Kern. Ausführlich: [Proaktive Alarme](../architecture/proactive-alerts.md). Beispiel: `plugins/tools/vigilantia/vision_alerts.py`
(Vigilantia).

Ein Kanal bekommt die Anhänge als `outbound.attachments` in `send_reply`: Er schickt, was sein Dienst trägt (Telegram
mehrere als Album, Discord ein Bild), und zeigt, wo er eine Datei benennt, ihr `label`; woher eine Datei kommt, liest
er nirgends heraus.

## Oberfläche eines Plugins (`frontend/`)

Ein Tool-Plugin bringt seine Teile der Oberfläche in seinem eigenen Ordner mit; der Kern nennt kein Plugin und blendet
nichts per Namensliste ein oder aus. `frontend/src/lib/pluginFrontends.ts` sammelt beim Bauen jede Datei
`aifred/plugins/tools/<name>/frontend/plugin.ts` ein (`import.meta.glob`); der Ordnername ist der Plugin-Name. Alles,
was ein Plugin meldet, erscheint nur, solange es an ist (`stores/plugins.ts`), und folgt dem Schalter sofort.

```ts
// aifred/plugins/tools/<name>/frontend/plugin.ts
import type { PluginFrontend } from "@core/lib/pluginFrontends";
import Row from "./Row.vue";

const frontend: PluginFrontend = {
  // Teile für benannte Steckplätze der Kern-Seiten (<PluginSlot name="…">)
  slots: { "audio-voice-rows": Row },
  // eigene Seiten: Route und Menüeintrag (after = Pfad des Kern-Eintrags davor, ohne: ans Ende)
  pages: [{ path: "/<seite>", component: () => import("./Page.vue"), menu: { icon: SomeIcon, label: "<name>.nav", after: "/documents" } }],
};
export default frontend;
```

- **Steckplätze:** Die Namen stehen als Typ `SlotName` in `pluginFrontends.ts`, ein vertippter Name fällt bei
  `vue-tsc` auf. Eine Kern-Seite setzt `<PluginSlot name="…" …>` an die Stelle; die Attribute des Platzes gehen an
  jeden Teil. Die Seite gestaltet die Teile über ihre Klassen. Bisher: `audio-voice-rows` (Zeilen `<tr>` der
  Stimmen-Tabelle der Seite Audio; Props `engine` = die gezeigte Engine, `call` = zeigt eine Ablehnung als Hinweis der
  Seite, ohne einen Hinweis der Seite zu löschen; eine Antwort, die erst nach einem Engine-Wechsel oder nach dem
  Ausblenden ankommt, darf der Teil nicht mehr schreiben; Klassen `who`, `apart` für den dickeren Trennstrich),
  `audio-voice-hints` (Hinweise `<p class="hint">` unter der Tabelle), `audio-sections` (eine eigene `<section>` am Ende
  der Seite Audio, gestaltet wie die Karten der Seite; z. B. die Quellen des Players), `chat-toolbar` (Bedienelemente
  rechts am Ende der Chat-Leiste unter dem Eingabefeld, alle zusammen in einem Behälter `plugin-tools` nebeneinander
  mit Abstand), `chat-toolbar-help` (Zeilen `<dt>` und `<dd>` am Ende der Chat-Hilfe, die erklären, was das Plugin in die
  Chat-Leiste stellt) und `model-lifecycle-sections` (je Modell, das das Plugin lädt, ein Abschnitt
  `LifecycleSection` aus `@core/components/help/LifecycleSection.vue` mit `numbered`, vor den Modellen des Kerns in der
  Hilfe zum Modell-Lebenszyklus; die Hilfe nummeriert die Titel selbst). Beispiel für alle drei: Vigilantia
  (`plugins/tools/vigilantia/frontend/`).
- **Seiten:** Die Route trägt das Plugin in `meta.plugin`; Menü und `PluginGate` zeigen sie nur, solange es an ist.
  `after` nennt nur einen Eintrag des Kerns (nie den eines anderen Plugins). Ein Pfad, den schon eine Route des
  Kerns oder ein anderes Plugin belegt, ist ein Fehler, ebenso ein `plugin.ts` ohne Default-Export. Statt
  `component` darf eine Seite Unterseiten haben (`children`, je Reiter eine eigene Adresse `#/<seite>/<reiter>`) mit
  `redirect` auf die, zu der die Adresse der Seite führt. `whileOff` ist ein Teil, der bei abgeschaltetem Plugin unter
  dem Hinweis von `PluginGate` bleibt, und gehört nur dem Datenschutz: gespeicherte Daten über Menschen einsehen und
  löschen (CLAUDE.md, „Aus heißt aus“; Beispiel `VisionStored.vue` von Vigilantia).
- **Farben:** Eigene Farben bringt das Plugin als `theme.json` in seinem Ordner mit (Name → CSS-Farbe in der Form der
  Kern-Farben: `#rrggbb` oder `rgba(…)`). `GET /api/app/theme.css` gibt sie, an oder aus, als `--<plugin>-<name>` aus
  (Unterstriche als Bindestriche), neben den Kern-Farben, deren einzige Quelle `aifred/theme.py` bleibt; im Code des
  Plugins steht kein Farbwert, nur `var(--<plugin>-<name>)`. Eine kaputte Datei lässt nur die Farben dieses Plugins
  weg, mit einer Fehlerzeile im Log (`tests/test_app_shell.py`). Beispiel: die Farben der Zonen-Maske von Vigilantia
  (`--vigilantia-zone-ignore` …).
- **Hilfen:** Eine eigene Hilfe meldet das Plugin als `PluginHelp` (`@core/components/help/topics`: `title`,
  `tooltip`, `body` = die Komponente mit dem Text) und übergibt sie dem Kern-Knopf, `<HelpButton :topic="…" />`; der
  Dialog des Kerns zeigt sie, und ein Verweis darin (`inject(OPEN_HELP)`) führt auf ein Thema des Kerns weiter.
- **Filme:** Sie gehören nicht in `plugin.ts`. Ein Ordner des Plugins mit Filmen trägt auf dem Server
  `UploadFolder(…, films=True)` in seinen `upload_folders`; der Server gibt die URL-Pfade solcher Ordner mit dem
  Plugin-Überblick aus (`GET /plugins` → `film_folders`, `upload_files.film_folders`), `stores/plugins.ts` legt sie in
  `lib/filmFolders.ts` ab. Ein Film (`.mp4`) daraus, den der Text einer Sprechblase als Link oder Pfad nennt, spielt dort
  ab (`lib/markdown.ts`, der Pfad aufgelöst wie jeder Link: `..` führt nicht hinaus); ohne genannten Ordner ist kein
  Text ein Film. Einzige Ausnahme von „nur, solange das Plugin an ist“: Das gilt, wie die Ordner selbst, ob das Plugin an
  oder aus ist, denn es betrifft nur, wie ein schon geschriebener Text aussieht.
- **Texte:** Die `i18n.json` des Plugins ist die einzige Quelle. `GET /api/app/i18n/{lang}` liefert jeden Text eines
  Tool-Plugins als `<plugin>.<key>` neben den Kern-Texten; im Frontend also `t("<name>.<key>")`. Kein Kern-Schlüssel
  enthält einen Punkt (Test), daher kann kein Plugin-Text einen Kern-Text verdecken; zwischen Plugins trennt der Name.
  Einen Text, den auch Kern-Seiten nutzen (z. B. `delete_all`, `dialog_close`), liest das Plugin mit dem Kern-Schlüssel
  statt einer Kopie (Plugin → Kern ist erlaubt); Texte eines anderen Plugins nie. `tests/test_plugin_i18n.py` prüft jeden
  Schlüssel, auch die in Tabellen (`label: "<name>.…"`, `tip: …`) und zur Laufzeit gebaute (`` t(`<name>.badge_${art}`) ``
  als Präfix), bei `tCount` auch die Mehrzahl.
  Gelesen wird einmal je Sprache. Ist die Datei eines Plugins kaputt (kein JSON, eine Sprache fehlt, ein Text ist
  leer), fehlen nur die Texte dieses Plugins, mit einer Fehlerzeile im Log; `tests/test_plugin_i18n.py` findet das
  schon beim Testen.
- **Importe:** Kern-Module als `@core/…` (z. B. `@core/api/client`, `@core/i18n`), Pakete (vue, lucide-vue-next …)
  wie gewohnt; Vite (Plugin `plugin-packages`) und `tsconfig.json` (`paths`) lösen sie aus `frontend/` auf. Die Typen
  der eigenen Endpunkte kommen aus dem erzeugten Schema (`@core/api/schema`), weil der Router des Plugins in der
  API-Beschreibung steht.
- **Tests:** `*.test.ts` im Ordner `frontend/` des Plugins; `npm test` findet sie.

Beispiele: der Narrator (`plugins/tools/narrator/frontend/`, nur Steckplätze), Vigilantia
(`plugins/tools/vigilantia/frontend/`, Seite mit Reitern, Datenschutz-Teil, Hilfen, Steckplätze am Chat).

## Debug-Meldungen

Den zentralen Debug Bus verwenden. Funktioniert in allen Kontexten (Browser, Hub, Standalone):

```python
from aifred.lib.debug_bus import debug

debug("Searching...")
debug("Found 5 results")
```

Meldungen landen automatisch in:
- der Log-Datei (`data/logs/aifred_debug.log`) — im Dienst immer (nur der Dienststart legt sie neu an; ein Skript, das die lib importiert, hängt höchstens an, und mit `AIFRED_CLI_MODE` schreibt es gar nichts)
- der Debug-Konsole im Browser — wenn eine Browser-Session aktiv ist
- der Session-Datei — wenn `session_scope` aktiv ist (Hub-Pfad)

## Aktivieren / Deaktivieren

Plugins werden über den **Plugin Manager** verwaltet (Settings > Plugin Manager > Zahnrad-Symbol).

### Channel-Plugins und Tool-Plugins — unterschiedliches Schaltverhalten

**Channel-Plugins** (E-Mail, Discord) haben Schalter, die **sofort** wirken:
- Der Hauptschalter (`monitor`) aktiviert/deaktiviert den gesamten Kanal: Listener, Werkzeuge, Senden und die Ziel-Listen (Aufträge, Alarme) folgen ihm; ein Kanal hat keine `.disabled`-Markierung
- Unterschalter steuern den Hintergrund-Listener (Monitor) und Auto-Reply
- Änderungen wirken sofort, weil sie laufende Hintergrund-Worker starten/stoppen
- Der Zustand wird in AIfreds `data/settings.json` gespeichert (`channel_toggles`)

**Tool-Plugins** (Calculator, Narrator, EPIM usw.) haben Schalter, die **sofort** wirken:
- Ausschalten legt eine leere Datei `.disabled` in den Ordner des Plugins; die Registry lädt das Plugin dann nicht
- Einschalten entfernt die Markierung wieder; ein Plugin ohne Markierung ist an, ein neues braucht also nichts
- Aus heißt aus: Was nur dem Plugin gehört, stoppt mit ihm, sofort und ebenso beim Dienststart. Das Plugin nennt seine Hintergrundteile selbst: optional `background_parts() -> dict[str, BackgroundPart]` (Name → Coroutinen-Fabrik; `in_hub=True` läuft im Thread des Message Hubs, sonst auf der Schleife des Servers), optional `async on_switched_off()` (läuft, solange das Plugin noch geladen ist, z. B. Wiedergabe beenden) und `on_switched_on()`. Einzige Ausnahme, **nur für den Datenschutz**: ein Teil mit `privacy=True` läuft auch bei aus, und er darf nur gespeicherte Daten nach ihrer Aufbewahrungsfrist löschen (Beispiel: der nächtliche Aufräumlauf `vision_gc` von Vigilantia; was er sonst noch tut, das Nachbeschreiben, prüft den Schalter selbst). Eine Stelle, `lib/plugin_background.py`, gleicht die laufenden Teile an den Zustand an; Endpunkte, die nur dem Plugin gehören, meldet es als `api` (siehe „Was ein Plugin dem Kern meldet“); sie antworten bei aus mit 409, außer seinen `privacy`-Endpunkten (Einsicht und Löschen gespeicherter Daten)
- Der Code bleibt immer an seinem Platz unter `tools/` bzw. `channels/`: Die Markierung ist gitignoriert und gilt nur auf diesem Rechner, die Tests des Plugins laufen auch, wenn es abgeschaltet ist
- Die Module bleiben beim Umschalten geladen (die Registry vergisst nur ihre Listen der Plugins): Was das Plugin am Laufen hat (Wiedergabe, Beobachtung, ein Arbeitsprozess auf einer Karte, eine Kamera-Anmeldung), beendet es selbst in `on_switched_off`, sonst läuft es weiter. Neuer Code eines Plugins wirkt erst nach einem Neustart des Servers. Beispiel: Vigilantia entwaffnet das Auge, beendet jede Beobachtung, hält einen laufenden Beschreibungslauf an, meldet die Kameras ab und beendet den Gesichts-Arbeitsprozess (auch auf der CPU; derselbe Weg wie die GPU-Freigabe)

### Unterschalter von Kanälen

Kanäle mit `always_reply = False` (z. B. E-Mail) zeigen zusätzliche Unterschalter:
- **Monitor**: Hintergrund-Listener starten/stoppen (IMAP IDLE usw.)
- **Auto-Reply**: LLM-Antworten automatisch über den Kanal zurücksenden

Kanäle mit `always_reply = True` (z. B. Discord) zeigen nur den Hauptschalter.

## Dateistruktur

```
aifred/
├── lib/
│   ├── plugin_base.py         # Interfaces (BaseChannel, ToolPlugin, PluginContext, CredentialField)
│   │                          # + Helfer (load_tool_description, load_plugin_instructions, Plugin-i18n/-Settings)
│   ├── plugin_registry.py     # Discovery, Aktivieren/Deaktivieren, Auflisten
│   ├── security.py            # Tier-Konstanten, Filter, Sanitizing, Audit
│   ├── credential_broker.py   # Zentrale Credential-Verwaltung
│   ├── debug_bus.py           # debug(), session_scope, flush
│   ├── function_calling.py    # Klassen Tool, ToolKit
│   ├── markdown_render.py     # md_to_html, md_to_plain (Ausgangsformatierung)
│   └── i18n/                  # Zentrale UI-Übersetzungen (de.json, en.json, __init__.py) — nicht für Plugin-Texte
└── plugins/
    ├── channels/              # jeder Kanal: __init__.py, i18n.json, settings.json, prompts/tools/, prompts/<lang>/context/
    │   ├── ai_connect_channel/ # AI-Connect-Teilnehmer (ai_connect_peer_send, _list, _history; client.py)
    │   ├── discord_channel/   # Discord-Bot (+ discord_send)
    │   ├── email_channel/     # IMAP IDLE + SMTP (+ E-Mail-Tools; client.py, config.py, tools.py)
    │   ├── freeecho2_channel/ # FreeEcho.2-Lautsprecher über WebSocket (+ freeecho2_announce)
    │   ├── portal_channel/    # Haustür-Kamera: Sprechen über den Rückkanal ihres RTSP-Servers (backchannel.py)
    │   └── telegram_channel/  # Telegram-Bot (+ telegram_send)
    └── tools/                 # jedes Tool: __init__.py, i18n.json, prompts/ (settings.json bei Bedarf)
        ├── audio_player/      # Lokale Audiodateien und Internet-Streams (Senken, Index, Positionen, api.py, frontend/)
        ├── bible/             # Bibelstellen nachschlagen und durchsuchen
        ├── calculator/        # calculate, calculate_date, convert_units
        ├── epim/              # EPIM-Termine, -Kontakte, -Notizen, -Aufgaben (db.py, tools.py, firebird.py)
        ├── google_suite/      # Google Calendar, Contacts, Tasks, Drive (Unterpaket pro Dienst)
        ├── judaica/           # Jüdischen Quellenkorpus nachschlagen und durchsuchen
        ├── mcp_client/        # Externe MCP-Server als Werkzeuge (servers.json im Plugin-Ordner)
        ├── narrator/          # Liest Textdateien in eine Audiodatei ein
        ├── nextcloud/         # Nextcloud: Termine, Aufgaben, Kontakte, Notizen, Dateien (dav.py, tools.py, file_tools.py)
        ├── part_check/        # measure_part (STEP/STL-Druckteile; measure_worker.py läuft in einem Kindprozess)
        ├── printer/           # print_file, printer_status (CUPS)
        ├── research/          # web_search, web_fetch; die Pipeline (pipeline.py, Suche, Ranking, Scraper, config.py, prompts/<lang>/notes/)
        ├── sandbox/           # execute_code, render_html (execution.py: bubblewrap, browser_render.py, config.py)
        ├── subagent/          # delegate_task, run_task_plan (der Lauf selbst ist Kern: lib/task_run.py)
        ├── system_monitor/    # system_status (CPU, RAM, VRAM, Platten, …)
        ├── translator/        # DeepL translate, translate_file
        └── vigilantia/        # Kameras: Snapshots, Szenenbeschreibungen, Watches (api/, config.py, frame_sources/, vision_filters/, prompts/<lang>/camera/)
```
