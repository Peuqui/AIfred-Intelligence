"""The Horarium's loop (14.11.2026, core since Paket 7): it is a background part of the core; while the Horarium
pauses (the jobs page's switch, settings.json) it starts no job, and the appointments of the pause lapse when it ends,
nothing is made up (as for a job switched on again). A job that is running finishes when the loop ends."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import aifred.lib.scheduler as sched
from aifred.lib.scheduler import JobStore, _now_iso


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> JobStore:
    job_store = JobStore(tmp_path / "jobs.db")
    monkeypatch.setattr(sched, "_job_store", job_store)
    monkeypatch.setattr(sched, "_running_job_ids", {})
    return job_store


def _due(store: JobStore, job_id: int, ago: timedelta = timedelta(hours=2)) -> None:
    past = (datetime.now() - ago).strftime("%Y-%m-%dT%H:%M:%S")
    with sqlite3.connect(store._db_path) as conn:
        conn.execute("UPDATE jobs SET next_run = ? WHERE job_id = ?", (past, job_id))


def test_missed_appointments_lapse_without_a_run(store: JobStore) -> None:
    recurring = store.add("morning", "cron", "0 7 * * *", {"message": "x"}, keeps_notes=True)
    ended = store.add("ends", "interval", "600", {"message": "x"}, ends_at=(datetime.now() + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S"), keeps_notes=True)
    once = store.add("once", "once", (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"), {"message": "x"}, keeps_notes=True)
    later = store.add("later", "interval", "86400", {"message": "x"}, keeps_notes=True)
    for job in (recurring, ended, once):
        _due(store, job.job_id)
    with sqlite3.connect(store._db_path) as conn:           # the end of "ends" fell into the time off
        conn.execute("UPDATE jobs SET ends_at = ? WHERE job_id = ?", ((datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"), ended.job_id))
    untouched_next_run = store.get(later.job_id).next_run         # type: ignore[union-attr]

    assert store.lapse_missed_runs() == 3

    moved = store.get(recurring.job_id)
    assert moved is not None and moved.enabled and moved.next_run > _now_iso() and moved.last_run == ""
    assert store.recent_runs(recurring.job_id, 10) == []         # nothing ran
    over = store.get(ended.job_id)
    assert over is not None and not over.enabled and over.next_run == ""   # its end came during the time off
    one_shot = store.get(once.job_id)
    assert one_shot is not None and not one_shot.enabled and one_shot.last_run == ""
    assert store.get(later.job_id).next_run == untouched_next_run          # type: ignore[union-attr]
    assert store.get_due_jobs(_now_iso()) == []


def test_the_scheduler_is_a_background_part_of_the_core(monkeypatch: pytest.MonkeyPatch) -> None:
    """Paket 7: the loop is the core's, there with every plugin off (before, a part of the plugin horarium)."""
    from aifred.lib import plugin_background

    monkeypatch.setattr(plugin_background, "tool_plugins_on_or_off", list)
    monkeypatch.setattr(plugin_background, "discover_tools", list)
    monkeypatch.setattr(plugin_background, "all_channels", dict)
    parts = plugin_background.wanted_parts()
    assert list(parts) == ["scheduler"] and parts["scheduler"].in_hub and parts["scheduler"].factory is sched.scheduler_loop


def test_a_running_job_finishes_when_the_loop_is_cancelled(store: JobStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """The plugin is switched off while a job runs: the loop stops starting jobs, the job runs to its end and marks
    itself. (Until 14.11.2026 the cancellation went into the job.)"""
    job = store.add("long", "interval", "3600", {"message": "x"}, keeps_notes=True)
    _due(store, job.job_id)
    started, release = asyncio.Event(), asyncio.Event()
    runs: list[int] = []

    async def execute(running: Any) -> None:
        runs.append(running.job_id)
        started.set()
        await release.wait()

    monkeypatch.setattr(sched, "_execute_job", execute)

    async def scenario() -> None:
        loop_task = asyncio.create_task(sched.scheduler_loop())
        await started.wait()
        loop_task.cancel()
        await loop_task                                      # the loop is over, the job is not
        assert set(sched._running_job_ids) == {job.job_id}
        # A new loop (the plugin switched on again) does not start the job a second time.
        second = asyncio.create_task(sched.scheduler_loop())
        await asyncio.sleep(0.05)
        second.cancel()
        with pytest.raises(asyncio.CancelledError):          # cancelled while it waits for the next minute
            await second
        release.set()
        await asyncio.sleep(0.05)

    asyncio.run(scenario())
    done = store.get(job.job_id)
    assert runs == [job.job_id]
    assert done is not None and done.last_run != "" and sched._running_job_ids == {}


def test_claim_takes_a_job_once_and_frees_it() -> None:
    """The claim is one step: taken before the task is scheduled, so the hub thread's loop and the
    server thread's run-now endpoint cannot both start the same job."""
    assert sched.claim_job(1) is True
    assert sched.claim_job(1) is False
    assert sched.claim_job(2) is True
    sched.release_job(1)
    assert sched.claim_job(1) is True       # free again after the holder gave it back
    sched.release_job(1)
    sched.release_job(2)
    assert sched._running_job_ids == {}


def test_the_loop_skips_a_job_claimed_elsewhere(store: JobStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run-now endpoint holds the claim while the job is due: the loop does not start it again."""
    job = store.add("evening", "interval", "3600", {"message": "x"}, keeps_notes=True)
    _due(store, job.job_id)
    assert sched.claim_job(job.job_id)
    runs: list[int] = []

    async def execute(running: Any) -> None:
        runs.append(running.job_id)

    monkeypatch.setattr(sched, "_execute_job", execute)

    async def scenario() -> None:
        loop_task = asyncio.create_task(sched.scheduler_loop())
        await asyncio.sleep(0.05)
        loop_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await loop_task

    asyncio.run(scenario())
    assert runs == []
    assert set(sched._running_job_ids) == {job.job_id}    # the endpoint's claim still holds
    sched.release_job(job.job_id)


def _run_loop_briefly(monkeypatch: pytest.MonkeyPatch, execute: Any = None) -> list[int]:
    """Let the loop take one round over the due jobs; the jobs it started."""
    runs: list[int] = []

    async def record(running: Any) -> None:
        runs.append(running.job_id)

    monkeypatch.setattr(sched, "_execute_job", execute or record)

    async def scenario() -> None:
        loop_task = asyncio.create_task(sched.scheduler_loop())
        await asyncio.sleep(0.05)
        loop_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await loop_task

    asyncio.run(scenario())
    return runs


def test_the_horarium_runs_by_default(store: JobStore, monkeypatch: pytest.MonkeyPatch) -> None:
    job = store.add("morning", "interval", "3600", {"message": "x"}, keeps_notes=True)
    _due(store, job.job_id)
    assert sched.horarium_paused() is False
    assert _run_loop_briefly(monkeypatch) == [job.job_id]


def test_while_the_horarium_pauses_the_loop_starts_no_job(store: JobStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """Paket 7: the switch on the jobs page. Before, the loop ran every due job (it knew no switch; only the plugin's
    background part kept it off while the plugin was off)."""
    job = store.add("morning", "interval", "3600", {"message": "x"}, keeps_notes=True)
    _due(store, job.job_id)
    sched.set_horarium_paused(True)
    assert _run_loop_briefly(monkeypatch) == []
    assert store.get_due_jobs(_now_iso())[0].job_id == job.job_id       # still due, nothing marked
    assert sched._running_job_ids == {}


def test_a_pause_set_while_a_job_runs_keeps_the_next_from_starting(store: JobStore, monkeypatch: pytest.MonkeyPatch) -> None:
    first = store.add("first", "interval", "3600", {"message": "x"}, keeps_notes=True)
    second = store.add("second", "interval", "3600", {"message": "x"}, keeps_notes=True)
    _due(store, first.job_id, timedelta(hours=3))
    _due(store, second.job_id, timedelta(hours=2))
    runs: list[int] = []

    async def pausing(running: Any) -> None:
        runs.append(running.job_id)
        sched.set_horarium_paused(True)

    assert _run_loop_briefly(monkeypatch, pausing) == [] and runs == [first.job_id]


def test_the_end_of_a_pause_lets_its_appointments_lapse(store: JobStore) -> None:
    """Nothing is made up: as for a job switched on again (JobStore.enable), the next run is the next regular one."""
    job = store.add("morning", "cron", "0 7 * * *", {"message": "x"}, keeps_notes=True)
    sched.set_horarium_paused(True)
    _due(store, job.job_id)
    sched.set_horarium_paused(False)
    assert store.get_due_jobs(_now_iso()) == []
    moved = store.get(job.job_id)
    assert moved is not None and moved.enabled and moved.next_run > _now_iso() and moved.last_run == ""
    assert sched.horarium_paused() is False


def test_letting_a_running_horarium_go_on_lapses_nothing(store: JobStore) -> None:
    """Only the end of a pause lapses: a job that fell due a moment ago, before the loop's next round, still runs."""
    job = store.add("morning", "interval", "3600", {"message": "x"}, keeps_notes=True)
    _due(store, job.job_id, timedelta(seconds=30))
    sched.set_horarium_paused(False)
    assert [due.job_id for due in store.get_due_jobs(_now_iso())] == [job.job_id]


def test_the_pause_is_kept_in_the_settings_file(store: JobStore) -> None:
    import json

    from aifred.lib import settings

    sched.set_horarium_paused(True)
    assert json.loads(settings.SETTINGS_FILE.read_text(encoding="utf-8"))[sched.PAUSED_SETTING] is True


def test_an_unreadable_settings_file_starts_no_job_and_says_so(store: JobStore, monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import settings

    job = store.add("morning", "interval", "3600", {"message": "x"}, keeps_notes=True)
    _due(store, job.job_id)
    settings.SETTINGS_FILE.write_text("{ not json", encoding="utf-8")
    logged: list[tuple[str, str]] = []
    monkeypatch.setattr(sched, "log_message", lambda text, level="info": logged.append((level, text)))
    assert _run_loop_briefly(monkeypatch) == []
    assert any(level == "error" and "loop error" in text for level, text in logged)


def _two_due_jobs(store: JobStore) -> tuple[int, int]:
    first = store.add("first", "interval", "3600", {"message": "x"}, keeps_notes=True)
    second = store.add("second", "cron", "0 7 * * *", {"message": "x"}, keeps_notes=True)
    _due(store, first.job_id, timedelta(hours=3))
    _due(store, second.job_id, timedelta(hours=2))
    return first.job_id, second.job_id


@pytest.mark.parametrize("change", ["pause_and_go_on", "switch_off", "delete"])
def test_a_job_changed_while_an_earlier_one_runs_is_read_anew(
    store: JobStore, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    """The loop takes its due jobs once a round and runs them one after the other. While the first runs, the second's
    appointment lapses (a pause that ended), it is switched off or deleted: it must not start. Until Paket 7's
    follow-up the loop started it from the list it had read before."""
    first, second = _two_due_jobs(store)
    runs: list[int] = []

    async def changing(running: Any) -> None:
        runs.append(running.job_id)
        if running.job_id != first:
            return
        if change == "pause_and_go_on":
            sched.set_horarium_paused(True)
            sched.set_horarium_paused(False)
        elif change == "switch_off":
            store.enable(second, False)
        else:
            store.delete(second)

    _run_loop_briefly(monkeypatch, changing)
    assert runs == [first]


def test_both_due_jobs_run_when_nothing_changes(store: JobStore, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = _two_due_jobs(store)
    assert _run_loop_briefly(monkeypatch) == [first, second]
