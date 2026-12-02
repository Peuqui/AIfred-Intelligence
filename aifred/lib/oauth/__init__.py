"""OAuth broker — generic OAuth 2.0 token management.

A plugin that signs in through OAuth brings its provider (``OAuthProvider``) and reports it as ``oauth_provider``;
it calls ``oauth_broker.get_token(provider)`` to obtain a valid (auto-refreshed) access token. The broker knows no
provider of its own.
"""

from .broker import OAuthBroker, OAuthProvider, TokenSet, oauth_broker

__all__ = ["OAuthBroker", "OAuthProvider", "TokenSet", "oauth_broker"]
