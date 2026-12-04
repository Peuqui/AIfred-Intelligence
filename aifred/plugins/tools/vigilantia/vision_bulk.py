"""Headless bulk-describe orchestration — the single source of truth for
"give every undescribed vision event a VLM description".

The work is always the same: take motion/face events that have no
description yet, collapse near-duplicate frames into clusters (pHash +
time-bucket, see :mod:`vision_cluster`) so the VLM runs once per
*happening* instead of once per frame, describe the representative of
each cluster, and apply that text to all cluster members.

Three callers share this one function so the logic lives in exactly one
place:

* the Casus UI bulk button (passes callbacks to drive its progress bar
  and cancel flag),
* the nightly garbage-collection task (headless, no callbacks),
* the on-demand path from the conversational query tool.

State integration is kept out of here entirely — callers bridge progress
and cancellation via the two optional callbacks.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from ....lib.logging_utils import log_message

logger = logging.getLogger(__name__)

# progress_cb(events, clusters, processed): how many undescribed events the run found, into how many clusters they
# fall (0 while it groups them) and how many clusters it has described. The interfaces word it (casus).
ProgressCb = Callable[[int, int, int], Awaitable[None]]
# cancel_cb() -> True to stop after the current cluster.
CancelCb = Callable[[], Awaitable[bool]]

# Same event types the Casus worker analyses — only these carry a
# frame_path worth sending to the VLM.
# "person" gehört seit Edge-AI-Trigger + Film-Burst dazu — die Burst-Serie
# besteht überwiegend aus person-Events; ohne den Typ meldete "Alle
# analysieren" trotz unbeschriebener Frames "Keine Events zum Analysieren".
DEFAULT_EVENT_TYPES = [
    "motion", "person", "face_known", "face_unsure", "face_unknown",
]


@dataclass
class BulkDescribeResult:
    """Outcome of a bulk-describe run, enough for any caller to render a
    status message without knowing the internals."""

    total_events: int = 0
    total_clusters: int = 0
    processed: int = 0
    failed: int = 0
    cancelled: bool = False
    no_describer: str = ""  # why nobody could describe; the run stopped at that occurrence
    skipped: bool = False  # another bulk run was already in flight


# Single-flight guard: only one bulk-describe at a time across all callers
# (Casus button, nightly run, on-demand). A second concurrent call would just
# duplicate VLM work and race on cluster_id writes — so it is skipped. Safe
# without a lock: asyncio doesn't preempt between the check and the set (no
# await in between), and the flag is always cleared in a finally.
_bulk_running = False

# Sentinel returned by _await_or_cancel when the cancel flag fired mid-call.
_CANCELLED = object()


async def _await_or_cancel(
    coro: Coroutine[Any, Any, str], cancel_cb: CancelCb | None
) -> Any:
    """Await ``coro`` but poll ``cancel_cb`` once per second; if it fires,
    abort the in-flight call and return the ``_CANCELLED`` sentinel.

    Without this the worker can only honour cancellation *between* clusters
    (the for-loop's pre-check). A single VLM call stuck in CPU offload would
    then block the whole run — and the cancel button — until it finishes.
    Cancelling the task closes the HTTP connection, which tells Ollama to
    stop generating.
    """
    task = asyncio.ensure_future(coro)
    if cancel_cb is None:
        return await task
    while True:
        done, _ = await asyncio.wait({task}, timeout=1.0)
        if task in done:
            return task.result()
        if await cancel_cb():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            return _CANCELLED


async def run_bulk_describe(
    *,
    store: object | None = None,
    source_id: str | None = None,
    event_types: list[str] | None = None,
    since: object | None = None,
    until: object | None = None,
    limit: int | None = None,
    progress_cb: ProgressCb | None = None,
    cancel_cb: CancelCb | None = None,
) -> BulkDescribeResult:
    """Describe all undescribed events (clustered) and return a summary.

    Single-flight: if a bulk run is already in progress this call returns
    immediately with ``skipped=True`` instead of duplicating the work.

    ``since`` / ``until`` (datetimes) scope the work to a time window — the
    on-demand chat hook passes the queried span. ``limit=None`` (default)
    describes everything in scope. Who describes is the describer list (``vision_routing.plugin_image_describer``), asked
    for every occurrence; when nobody can, the run stops there (``no_describer``) instead of failing every other one.
    ``progress_cb`` / ``cancel_cb`` are optional — headless callers pass neither.
    """
    global _bulk_running
    if _bulk_running:
        log_message("🖌️ bulk-describe: already running — skipping concurrent run")
        return BulkDescribeResult(skipped=True)
    _bulk_running = True
    try:
        return await _bulk_describe_impl(
            store=store, source_id=source_id, event_types=event_types,
            since=since, until=until, limit=limit,
            progress_cb=progress_cb, cancel_cb=cancel_cb,
        )
    finally:
        _bulk_running = False


async def _bulk_describe_impl(
    *,
    store: object | None = None,
    source_id: str | None = None,
    event_types: list[str] | None = None,
    since: object | None = None,
    until: object | None = None,
    limit: int | None = None,
    progress_cb: ProgressCb | None = None,
    cancel_cb: CancelCb | None = None,
) -> BulkDescribeResult:
    from ....lib.vision_routing import NoVisionModelError
    from .vision_cluster import cluster_events, write_clusters
    from .vision_event_analysis import analyze_cluster_with_vlm
    from .vision_store import VisionStore

    store = store or VisionStore()
    event_types = event_types or list(DEFAULT_EVENT_TYPES)

    # In threads: the query reads the window's events, the clustering reads and hashes the frame of every event the
    # live clustering has not covered (OpenCV), and the clusters are written back.
    events = await asyncio.to_thread(
        store.list_events_without_description,  # type: ignore[attr-defined]
        source_id=source_id, event_types=event_types,
        since=since, until=until, limit=limit,
    )
    if not events:
        return BulkDescribeResult()

    if progress_cb is not None:
        await progress_cb(len(events), 0, 0)

    mapping = await asyncio.to_thread(cluster_events, events)
    await asyncio.to_thread(write_clusters, store, mapping)  # type: ignore[arg-type]

    # Unique clusters + representatives. Events without a cluster_id (no
    # readable pHash) get a synthetic solo-cluster keyed by event_id so
    # they are still described individually.
    cluster_members: dict[str, list[int]] = defaultdict(list)
    for eid, cid in mapping.items():
        cluster_members[cid or f"solo-{eid}"].append(eid)

    total = len(cluster_members)
    log_message(
        f"🖌️ bulk-describe: {len(events)} undescribed events → {total} clusters "
        f"(source={source_id or 'all'})"
    )
    if progress_cb is not None:
        await progress_cb(len(events), total, 0)

    processed = 0
    failed = 0
    cancelled = False
    no_describer = ""
    for cluster_id, member_ids in cluster_members.items():
        if cancel_cb is not None and await cancel_cb():
            cancelled = True
            break
        if progress_cb is not None:
            await progress_cb(len(events), total, processed)
        try:
            # Analyse the whole happening as a time-ordered keyframe
            # sequence (door opens, people arrive) instead of a single
            # static frame; persisted on the representative (member_ids[0]).
            # Wrapped so a cancel mid-call aborts the VLM request instead of
            # waiting for it to finish (CPU-offload calls run for minutes).
            text = await _await_or_cancel(
                analyze_cluster_with_vlm(member_ids, store=store, explicit=False),  # type: ignore[arg-type]
                cancel_cb,
            )
            if text is _CANCELLED:
                cancelled = True
                break
            # Real cluster (more than the representative): fan the
            # description out to all members. Solo-clusters stay single.
            if cluster_id and not cluster_id.startswith("solo-"):
                store.apply_cluster_description(  # type: ignore[attr-defined]
                    cluster_id, text, "bulk-worker",
                )
        except NoVisionModelError as error:  # nobody can describe now: the next occurrence would fare the same
            no_describer = str(error)
            log_message(f"🖌️ bulk-describe stopped: no describer free ({no_describer})")
            break
        except Exception as e:  # one cluster must not stop the others; counted and logged
            logger.warning("bulk: cluster %s failed: %s", cluster_id, e, exc_info=True)
            failed += 1
        processed += 1

    log_message(
        f"🖌️ bulk-describe done: {processed - failed}/{total} described, "
        f"{failed} failed" + (" (cancelled)" if cancelled else "") + (" (no describer free)" if no_describer else "")
    )
    return BulkDescribeResult(
        total_events=len(events),
        total_clusters=total,
        processed=processed,
        failed=failed,
        cancelled=cancelled,
        no_describer=no_describer,
    )
