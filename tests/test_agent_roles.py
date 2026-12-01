"""Only the roles agent and system (agent_config.VALID_ROLES). Who critiques and judges is a seat of the session since
08.11.2026, not a property of the agent, so the roles of the Reflex time (main, critic, judge, custom) are refused."""

from __future__ import annotations

import pytest

from aifred.lib import agent_config
from aifred.lib.user_error import Invalid


def _entry(role: str) -> dict:
    return {"display_name": role.title(), "emoji": "🙂", "description": "", "role": role, "color": "#7d8590"}


def test_an_old_role_is_refused_and_named() -> None:
    with pytest.raises(Invalid) as refused:
        agent_config.config_from_raw(_entry("critic"))
    assert refused.value.key == "agent_role_unknown"
    assert "Critic" in refused.value.message("de") and "critic" in refused.value.message("de")
