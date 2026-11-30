"""Tests for aifred.lib.credential_broker — centralized secret management."""

import os
from unittest.mock import patch

import pytest

from aifred.lib.credential_broker import _CREDENTIAL_MAP, CredentialBroker, broker


class TestCredentialBroker:
    def setup_method(self):
        self.broker = CredentialBroker()

    def test_get_returns_env_value(self):
        with patch.dict(os.environ, {"EMAIL_PASSWORD": "secret123"}):
            assert self.broker.get("email", "password") == "secret123"

    def test_get_returns_empty_when_not_set(self):
        with patch.dict(os.environ, {}, clear=True):
            # Ensure the key is not set
            os.environ.pop("EMAIL_PASSWORD", None)
            assert self.broker.get("email", "password") == ""

    def test_is_set_true(self):
        with patch.dict(os.environ, {"DISCORD_BOT_TOKEN": "xoxb-123"}):
            assert self.broker.is_set("discord", "bot_token") is True

    def test_is_set_false(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("DISCORD_BOT_TOKEN", None)
            assert self.broker.is_set("discord", "bot_token") is False

    def test_set_runtime(self):
        self.broker.set_runtime("email", "password", "new_secret")
        assert os.environ.get("EMAIL_PASSWORD") == "new_secret"
        # Cleanup
        os.environ.pop("EMAIL_PASSWORD", None)

    def test_get_env_key(self):
        assert self.broker.get_env_key("email", "password") == "EMAIL_PASSWORD"
        assert self.broker.get_env_key("discord", "bot_token") == "DISCORD_BOT_TOKEN"
        assert self.broker.get_env_key("cloud_claude", "api_key") == "ANTHROPIC_API_KEY"

    def test_unknown_service_falls_back_to_convention(self):
        """Unknown (service, key) pairs use SERVICE_KEY as env var name."""
        key = self.broker.get_env_key("telegram", "bot_token")
        assert key == "TELEGRAM_BOT_TOKEN"

    def test_singleton_is_broker_instance(self):
        assert isinstance(broker, CredentialBroker)


CONVENTION_ENV_NAMES = {
    ("email", "imap_host"): "EMAIL_IMAP_HOST",
    ("email", "imap_port"): "EMAIL_IMAP_PORT",
    ("email", "smtp_host"): "EMAIL_SMTP_HOST",
    ("email", "smtp_port"): "EMAIL_SMTP_PORT",
    ("email", "user"): "EMAIL_USER",
    ("email", "password"): "EMAIL_PASSWORD",
    ("email", "from"): "EMAIL_FROM",
    ("email", "enabled"): "EMAIL_ENABLED",
    ("email", "allowed_senders"): "EMAIL_ALLOWED_SENDERS",
    ("email_readonly", "imap_host"): "EMAIL_READONLY_IMAP_HOST",
    ("email_readonly", "imap_port"): "EMAIL_READONLY_IMAP_PORT",
    ("email_readonly", "user"): "EMAIL_READONLY_USER",
    ("email_readonly", "password"): "EMAIL_READONLY_PASSWORD",
    ("discord", "bot_token"): "DISCORD_BOT_TOKEN",
    ("discord", "channel_ids"): "DISCORD_CHANNEL_IDS",
    ("discord", "allowed_users"): "DISCORD_ALLOWED_USERS",
    ("discord", "enabled"): "DISCORD_ENABLED",
    ("telegram", "bot_token"): "TELEGRAM_BOT_TOKEN",
    ("telegram", "allowed_users"): "TELEGRAM_ALLOWED_USERS",
    ("telegram", "enabled"): "TELEGRAM_ENABLED",
    ("ai_connect", "bridge_host"): "AI_CONNECT_BRIDGE_HOST",
    ("ai_connect", "bridge_port"): "AI_CONNECT_BRIDGE_PORT",
    ("ai_connect", "bridge_token"): "AI_CONNECT_BRIDGE_TOKEN",
    ("ai_connect", "peer_name"): "AI_CONNECT_PEER_NAME",
    ("ai_connect", "allowed_peers"): "AI_CONNECT_ALLOWED_PEERS",
    ("ai_connect", "reply_limit"): "AI_CONNECT_REPLY_LIMIT",
    ("ai_connect", "reply_window_minutes"): "AI_CONNECT_REPLY_WINDOW_MINUTES",
    ("ai_connect", "enabled"): "AI_CONNECT_ENABLED",
    ("inject", "api_token"): "INJECT_API_TOKEN",
    ("webhook", "api_token"): "WEBHOOK_API_TOKEN",
    ("announce", "api_token"): "ANNOUNCE_API_TOKEN",
    ("tts_control", "api_token"): "TTS_CONTROL_API_TOKEN",
    ("gpu_release", "api_token"): "GPU_RELEASE_API_TOKEN",
    ("deepl", "api_key"): "DEEPL_API_KEY",
    ("google", "client_id"): "GOOGLE_CLIENT_ID",
    ("google", "client_secret"): "GOOGLE_CLIENT_SECRET",
}


class TestCredentialMap:
    @pytest.mark.parametrize(("service_key", "env_name"), CONVENTION_ENV_NAMES.items())
    def test_convention_env_names(self, service_key, env_name):
        """Services without a map entry get SERVICE_KEY as env var name."""
        assert service_key not in _CREDENTIAL_MAP
        assert broker.get_env_key(*service_key) == env_name

    def test_map_holds_only_exceptions_to_the_convention(self):
        for (service, key), env_var in _CREDENTIAL_MAP.items():
            assert env_var != f"{service.upper()}_{key.upper()}", f"({service}, {key}) follows the convention: entry is dead"

    def test_session_secret_mapped(self):
        assert broker.get_env_key("auth", "session_secret") == "AIFRED_SESSION_SECRET"

    def test_cloud_providers_mapped(self):
        assert ("cloud_claude", "api_key") in _CREDENTIAL_MAP
        assert ("cloud_qwen", "api_key") in _CREDENTIAL_MAP
        assert ("cloud_deepseek", "api_key") in _CREDENTIAL_MAP
        assert ("cloud_kimi", "api_key") in _CREDENTIAL_MAP

    def test_map_values_are_env_var_names(self):
        """All mapped values should look like environment variable names."""
        for env_var in _CREDENTIAL_MAP.values():
            assert env_var == env_var.upper(), f"Env var {env_var} should be uppercase"
            assert " " not in env_var, f"Env var {env_var} should not contain spaces"
