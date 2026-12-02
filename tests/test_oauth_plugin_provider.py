"""The OAuth provider belongs to its plugin (Paket 8a, 02.12.2026): the plugin reports the provider object as
``oauth_provider`` and the core's broker takes it from there; the broker knows no provider of its own (before, the core
registered Google itself in ``lib/oauth/__init__.py``). The sign-in runs over the plugin's endpoints only
(``/plugins/{name}/oauth-link``, ``/plugins/{name}/oauth``) and the provider's callback."""

from __future__ import annotations

import asyncio
import urllib.parse

import pytest

from aifred.lib import oauth
from aifred.lib.oauth import broker as broker_module
from aifred.lib.oauth.broker import OAuthBroker, OAuthProvider, TokenSet
from aifred.plugins.tools.google_suite import plugin as google_plugin
from aifred.plugins.tools.google_suite.oauth import GOOGLE


def test_the_core_brings_no_provider() -> None:
    assert not hasattr(OAuthBroker(), "register")
    assert {name for name in oauth.__all__} == {"OAuthBroker", "OAuthProvider", "TokenSet", "oauth_broker"}


def test_the_plugin_reports_its_provider() -> None:
    provider = google_plugin.oauth_provider
    assert isinstance(provider, OAuthProvider)
    assert (provider.name, provider.label) == ("google", "Google")


class _Provider(OAuthProvider):
    name = "acme"
    label = "Acme"

    def has_client(self) -> bool:
        return True

    def get_auth_url(self, scopes: list[str], redirect_uri: str, state: str) -> str:
        return "https://acme.example/auth?" + urllib.parse.urlencode({"state": state, "redirect_uri": redirect_uri})

    async def exchange_code(self, code: str, redirect_uri: str) -> TokenSet:
        return TokenSet(f"token-{code}", "refresh", 4102444800.0, ["read"])

    async def refresh(self, token_set: TokenSet) -> TokenSet:
        raise NotImplementedError


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(broker_module, "_KEY_FILE", tmp_path / "key.bin")
    monkeypatch.setattr(broker_module, "_TOKENS_FILE", tmp_path / "tokens.json")


def test_the_callback_finds_the_provider_by_its_state(storage) -> None:
    """The broker keeps the provider the sign-in was started with; nothing is looked up by name."""
    broker = OAuthBroker()
    provider = _Provider()
    url = broker.get_auth_url(provider, ["read"], "https://aifred.example/api/oauth/acme/callback")
    state = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["state"][0]
    assert asyncio.run(broker.handle_callback(state, "c0de", expected_provider="acme")) is provider
    assert broker.is_connected("acme") and broker.granted_scopes("acme") == ["read"]
    assert asyncio.run(broker.get_token(provider)) == "token-c0de"


def test_a_callback_for_another_provider_is_refused(storage) -> None:
    broker = OAuthBroker()
    url = broker.get_auth_url(_Provider(), [], "https://aifred.example/api/oauth/acme/callback")
    state = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["state"][0]
    with pytest.raises(ValueError, match="mismatch"):
        asyncio.run(broker.handle_callback(state, "c0de", expected_provider="other"))


def test_the_sign_in_link_comes_from_the_plugins_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import plugin_admin

    monkeypatch.setattr(plugin_admin, "_plugin", lambda name: (google_plugin, [], False))
    monkeypatch.setattr(GOOGLE, "has_client", lambda: False)
    assert plugin_admin.oauth_link("google_suite", "https://aifred.example") == ""
    monkeypatch.setattr(GOOGLE, "has_client", lambda: True)
    monkeypatch.setattr("aifred.lib.credential_broker.broker.get", lambda service, key: "client-id")
    link = urllib.parse.urlparse(plugin_admin.oauth_link("google_suite", "https://aifred.example/"))
    query = urllib.parse.parse_qs(link.query)
    assert link.netloc == "accounts.google.com"
    assert query["redirect_uri"] == ["https://aifred.example/api/oauth/google/callback"]


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/api/oauth/google/status"),
    ("GET", "/api/oauth/google/auth-url?redirect_uri=x"),
    ("DELETE", "/api/oauth/google"),
])
def test_the_doubled_oauth_endpoints_are_gone(method: str, path: str) -> None:
    """The settings form signs in and out over /plugins/{name}/oauth-link and /plugins/{name}/oauth; the routes by
    provider did the same a second time."""
    from starlette.testclient import TestClient

    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username
    from aifred.server import create_app

    with TestClient(create_app([])) as client:
        client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        assert client.request(method, path).status_code in (404, 405)
