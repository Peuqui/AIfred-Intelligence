"""What runs in the background runs exactly while the plugin it belongs to is on; the core's own parts always run.

The core's own part is the Horarium's loop (``scheduler.scheduler_loop``): it runs whatever plugin is on or off and,
while the Horarium pauses (the jobs page), starts no job. Every tool plugin names its background work itself
(``ToolPlugin.background_parts``); a channel's is its listener, which runs while the channel is configured, its main
switch (``monitor``) is on and, for a channel that does not always answer, its listener switch too, and what the channel
reports itself (``BaseChannel.background_parts``, a ``privacy`` part while the channel is off too).
``sync_background_parts`` compares that with what runs and starts or stops the difference. It is called once at the
server's start and after every switch (``plugin_admin``), so a switch takes effect at once and the start after a
restart sees the same state: one place, no registrations scattered over the start-up.

One exception, for data protection only: a part marked ``BackgroundPart.privacy`` (deleting the plugin's stored data
past its retention) runs while its plugin is off too, so nothing outlives its time because a plugin was switched off.

The parts run in two homes: the Message Hub's thread (``BackgroundPart.in_hub``) or the server's loop. The call comes
from the server's loop.
"""

from __future__ import annotations

import asyncio

from .logging_utils import log_message
from .message_hub import message_hub
from .plugin_base import BackgroundPart
from .plugin_registry import (
    all_channels,
    channel_is_on,
    channel_switch,
    discover_tools,
    tool_plugins_on_or_off,
)

_server_tasks: dict[str, asyncio.Task[None]] = {}


def _core_parts() -> dict[str, BackgroundPart]:
    """The core's own parts: always there (the Horarium's loop, in the hub's thread like before as a plugin's part)."""
    from .scheduler import scheduler_loop

    return {"scheduler": BackgroundPart(scheduler_loop, in_hub=True)}


def wanted_parts() -> dict[str, BackgroundPart]:
    """Every part that should run now: the core's own, those of the tool plugins that are on, the ``privacy`` parts
    (deleting stored data past its retention) of those that are off too, what the channels report (a ``privacy`` part
    while the channel is off too, the others only while the channel's main switch is on) and the listeners of the
    channels that are on. A channel's own name stays its listener's key: the listener is set last."""
    from .logging_utils import log_exception

    parts = _core_parts()
    on = {plugin.name for plugin in discover_tools()}
    for plugin in tool_plugins_on_or_off():
        provider = getattr(plugin, "background_parts", None)
        if not callable(provider):
            continue
        try:
            reported = provider()
        except Exception as exc:  # noqa: BLE001 — one plugin's broken report must not stop the others' parts or the start (plugin atomicity)
            log_exception(f"Background: the parts of plugin '{plugin.name}' are left out", exc)
            continue
        parts.update({name: part for name, part in reported.items() if plugin.name in on or part.privacy})
    for name, channel in all_channels().items():
        on_channel = channel_is_on(name)
        try:
            reported = channel.background_parts()
        except Exception as exc:  # noqa: BLE001 — one channel's broken report must not stop its listener or the start (plugin atomicity)
            log_exception(f"Background: the parts of channel '{name}' are left out", exc)
        else:
            parts.update({key: part for key, part in reported.items() if (on_channel or part.privacy) and key != name})
        listens = channel_switch(name, "monitor") and (channel.always_reply or channel_switch(name, "listener"))
        if channel.is_configured() and listens:
            parts[name] = BackgroundPart(channel.listener_loop, in_hub=True)
    return parts


def _sync_server_tasks(wanted: dict[str, BackgroundPart]) -> None:
    for name in [name for name in _server_tasks if name not in wanted or wanted[name].in_hub]:
        _server_tasks.pop(name).cancel()
        log_message(f"Background: '{name}' stopped")
    for name, part in wanted.items():
        task = _server_tasks.get(name)
        if not part.in_hub and (task is None or task.done()):
            _server_tasks[name] = asyncio.create_task(part.factory(), name=f"background:{name}")
            log_message(f"Background: '{name}' started")


def _sync_hub_workers(wanted: dict[str, BackgroundPart]) -> None:
    wanted_in_hub = {name: part for name, part in wanted.items() if part.in_hub}
    for name in message_hub.registered() - set(wanted_in_hub):
        message_hub.unregister(name)
    for name, part in wanted_in_hub.items():
        if name not in message_hub.registered():
            message_hub.register(name, part.factory)


async def sync_background_parts() -> None:
    """Start what should run and is not running, stop what runs and should not."""
    wanted = wanted_parts()
    _sync_server_tasks(wanted)
    _sync_hub_workers(wanted)
    await message_hub.start_all()


def stop_server_tasks() -> None:
    """The server shuts down: its loop's parts end with it (the hub stops its own workers)."""
    for name in list(_server_tasks):
        _server_tasks.pop(name).cancel()


async def _await_every_plugins(hook_name: str, step: str) -> None:
    """Await the async hook ``hook_name`` of every tool plugin that has one, on or off, one after the other. A hook that
    fails is logged (``<step>: plugin '<name>'``) and the next one runs: one plugin must not keep another, or the
    server, from its step."""
    from .logging_utils import log_exception

    for plugin in tool_plugins_on_or_off():
        hook = getattr(plugin, hook_name, None)
        if hook is None:
            continue
        try:
            await hook()
        except Exception as exc:  # noqa: BLE001 — starting or shutting down: the other plugins' hooks and the server go on, logged
            log_exception(f"{step}: plugin '{plugin.name}'", exc)


async def start_up_plugins() -> None:
    """The server starts: every tool plugin's ``on_startup``, awaited one after the other before the server takes its
    first request. On or off: the plugin decides itself what its start does while it is off (a check that logs and
    starts nothing)."""
    await _await_every_plugins("on_startup", "Startup")


async def shut_down_plugins() -> None:
    """The server shuts down: every tool plugin's ``on_shutdown``, awaited one after the other. On or off: what a plugin
    opened while it was on (a login at a device) can outlive its switch."""
    await _await_every_plugins("on_shutdown", "Shutdown")
