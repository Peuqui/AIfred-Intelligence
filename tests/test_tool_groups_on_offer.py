"""The tools an agent can be granted (plugin_registry.tool_groups_on_offer): memory first, the core's groups (image
describer, document tools, Horarium; core_tool_groups), one group per plugin, the channels together at the end."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from aifred.lib import plugin_registry
from aifred.lib.plugin_base import BaseChannel, PluginContext

CTX = PluginContext(agent_id="hal", lang="de", session_id="", llm_history=[])


def _tools(*names: str) -> list[SimpleNamespace]:
    return [SimpleNamespace(name=name, tier=2) for name in names]


def _plugin(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


@pytest.fixture
def plugins(monkeypatch: pytest.MonkeyPatch) -> list:
    found: list = []
    monkeypatch.setattr(plugin_registry, "collect_plugin_tools", lambda ctx: list(found))
    monkeypatch.setattr(plugin_registry, "plugin_display_name", lambda plugin, lang: f"{plugin.name} {lang}")
    return found


def test_memory_first_one_group_per_plugin_channels_together_at_the_end(plugins: list) -> None:
    channel = Mock(spec=BaseChannel)
    plugins.extend([(channel, _tools("mail_send")), (_plugin("Nextcloud"), _tools("a", "b")), (channel, _tools("chat_send"))])
    groups = plugin_registry.tool_groups_on_offer(CTX)
    assert [group["name_de"] for group in groups] == ["Memory", "Bilder", "Scriptorium", "Horarium", "Nextcloud de", "Channels"]
    assert groups[4] == {"name_de": "Nextcloud de", "name_en": "Nextcloud en", "names": ["a", "b"],
                         "tools": [{"name": "a", "tier": 2}, {"name": "b", "tier": 2}]}
    assert groups[5]["names"] == ["mail_send", "chat_send"]


def test_the_cores_image_describer_is_on_offer_with_every_plugin_off(plugins: list) -> None:
    """Pictures of a conversation are described by the core (5c-2c): no plugin offers anything, the group is there."""
    from aifred.lib.security import TIER_READONLY

    groups = plugin_registry.tool_groups_on_offer(CTX)
    assert groups[1] == {"name_de": "Bilder", "name_en": "Pictures", "names": ["describe_image"],
                         "tools": [{"name": "describe_image", "tier": TIER_READONLY}]}


def test_the_cores_document_tools_are_on_offer_with_every_plugin_off(plugins: list) -> None:
    """Files are core since 01.12.2026 (Peuqui): the group is there without any plugin, with each tool's own tier."""
    from aifred.lib.security import TIER_READONLY, TIER_WRITE_DATA, TIER_WRITE_SYSTEM

    groups = plugin_registry.tool_groups_on_offer(CTX)
    assert (groups[2]["name_de"], groups[2]["name_en"]) == ("Scriptorium", "Scriptorium")
    tiers = {tool["name"]: tool["tier"] for tool in groups[2]["tools"]}
    assert tiers == {
        "list_files": TIER_READONLY, "read_file": TIER_READONLY, "search_in_file": TIER_READONLY,
        "search_documents": TIER_READONLY, "list_indexed": TIER_READONLY, "list_orphaned": TIER_READONLY,
        "chromadb_stats": TIER_READONLY, "write_file": TIER_WRITE_DATA, "patch_file": TIER_WRITE_DATA,
        "create_folder": TIER_WRITE_DATA, "delete_file": TIER_WRITE_DATA, "delete_folder": TIER_WRITE_DATA,
        "copy_file": TIER_WRITE_DATA, "move_file": TIER_WRITE_DATA, "rename": TIER_WRITE_DATA,
        "index_document": TIER_WRITE_DATA, "chromadb_clear": TIER_WRITE_SYSTEM, "set_entry_file": TIER_WRITE_DATA,
    }


def test_the_document_tools_are_not_on_offer_to_a_stranger(plugins: list) -> None:
    """The documents folder is the owner's (security.in_owner_context): a webhook's context offers no group of it."""
    groups = plugin_registry.tool_groups_on_offer(PluginContext(agent_id="hal", lang="de", session_id="", source="webhook"))
    assert [group["name_de"] for group in groups] == ["Memory", "Bilder", "Horarium"]


def test_the_horarium_is_on_offer_with_every_plugin_off(plugins: list) -> None:
    """The Horarium's chat tools are core since Paket 7 (before, the plugin horarium): the group is there without any
    plugin, after the document tools, with the tiers the plugin gave them."""
    from aifred.lib.security import TIER_READONLY, TIER_WRITE_DATA

    groups = plugin_registry.tool_groups_on_offer(CTX)
    assert (groups[3]["name_de"], groups[3]["name_en"]) == ("Horarium", "Horarium")
    assert groups[3]["tools"] == [
        {"name": "horarium_create", "tier": TIER_WRITE_DATA}, {"name": "horarium_list", "tier": TIER_READONLY},
        {"name": "horarium_update", "tier": TIER_WRITE_DATA}, {"name": "horarium_delete", "tier": TIER_WRITE_DATA},
    ]
