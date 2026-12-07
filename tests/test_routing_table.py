"""The routes of one channel (``RoutingTable.routes_of_channel``): a channel that goes over its own conversations
(the visits' retention, the portal) asks the table instead of reading its database."""

from pathlib import Path

from aifred.lib.routing_table import RoutingTable


def test_routes_of_channel_lists_only_the_channel_it_is_asked_about(tmp_path: Path) -> None:
    table = RoutingTable(tmp_path / "routing.db")
    table.set_route("portal", "Portal#1f2a3b", "s1")
    table.set_route("portal", "Portal", "s2")
    table.set_route("email", "a@b.c", "s3")
    routes = table.routes_of_channel("portal")
    assert sorted(route.channel_id for route in routes) == ["Portal", "Portal#1f2a3b"]
    assert sorted(route.session_id for route in routes) == ["s1", "s2"]
    assert table.routes_of_channel("telegram") == []
