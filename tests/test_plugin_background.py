"""Off means off (14.11.2026): what runs in the background runs exactly while the plugin it belongs to is on.

``plugin_background.sync_background_parts`` is the one place that starts and stops it, at the server's start and after
every switch. Stand-ins for the plugins, the channels and the hub; the settings in a temporary file.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from aifred.lib import plugin_admin, plugin_background, plugin_registry, settings
from aifred.lib.plugin_base import BackgroundPart


class _Hub:
    def __init__(self) -> None:
        self.workers: set[str] = set()
        self.started = 0

    def registered(self) -> set[str]:
        return set(self.workers)

    def register(self, name: str, _factory: Any) -> None:
        self.workers.add(name)

    def unregister(self, name: str) -> None:
        self.workers.discard(name)

    async def start_all(self) -> None:
        self.started += 1


async def _forever() -> None:
    await asyncio.Event().wait()


class _Plugin:
    def __init__(self, name: str) -> None:
        self.name = name
        self.calls: list[str] = []

    def background_parts(self) -> dict[str, BackgroundPart]:
        return {f"{self.name}_hub": BackgroundPart(_forever, in_hub=True), f"{self.name}_loop": BackgroundPart(_forever)}

    async def on_switched_off(self) -> None:
        self.calls.append("off")

    def on_switched_on(self) -> None:
        self.calls.append("on")


class _Channel:
    def __init__(self, name: str, always_reply: bool = False) -> None:
        self.name = name
        self.always_reply = always_reply

    def is_configured(self) -> bool:
        return True

    def background_parts(self) -> dict[str, BackgroundPart]:
        return {}                                   # nothing besides the listener (BaseChannel's default)

    async def on_switched_off(self) -> None:
        return None                                 # the hook of the main switch (BaseChannel's default)

    async def listener_loop(self) -> None:
        await _forever()


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(json.dumps({}))
    monkeypatch.setattr(settings, "SETTINGS_FILE", settings_file)
    hub = _Hub()
    plugin = _Plugin("alpha")
    state: dict[str, Any] = {"hub": hub, "plugin": plugin, "on": {"alpha"}, "channels": {"mail": _Channel("mail"), "chat": _Channel("chat", True)}}
    monkeypatch.setattr(plugin_background, "message_hub", hub)
    monkeypatch.setattr(plugin_background, "discover_tools", lambda: [plugin] if "alpha" in state["on"] else [])
    monkeypatch.setattr(plugin_background, "tool_plugins_on_or_off", lambda: [plugin])
    monkeypatch.setattr(plugin_background, "all_channels", lambda: dict(state["channels"]))
    monkeypatch.setattr(plugin_background, "_server_tasks", {})
    # The core's own parts (the Horarium's loop) run always; test_scheduler_paused has them.
    monkeypatch.setattr(plugin_background, "_core_parts", dict)
    # The switches of plugin_admin without the real plugin folders.
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: state["channels"].get(name))
    monkeypatch.setattr(plugin_registry, "list_all_plugins", lambda: [{"name": "alpha", "type": "tool"}])
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: name in state["on"])
    monkeypatch.setattr(plugin_registry, "get_tool_plugin", lambda name: plugin if name in state["on"] else None)
    monkeypatch.setattr(plugin_registry, "disable_plugin", lambda name: state["on"].discard(name) is None)
    monkeypatch.setattr(plugin_registry, "enable_plugin", lambda name: state["on"].add(name) is None)
    return state


def _toggles(**channels: dict[str, bool]) -> None:
    settings.update_settings({plugin_registry.CHANNEL_TOGGLES: channels})


def test_the_parts_of_a_plugin_run_exactly_while_it_is_on(world: dict[str, Any]) -> None:
    async def scenario() -> None:
        await plugin_background.sync_background_parts()
        assert world["hub"].workers == {"alpha_hub"} and set(plugin_background._server_tasks) == {"alpha_loop"}
        task = plugin_background._server_tasks["alpha_loop"]
        world["on"].discard("alpha")                     # switched off
        await plugin_background.sync_background_parts()
        assert world["hub"].workers == set() and plugin_background._server_tasks == {}
        await asyncio.sleep(0)
        assert task.cancelled()

    asyncio.run(scenario())


def test_the_start_after_a_restart_sees_the_same_state_as_a_switch(world: dict[str, Any]) -> None:
    """A plugin that is off at the start gets no part: the start is the same sync as a switch."""
    world["on"].clear()

    async def scenario() -> None:
        await plugin_background.sync_background_parts()
        assert world["hub"].workers == set() and plugin_background._server_tasks == {}
        assert world["hub"].started == 1             # the hub itself runs (channels may come)

    asyncio.run(scenario())


class _PluginWithAPrivacyPart(_Plugin):
    """Deletes its stored data past the retention, switched on or off."""

    def background_parts(self) -> dict[str, BackgroundPart]:
        return {**super().background_parts(), f"{self.name}_prune": BackgroundPart(_forever, privacy=True)}


def test_the_privacy_part_of_a_plugin_runs_while_it_is_off(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Off means off, except deleting stored data past its retention (data protection, 5c-2b): its part runs from the
    start with the plugin off, and switching the plugin neither stops nor restarts it."""
    plugin = _PluginWithAPrivacyPart("alpha")
    monkeypatch.setattr(plugin_background, "discover_tools", lambda: [plugin] if "alpha" in world["on"] else [])
    monkeypatch.setattr(plugin_background, "tool_plugins_on_or_off", lambda: [plugin])
    world["on"].clear()

    async def scenario() -> None:
        await plugin_background.sync_background_parts()
        assert world["hub"].workers == set() and set(plugin_background._server_tasks) == {"alpha_prune"}
        pruning = plugin_background._server_tasks["alpha_prune"]
        world["on"].add("alpha")
        await plugin_background.sync_background_parts()
        assert set(plugin_background._server_tasks) == {"alpha_loop", "alpha_prune"}
        world["on"].discard("alpha")
        await plugin_background.sync_background_parts()
        assert set(plugin_background._server_tasks) == {"alpha_prune"} and world["hub"].workers == set()
        assert plugin_background._server_tasks["alpha_prune"] is pruning and not pruning.done()
        plugin_background.stop_server_tasks()

    asyncio.run(scenario())


class _BrokenReport:
    name = "broken"

    def background_parts(self) -> dict[str, BackgroundPart]:
        raise ImportError("a module of the plugin is missing")


def test_a_plugin_whose_report_fails_does_not_keep_the_others_parts_away(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Plugin atomicity: a broken background_parts() is logged, the other plugins' parts and the start go on."""
    logged: list[str] = []
    monkeypatch.setattr("aifred.lib.logging_utils.log_exception", lambda text, _exc: logged.append(text))
    monkeypatch.setattr(plugin_background, "tool_plugins_on_or_off", lambda: [_BrokenReport(), world["plugin"]])
    assert {"alpha_hub", "alpha_loop"} <= set(plugin_background.wanted_parts())
    assert logged == ["Background: the parts of plugin 'broken' are left out"]


def test_vision_off_keeps_only_its_garbage_collection(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real Vigilantia plugin switched off: its privacy part (vigilantia_gc) is wanted, its supervisor is not."""
    from aifred.plugins.tools.vigilantia import plugin as vision

    monkeypatch.setattr(plugin_background, "discover_tools", list)               # every tool plugin off
    monkeypatch.setattr(plugin_background, "tool_plugins_on_or_off", lambda: [vision])
    monkeypatch.setattr(plugin_background, "all_channels", dict)
    assert list(plugin_background.wanted_parts()) == ["scheduler", "vigilantia_gc"]       # the core's loop runs always
    monkeypatch.setattr(plugin_background, "discover_tools", lambda: [vision])
    assert list(plugin_background.wanted_parts()) == ["scheduler", "vigilantia_supervisor", "vigilantia_gc"]


def test_switching_a_tool_runs_its_hooks_and_the_sync(world: dict[str, Any]) -> None:
    async def scenario() -> None:
        await plugin_admin.set_tool("alpha", True)       # already on: nothing happens
        assert world["plugin"].calls == []
        await plugin_admin.set_tool("alpha", False)
        assert world["plugin"].calls == ["off"] and world["hub"].workers == set()
        await plugin_admin.set_tool("alpha", True)
        assert world["plugin"].calls == ["off", "on"] and world["hub"].workers == {"alpha_hub"}

    asyncio.run(scenario())


def test_a_channel_listens_only_with_its_main_switch(world: dict[str, Any]) -> None:
    """Until 14.11.2026 only the listener switch (or, for a channel that always answers, the main switch) counted
    after a start: the main switch of a mail channel did not stop its listener."""
    async def scenario() -> None:
        _toggles(mail={"monitor": True, "listener": True}, chat={"monitor": True})
        await plugin_background.sync_background_parts()
        assert {"mail", "chat"} <= world["hub"].workers
        await plugin_admin.set_channel("mail", monitor=False)
        assert "mail" not in world["hub"].workers and "chat" in world["hub"].workers
        await plugin_admin.set_channel("mail", monitor=True)       # its listener switch is still on
        assert "mail" in world["hub"].workers
        await plugin_admin.set_channel("chat", monitor=False)
        assert "chat" not in world["hub"].workers

    asyncio.run(scenario())


def test_a_channel_with_the_listener_off_does_not_listen(world: dict[str, Any]) -> None:
    _toggles(mail={"monitor": True, "listener": False})
    asyncio.run(plugin_background.sync_background_parts())
    assert "mail" not in world["hub"].workers


class _ChannelWithParts(_Channel):
    """A channel that reports its own parts (2b): a privacy part on or off, an ordinary one only while on."""

    def background_parts(self) -> dict[str, BackgroundPart]:
        return {f"{self.name}_prune": BackgroundPart(_forever, privacy=True),
                f"{self.name}_watch": BackgroundPart(_forever)}


def test_a_channel_reports_its_parts_like_a_tool_plugin(world: dict[str, Any]) -> None:
    """2b: a channel's privacy part runs while the channel is off too, the others only while its main switch is on."""
    world["channels"]["door"] = _ChannelWithParts("door")
    world["on"].clear()                    # the tool plugin alpha stays off: only the channel's parts are wanted

    async def scenario() -> None:
        _toggles(door={"monitor": False})
        await plugin_background.sync_background_parts()
        assert set(plugin_background._server_tasks) == {"door_prune"}
        _toggles(door={"monitor": True, "listener": True})
        await plugin_background.sync_background_parts()
        assert set(plugin_background._server_tasks) == {"door_watch", "door_prune"}
        assert world["hub"].workers == {"door"}

    asyncio.run(scenario())


class _Collider(_Channel):
    """A channel whose report takes its listener's key: that part is never wanted."""

    def background_parts(self) -> dict[str, BackgroundPart]:
        return {self.name: BackgroundPart(_forever, privacy=True)}


def test_a_channel_part_that_takes_the_listeners_key_is_never_wanted(world: dict[str, Any]) -> None:
    world["channels"]["door"] = _Collider("door")
    world["on"].clear()
    _toggles(door={"monitor": False})
    asyncio.run(plugin_background.sync_background_parts())
    assert world["hub"].workers == set() and plugin_background._server_tasks == {}
    _toggles(door={"monitor": True, "listener": True})
    asyncio.run(plugin_background.sync_background_parts())
    assert world["hub"].workers == {"door"} and plugin_background._server_tasks == {}   # the listener, not the report


class _ClosingPlugin:
    """A tool plugin that holds something until the server ends (a login at a device)."""

    def __init__(self, name: str, log: list[str], fails: bool = False) -> None:
        self.name = name
        self._log = log
        self._fails = fails

    async def on_shutdown(self) -> None:
        self._log.append(self.name)
        if self._fails:
            raise RuntimeError("the device does not answer")


def test_the_server_end_awaits_every_plugins_shutdown_after_the_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """Until 5c-2a the server's end called the camera watcher and the camera clients by name; now every tool plugin
    closes what it holds through ``on_shutdown``, on or off, after the hub stopped, and a failing one does not keep the
    others from closing theirs."""
    from aifred.lib import config, message_hub, server_startup

    log: list[str] = []

    class _StoppingHub:
        async def stop_all(self) -> None:
            log.append("hub")

    async def nothing() -> int:
        return 0

    plugins = [_ClosingPlugin("alpha", log, fails=True), _Plugin("plain"), _ClosingPlugin("beta", log)]
    monkeypatch.setattr(config, "MESSAGE_HUB_OWNER", "ki")
    monkeypatch.setattr(message_hub, "message_hub", _StoppingHub())
    monkeypatch.setattr(plugin_background, "sync_background_parts", nothing)
    monkeypatch.setattr(plugin_background, "tool_plugins_on_or_off", lambda: plugins)
    logged: list[str] = []
    monkeypatch.setattr("aifred.lib.logging_utils.log_exception", lambda text, _exc: logged.append(text))

    async def scenario() -> None:
        async with server_startup.message_hub_lifespan():
            assert log == []

    asyncio.run(scenario())
    assert log == ["hub", "alpha", "beta"]
    assert logged == ["Shutdown: plugin 'alpha'"]


class _StartingPlugin:
    """A tool plugin with a start of its own (its cameras' watchers)."""

    def __init__(self, name: str, log: list[str], fails: bool = False) -> None:
        self.name = name
        self._log = log
        self._fails = fails

    async def on_startup(self) -> None:
        self._log.append(self.name)
        if self._fails:
            raise RuntimeError("the camera does not answer")


def test_the_server_start_awaits_every_plugins_startup_before_the_first_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """Until 5c-2a the server's start called the camera watchers' start by name; now every tool plugin starts through
    ``on_startup``, on or off (the plugin decides what its start does while it is off), after the background parts and
    before the lifespan yields, and a failing one does not keep the others or the server from starting."""
    from aifred.lib import config, message_hub, server_startup

    log: list[str] = []

    class _Hub:
        async def stop_all(self) -> None:
            pass

    async def background() -> None:
        log.append("background")

    monkeypatch.setattr(config, "MESSAGE_HUB_OWNER", "ki")
    monkeypatch.setattr(message_hub, "message_hub", _Hub())
    monkeypatch.setattr(plugin_background, "sync_background_parts", background)
    monkeypatch.setattr(plugin_background, "discover_tools", list)          # every plugin off
    monkeypatch.setattr(plugin_background, "tool_plugins_on_or_off",
                        lambda: [_StartingPlugin("alpha", log, fails=True), _Plugin("plain"), _StartingPlugin("beta", log)])
    logged: list[str] = []
    monkeypatch.setattr("aifred.lib.logging_utils.log_exception", lambda text, _exc: logged.append(text))

    async def scenario() -> None:
        async with server_startup.message_hub_lifespan():
            assert log == ["background", "alpha", "beta"]

    asyncio.run(scenario())
    assert logged == ["Startup: plugin 'alpha'"]
