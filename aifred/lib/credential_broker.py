"""Credential Broker — single source of truth for all secrets.

Credentials are read exclusively through this broker. No plugin or
library should access os.environ or config.py for passwords, tokens,
or API keys directly.

The broker:
- Reads credentials from os.environ (populated from .env at startup)
- Logs every credential access in the audit system
- Never exposes credential values in str(), repr(), logs, or errors
- Provides a clean API: broker.get("cloud_claude", "api_key")
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)


class CredentialBroker:
    """Central credential manager. Singleton via module-level `broker` instance."""

    def get(self, service: str, key: str) -> str:
        """Get a credential value. Returns empty string if not set.

        Args:
            service: Service name (e.g. "cloud_claude")
            key: Credential key (e.g. "api_key", "bot_token")

        Returns:
            The credential value, or empty string if not configured.
        """
        env_key = self._resolve_env_key(service, key)
        value = os.environ.get(env_key, "")
        if value:
            logger.debug("Credential accessed: %s/%s", service, key)
        return value

    def is_set(self, service: str, key: str) -> bool:
        """Check if a credential is configured (non-empty)."""
        return bool(self.get(service, key))

    def set_runtime(self, service: str, key: str, value: str) -> None:
        """Set a credential at runtime (e.g. from Settings UI).

        Updates os.environ so the credential is available to the broker.
        Does NOT write to .env (that's the Settings UI's job).
        """
        env_key = self._resolve_env_key(service, key)
        os.environ[env_key] = value
        logger.debug("Credential updated: %s/%s", service, key)

    def persist(self, service: str, key: str, value: str) -> None:
        """Keep a credential in AIfred's .env and make it available at once (``set_runtime``)."""
        from dotenv import set_key

        from .config import PROJECT_ROOT

        set_key(str(PROJECT_ROOT / ".env"), self._resolve_env_key(service, key), value)
        self.set_runtime(service, key, value)

    def forget(self, service: str, key: str) -> None:
        """Take a credential out of AIfred's .env and out of the running process."""
        from dotenv import unset_key

        from .config import PROJECT_ROOT

        env_key = self._resolve_env_key(service, key)
        env_file = PROJECT_ROOT / ".env"
        if env_file.exists():
            unset_key(str(env_file), env_key)
        os.environ.pop(env_key, None)
        logger.debug("Credential removed: %s/%s", service, key)

    def get_env_key(self, service: str, key: str) -> str:
        """Get the environment variable name for a credential. Public API."""
        return self._resolve_env_key(service, key)

    def _resolve_env_key(self, service: str, key: str) -> str:
        """Map (service, key) to environment variable name."""
        return _CREDENTIAL_MAP.get((service, key), f"{service.upper()}_{key.upper()}")


# Exceptions to the convention ``<SERVICE>_<KEY>`` (see _resolve_env_key): (service, key) -> env var name.
# Everything that follows the convention needs no entry here.
_CREDENTIAL_MAP: dict[tuple[str, str], str] = {
    # Cloud API providers
    ("cloud_claude", "api_key"): "ANTHROPIC_API_KEY",
    ("cloud_qwen", "api_key"): "DASHSCOPE_API_KEY",
    ("cloud_deepseek", "api_key"): "DEEPSEEK_API_KEY",
    ("cloud_kimi", "api_key"): "MOONSHOT_API_KEY",
    # Web session secret (signs username/auto-login cookies). Optional —
    # falls back to a persisted random secret if unset (see lib/auth.py).
    ("auth", "session_secret"): "AIFRED_SESSION_SECRET",
}


# Singleton
broker = CredentialBroker()
