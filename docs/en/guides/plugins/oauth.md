# OAuth Broker

> **Deutsche Version:** [oauth.md](../../../de/guides/plugins/oauth.md)

**File:** `aifred/lib/oauth/broker.py`

The core's generic OAuth 2.0 broker for every plugin that signs in through OAuth. Handles token storage (Fernet-encrypted), CSRF protection via the state parameter, and automatic token refresh 60 seconds before expiry. It knows no provider of its own: the plugin brings it (since Paket 8a, 02.12.2026; before, the Google provider lived in the core).

## Architecture

| File | Purpose |
|------|---------|
| `aifred/lib/oauth/broker.py` | Generic broker: `OAuthProvider` (the interface), token storage, auto-refresh, the state of a pending sign-in |
| `<plugin>/oauth.py` (example: `aifred/plugins/tools/google_suite/oauth.py`) | The plugin's provider |
| `data/oauth_tokens.json` | Encrypted token file (one entry per provider, keyed by `OAuthProvider.name`) |
| `data/oauth_encryption_key.bin` | Fernet key — auto-generated on first start, permissions 0o600 |

**Token security:** Each provider token is individually Fernet-encrypted. The JSON file shows the structure (provider names as keys), but all values are unreadable without the key.

**CSRF protection:** State token with a 10-minute TTL. With the state the broker keeps the provider and the `redirect_uri` the sign-in started with; an expired or unknown state, or a callback path of another provider, is rejected.

**Auto-refresh:** `get_token(provider)` checks the expiry time and transparently refreshes the token if it expires in less than 60 seconds. When the provider rejects the refresh token (400/401), `OAuthGrantRevoked` reports that only reconnecting helps; the tokens and the plugin stay as they are.

## What a plugin reports

| Hook | Type | Meaning |
|------|------|---------|
| `oauth_provider` | `OAuthProvider` | The provider: `name` (key of its tokens and path of its callback), `label` (how the UI names it: "Connect to {label}"), `has_client()` (the client ID is set; without it there is no sign-in page, a missing secret shows only at the code exchange), `get_auth_url`, `exchange_code`, `refresh` |
| `aggregated_scopes()` | `list[str]` | The permissions a sign-in requests (e.g. those of the services switched on) |
| `oauth_grant_current(granted)` | `bool` | Whether the granted permissions suffice for the current settings; without the hook any connection does |

A plugin with `oauth_provider` gets the connect and disconnect button in its settings window (`plugin_admin.form`, `oauth_link`, `oauth_disconnect`). Its tools get the token with `oauth_broker.get_token(<its provider>)`.

## API endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/plugins/{name}/oauth-link?origin=…` | GET | The provider's sign-in page for the plugin (`{url}`), back to `<origin>/api/oauth/<provider>/callback`; empty without a client ID |
| `/api/oauth/{provider}/callback` | GET | OAuth callback — called by the provider after the sign-in (reachable without the login cookie) |
| `/api/plugins/{name}/oauth` | DELETE | Delete tokens / disconnect |

Whether a plugin is connected and whether it lacks rights is in `GET /api/plugins/{name}/form` (`connected`, `rights_missing`) and in the tool list (`needs_connection`).

**Note:** Some providers (e.g. Google) issue a refresh token only once. Every scope needed must be requested at the sign-in (`aggregated_scopes`); a service switched on later needs a new sign-in.

## A new provider in a plugin

1. Create a file in the plugin's folder, e.g. `oauth.py`, and derive a class from `OAuthProvider`:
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
2. Report it in the plugin: `oauth_provider: ClassVar[OAuthProvider] = MY_PROVIDER`, plus `aggregated_scopes()` and, if needed, `oauth_grant_current()`.
3. Register the callback `<address of AIfred>/api/oauth/myprovider/callback` with the provider. No further endpoints are needed.

Example: the [Google Suite](google-suite.md) plugin.
