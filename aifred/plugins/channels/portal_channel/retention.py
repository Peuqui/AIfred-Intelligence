"""The visits' retention: the daily part of the plugin that deletes a visit's session for good once it is past the
form's days. Data protection (Peuqui 01.12.2026): what the visits kept must not outlive its time because the portal
is switched off, so the channel reports this part with ``privacy=True`` and it runs while the channel is off too.
It deletes like the core does when it knows a session must be gone (``session_trash.delete_for_good``: the file, the
files of the chat, the routes — nothing goes to the trash), one pass a day at the nightly slot of the other
cleanups.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from ....lib import session_storage, session_trash
from ....lib.logging_utils import log_exception, log_message
from ....lib.routing_table import Route, routing_table
from . import config, visits


def visit_routes() -> list[Route]:
    """The routes of the channel that are a visit's: their channel_id holds the visit's separator. A door's
    announcement session is routed under the door's name alone and is no visit's."""
    return [
        route for route in routing_table.routes_of_channel(config.SERVICE)
        if visits.VISIT_ID_SEPARATOR in route.channel_id
    ]


def purge_expired_visits(now: datetime | None = None) -> int:
    """One pass of the retention: every visit's session whose last message (the field the chat picker and the trash
    order by, ``last_message_at``) is older than the form's days is deleted for good; how many were. A visit whose
    session is gone or keeps no time is left alone and logged: nothing of it is left to delete."""
    cutoff = (now or datetime.now()) - timedelta(days=config.setting(config.VISIT_RETENTION_DAYS))
    removed = 0
    for route in visit_routes():
        session = session_storage.load_session(route.session_id)
        if session is None:
            log_message(f"🗑️ Portal: the visit {route.channel_id!r} has no session any more; nothing to delete")
            continue
        last = str(session.get("last_message_at", ""))
        if not last:
            log_message(f"🗑️ Portal: the session of the visit {route.channel_id!r} holds no time of its last message; it is left alone")
            continue
        if datetime.fromisoformat(last) < cutoff:
            session_trash.delete_for_good(route.session_id)
            removed += 1
    return removed


async def visit_retention_task() -> None:
    """Daily worker of the visits' retention at ``GARBAGE_COLLECTION_HOUR``, the nightly slot of the other cleanups;
    the channel reports it as a privacy part, so it runs whether the portal is on or off."""
    from ....lib.cleanup_utils import seconds_until_next_run
    from ....lib.config import GARBAGE_COLLECTION_HOUR

    log_message("🗑️ Portal visit retention started "
                f"(slot: {GARBAGE_COLLECTION_HOUR:02d}:00 local, retention: from PORTAL_VISIT_RETENTION_DAYS)")
    while True:
        try:
            await asyncio.sleep(seconds_until_next_run(GARBAGE_COLLECTION_HOUR))
            removed = await asyncio.to_thread(purge_expired_visits)
            if removed:
                log_message(f"🗑️ Portal visit retention: {removed} visit session(s) deleted for good")
        except Exception as exc:  # noqa: BLE001 — the daily task must not end; logged
            log_exception("⚠️ Portal visit retention error", exc)
