# OAuth Broker

> **English version:** [oauth.md](../../../en/guides/plugins/oauth.md)

**Datei:** `aifred/lib/oauth/broker.py`

Generischer OAuth-2.0-Broker des Kerns für jedes Plugin, das sich über OAuth anmeldet. Verwaltet die Token-Speicherung (Fernet-verschlüsselt), den CSRF-Schutz über den State-Parameter und den automatischen Token-Refresh 60 Sekunden vor Ablauf. Einen Anbieter (Provider) kennt er nicht: Den bringt das Plugin mit (seit Paket 8a, 02.12.2026; vorher lag der Google-Anbieter im Kern).

## Architektur

| Datei | Aufgabe |
|-------|---------|
| `aifred/lib/oauth/broker.py` | Generischer Broker: `OAuthProvider` (Schnittstelle), Token-Storage, Auto-Refresh, State der laufenden Anmeldung |
| `<plugin>/oauth.py` (Beispiel: `aifred/plugins/tools/google_suite/oauth.py`) | Der Anbieter des Plugins |
| `data/oauth_tokens.json` | Verschlüsselte Token-Datei (ein Eintrag pro Anbieter, Schlüssel `OAuthProvider.name`) |
| `data/oauth_encryption_key.bin` | Fernet-Key — auto-generiert beim ersten Start, Rechte 0o600 |

**Token-Sicherheit:** Jeder Provider-Token wird individuell Fernet-verschlüsselt. Die JSON-Datei zeigt die Struktur (Provider-Namen als Keys), aber alle Werte sind ohne den Key unlesbar.

**CSRF-Schutz:** State-Token mit 10-Minuten-TTL. Zum State merkt sich der Broker den Anbieter und die `redirect_uri`, mit der die Anmeldung begann; nach Ablauf, bei unbekanntem State oder einem Callback-Pfad eines anderen Anbieters wird der Callback abgelehnt.

**Auto-Refresh:** `get_token(provider)` prüft den Ablaufzeitpunkt und erneuert den Token transparent, falls er in weniger als 60 Sekunden abläuft. Lehnt der Anbieter den Refresh-Token ab (400/401), meldet `OAuthGrantRevoked`, dass nur neues Verbinden hilft; Token und Plugin bleiben, wie sie sind.

## Was ein Plugin meldet

| Hook | Typ | Bedeutung |
|------|-----|-----------|
| `oauth_provider` | `OAuthProvider` | Der Anbieter: `name` (Schlüssel der Tokens und Pfad des Callbacks), `label` (wie die Oberfläche ihn nennt: „Mit {label} verbinden“), `has_client()` (die Client-ID ist gesetzt; ohne sie gibt es keine Anmeldeseite, ein fehlendes Secret zeigt sich erst beim Tausch des Codes), `get_auth_url`, `exchange_code`, `refresh` |
| `aggregated_scopes()` | `list[str]` | Die Berechtigungen, die eine Anmeldung anfordert (z. B. die der eingeschalteten Dienste) |
| `oauth_grant_current(granted)` | `bool` | Ob die erteilten Berechtigungen für die aktuellen Einstellungen reichen; fehlt der Hook, genügt jede Verbindung |

Ein Plugin mit `oauth_provider` bekommt im Einstellungsfenster den Knopf zum Verbinden und Trennen (`plugin_admin.form`, `oauth_link`, `oauth_disconnect`). Seine Werkzeuge holen den Token mit `oauth_broker.get_token(<sein Anbieter>)`.

## API Endpoints

| Endpoint | Method | Beschreibung |
|----------|--------|-------------|
| `/api/plugins/{name}/oauth-link?origin=…` | GET | Anmeldeseite des Anbieters für das Plugin (`{url}`), zurück an `<origin>/api/oauth/<anbieter>/callback`; leer ohne Client-ID |
| `/api/oauth/{provider}/callback` | GET | OAuth-Callback — ruft der Anbieter nach der Anmeldung auf (ohne Login-Cookie erreichbar) |
| `/api/plugins/{name}/oauth` | DELETE | Token löschen / Verbindung trennen |

Ob ein Plugin verbunden ist und ob ihm Rechte fehlen, steht in `GET /api/plugins/{name}/form` (`connected`, `rights_missing`) und in der Werkzeugliste (`needs_connection`).

**Hinweis:** Manche Anbieter (z. B. Google) stellen einen Refresh-Token nur einmal aus. Alle benötigten Scopes müssen bei der Anmeldung angefordert werden (`aggregated_scopes`); ein nachträglich eingeschalteter Dienst braucht eine neue Anmeldung.

## Neuen Anbieter in einem Plugin

1. Im Plugin-Ordner eine Datei anlegen, z. B. `oauth.py`, und eine Klasse von `OAuthProvider` ableiten:
   ```python
   from ....lib.oauth.broker import OAuthProvider, TokenSet

   class MyProvider(OAuthProvider):
       name = "myprovider"
       label = "My Provider"

       def has_client(self) -> bool: ...
       def get_auth_url(self, scopes: list[str], redirect_uri: str, state: str) -> str: ...
       async def exchange_code(self, code: str, redirect_uri: str) -> TokenSet: ...
       async def refresh(self, token_set: TokenSet) -> TokenSet: ...

   MY_PROVIDER = MyProvider()
   ```
2. Im Plugin melden: `oauth_provider: ClassVar[OAuthProvider] = MY_PROVIDER`, dazu `aggregated_scopes()` und bei Bedarf `oauth_grant_current()`.
3. Den Callback `<Adresse von AIfred>/api/oauth/myprovider/callback` beim Anbieter eintragen. Weitere Endpunkte braucht es nicht.

Beispiel: das Plugin [Google Suite](google-suite.md).
