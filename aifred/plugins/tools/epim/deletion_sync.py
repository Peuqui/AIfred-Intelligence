"""Carry deletions from EssentialPIM over to the groupware EPIM syncs with.

EPIM's option "delete on the other side" has to stay off: in about every fourth
sync EPIM loses entries while reading them from the server, takes them for
deleted there and deletes them locally. Without the option a deletion in EPIM
never reaches the server, so this does that part from EPIM's recycle bin:
appointments, contacts and tasks. Series are left alone, one deletion on the
server would take every date of it.

It reads the newest backup EPIM wrote itself, a consistent file that does not
need EPIM to be closed, and takes what entered the recycle bin since the last
run. The first run only notes where the bin stands and deletes nothing. With the
option off EPIM deletes nothing by itself, so all of this is the user's doing.

The plugin runs it as its background part ``epim_deletion_sync`` (while the
plugin is on, every ``EPIM_DELETION_SYNC_INTERVAL_MINUTES``), one run at a time.
The server is the groupware a plugin offers through the core (``lib.groupware``);
with none on, a run does nothing but say so, as it does while the plugin's
setting "carry deletions over" is off or this file's settings are missing. Each
run's outcome goes to the log and to the plugin's settings form (``status_rows``).
To see the plan of a run without deleting anything:

    AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.tools.epim.deletion_sync

Settings: data/epim/deletion_sync.json with ssh_host, ssh_port, ssh_user,
backup_dir (on the EPIM machine), backup_glob (the working database only,
e.g. MP.backup_*.epim), work_dir, max_deletions, notify_channel,
notify_recipient, stop_subject, stop_text ({total} and {limit}). A run deleting
more than max_deletions stops without deleting anything and tells the user, once
per backup: it runs unattended, and left unnoticed the stop would hold back every
later deletion too.
"""

import asyncio
import json
import shlex
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ....lib.config import DATA_DIR
from ....lib.groupware import groupware
from ....lib.logging_utils import log_exception, log_message
from ....lib.plugin_base import StatusRow, plugin_text
from . import firebird
from .settings import load_epim_settings

SETTINGS_FILE = DATA_DIR / "epim" / "deletion_sync.json"
STATE_FILE = DATA_DIR / "epim" / "deletion_sync_state.json"
SSH_CONNECTION_FAILED = 255
_PLUGIN_DIR = Path(__file__).parent

Report = Callable[[str], None]

# One run at a time: a run blocks in its thread and cannot be cancelled, so a part started anew while it goes on (the
# plugin switched off and on again) would work on the same files in work_dir and the same marker.
_run_lock = threading.Lock()


@dataclass(frozen=True)
class Settings:
    ssh_host: str
    ssh_port: int
    ssh_user: str
    backup_dir: str
    backup_glob: str
    work_dir: Path
    max_deletions: int
    notify_channel: str
    notify_recipient: str
    stop_subject: str
    stop_text: str


@dataclass(frozen=True)
class EpimEntry:
    title: str
    start: datetime | None = None  # appointments only
    series: bool = False


@dataclass
class Plan:
    delete: list[tuple[EpimEntry, str]] = field(default_factory=list)
    already_gone: list[EpimEntry] = field(default_factory=list)
    still_active: list[EpimEntry] = field(default_factory=list)
    series: list[EpimEntry] = field(default_factory=list)
    ambiguous: list[EpimEntry] = field(default_factory=list)


@dataclass(frozen=True)
class EpimBin:
    """What entered the recycle bin since the last run and what is still active."""

    events: list[EpimEntry]
    active_events: set[tuple[str, datetime]]
    contacts: list[str]
    active_contacts: set[str]
    tasks: list[str]
    active_tasks: set[str]
    newest: datetime


@dataclass(frozen=True)
class Stop:
    """A run that stopped at ``max_deletions``: what the user is told about."""

    settings: Settings
    state: dict[str, Any]
    remote: str
    total: int


def _text(key: str, lang: str | None, count: int | None = None, **values: str | int) -> str:
    """The plugin's text ``epim_deletion_sync_<key>``: in English for the log, in the interface's language (None) for
    the settings form; with ``count`` its plural rule."""
    return plugin_text(_PLUGIN_DIR, f"epim_deletion_sync_{key}", lang, count, **values)


@dataclass(frozen=True)
class Outcome:
    """How a run ended: its text (``key`` with ``values``; ``count`` for a text of a number of entries) and, for a run
    stopped at ``max_deletions``, the :class:`Stop` to tell the user about."""

    key: str
    values: dict[str, str | int] = field(default_factory=dict)
    count: int | None = None
    stop: Stop | None = None

    def text(self, lang: str | None) -> str:
        return _text(self.key, lang, self.count, **self.values)


@dataclass
class _PartStatus:
    """What the settings form shows of the background part (``status_rows``): its last run and whether it ended."""

    last_run: str = ""                  # ISO time stamp of the end of the last run
    outcome: Outcome | None = None
    ended: bool = False


_status = _PartStatus()


def load_settings() -> Settings:
    raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    return Settings(raw["ssh_host"], int(raw["ssh_port"]), raw["ssh_user"], raw["backup_dir"],
                    raw["backup_glob"], Path(raw["work_dir"]), int(raw["max_deletions"]),
                    raw["notify_channel"], raw["notify_recipient"], raw["stop_subject"], raw["stop_text"])


def _naive(value: date | datetime) -> datetime:
    """The groupware gives all-day events as a date and others as aware local times;
    EPIM stores naive local times."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    return datetime(value.year, value.month, value.day)


def plan_deletions(deleted: list[EpimEntry], active: set[tuple[str, datetime]],
                   find: Callable[[EpimEntry], list[dict[str, Any]]]) -> Plan:
    """Decide per deleted entry. Only an exact, single, non-recurring match on the
    server is deleted, and only while EPIM holds no active entry like it."""
    plan = Plan()
    for entry in deleted:
        if entry.series:
            plan.series.append(entry)
        elif (entry.title, entry.start) in active:
            plan.still_active.append(entry)
        else:
            matches = [row for row in find(entry)
                       if row["title"] == entry.title and _naive(row["start"]) == entry.start]
            if not matches:
                plan.already_gone.append(entry)
            elif len(matches) > 1:
                plan.ambiguous.append(entry)
            elif matches[0]["recurring"]:
                plan.series.append(entry)
            else:
                plan.delete.append((entry, matches[0]["id"]))
    return plan


def plan_contact_deletions(deleted: list[str], active: set[str],
                           find: Callable[[str], list[dict[str, Any]]]) -> Plan:
    """A contact has only its name to go by and the server may keep no recycle bin for
    contacts, so only a single contact of exactly this name is deleted."""
    plan = Plan()
    for name in dict.fromkeys(deleted):
        entry = EpimEntry(name)
        if not name:
            plan.ambiguous.append(entry)
        elif name in active:
            plan.still_active.append(entry)
        else:
            matches = [row for row in find(name) if row["name"] == name]
            if not matches:
                plan.already_gone.append(entry)
            elif len(matches) > 1:
                plan.ambiguous.append(entry)
            else:
                plan.delete.append((entry, matches[0]["id"]))
    return plan


def plan_task_deletions(deleted: list[str], active: set[str],
                        find: Callable[[str], list[dict[str, Any]]]) -> Plan:
    """EPIM keeps one task in several task lists of the server as separate objects, so all of
    them go: one per list. Two of the same title in one list are not copies."""
    plan = Plan()
    for title in dict.fromkeys(deleted):
        entry = EpimEntry(title)
        if title in active:
            plan.still_active.append(entry)
        else:
            matches = [row for row in find(title) if row["title"] == title]
            if not matches:
                plan.already_gone.append(entry)
            elif len({row["list"] for row in matches}) < len(matches):
                plan.ambiguous.append(entry)
            else:
                plan.delete.extend((entry, row["id"]) for row in matches)
    return plan


def latest_backup(settings: Settings) -> str | None:
    """Path of the newest backup, None while the EPIM machine cannot be reached:
    it is often off, and the next run simply tries again."""
    listing = f"ls -t {shlex.quote(settings.backup_dir)}/{settings.backup_glob}"
    result = subprocess.run(["ssh", "-p", str(settings.ssh_port), "-o", "ConnectTimeout=10",
                             f"{settings.ssh_user}@{settings.ssh_host}", listing],
                            capture_output=True, text=True, timeout=60, check=False)
    if result.returncode == SSH_CONNECTION_FAILED:
        return None
    result.check_returncode()
    return result.stdout.split("\n")[0].strip()


def fetch_restored(settings: Settings, remote: str) -> tuple[Path, Path]:
    """Copy the backup here and restore it into a readable database file."""
    settings.work_dir.mkdir(parents=True, exist_ok=True)
    backup = settings.work_dir / "epim-backup.fbk"
    restored = settings.work_dir / "epim-restored.epim"
    subprocess.run(["scp", "-q", "-P", str(settings.ssh_port),
                    f"{settings.ssh_user}@{settings.ssh_host}:{remote}", str(backup)],
                   timeout=900, check=True)
    firebird.restore(backup, restored)
    return backup, restored


def read_epim(path: Path, deleted_after: datetime | None) -> EpimBin:
    """Entries deleted after ``deleted_after``, the keys of all active entries and
    the newest deletion. Without a point in time there is nothing to compare with."""
    con = firebird.connect(path)
    try:
        cur = con.cursor()

        def active_names(table: str, column: str) -> set[str]:
            cur.execute(f"SELECT {column} FROM {table} WHERE STATUS = 0")
            return {name or "" for name, in cur.fetchall()}

        def deleted_names(table: str, column: str) -> list[str]:
            if deleted_after is None:
                return []
            cur.execute(f"SELECT {column} FROM {table} WHERE STATUS = 1 AND DELETED > ?", (deleted_after,))
            return [name or "" for name, in cur.fetchall()]

        newest_per_table = []
        for table in ("TASKS", "CONTACTS", "TODOS"):
            cur.execute(f"SELECT MAX(DELETED) FROM {table} WHERE STATUS = 1")
            newest_per_table.append(cur.fetchone()[0])
        # An empty bin leaves no time: whatever enters it later is new.
        newest = max((time for time in newest_per_table if time is not None), default=datetime.min)  # noqa: DTZ901 - EPIM stores naive local times
        events: list[EpimEntry] = []
        if deleted_after is not None:
            cur.execute("SELECT TITLE, STARTTIME, REPEATING FROM TASKS WHERE STATUS = 1 AND DELETED > ?", (deleted_after,))
            events = [EpimEntry(title or "", start, bool(repeating)) for title, start, repeating in cur.fetchall()]
        cur.execute("SELECT TITLE, STARTTIME FROM TASKS WHERE STATUS = 0")
        active_events = {(title or "", start) for title, start in cur.fetchall()}
        return EpimBin(events, active_events, deleted_names("CONTACTS", "SUBJECT"), active_names("CONTACTS", "SUBJECT"),
                       deleted_names("TODOS", "TITLE"), active_names("TODOS", "TITLE"), newest)
    finally:
        con.close()


def _report_plan(report: Report, kind: str, plan: Plan) -> None:
    report(f"{kind}, to delete in the groupware: {len(plan.delete)}")
    report(f"{kind}, already gone there: {len(plan.already_gone)}")
    report(f"{kind}, skipped, active again in EPIM: {len(plan.still_active)}")
    report(f"{kind}, skipped, part of a series: {len(plan.series)}")
    report(f"{kind}, skipped, several matches: {len(plan.ambiguous)}")
    for title in sorted({entry.title for entry in plan.series + plan.ambiguous}):
        report(f"  by hand: {title}")


async def notify_stop(stop: Stop) -> None:
    """Tell the user once per backup; the marker stays where it is. Undelivered, the
    next run tries again."""
    if stop.state.get("stop_notified") == stop.remote:
        return
    from ....lib.message_processor import announce_to_channel
    from ....lib.tts_voices import Sender

    settings = stop.settings
    text = settings.stop_text.format(total=stop.total, limit=settings.max_deletions)
    delivered = await announce_to_channel(
        settings.notify_channel, settings.notify_recipient, text, sender=Sender(settings.stop_subject, None),
        session_id=None, metadata={"subject": settings.stop_subject},
    )
    if delivered:
        STATE_FILE.write_text(json.dumps({**stop.state, "stop_notified": stop.remote}), encoding="utf-8")
    else:
        log_message(f"EPIM deletion sync: notification via {settings.notify_channel} not delivered, trying again next run")


def reason_not_to_run() -> Outcome | None:
    """Why this run does nothing, asked before the groupware: the plugin's setting "carry deletions over" is off or this
    sync's settings file is missing. None: it may go on. While the plugin itself is off, its background part does not
    run at all."""
    if not load_epim_settings().deletion_sync:
        return Outcome("setting_off")
    if not SETTINGS_FILE.exists():
        return Outcome("not_set_up", {"path": str(SETTINGS_FILE)})
    return None


def run(apply: bool, report: Report) -> Outcome:
    """One run: read the newest backup, plan per entry and, with ``apply``, delete in the groupware and move the
    marker on. Blocks (ssh, the restore, the server); what it says goes to ``report``, its outcome last. While another
    run still goes on, it is skipped. A run that exceeds ``max_deletions`` deletes nothing and carries the
    :class:`Stop` to tell the user about."""
    if not _run_lock.acquire(blocking=False):
        outcome = Outcome("busy")
    else:
        try:
            outcome = _run(apply, report)
        finally:
            _run_lock.release()
    report(f"EPIM deletion sync: {outcome.text('en')}")
    return outcome


def _run(apply: bool, report: Report) -> Outcome:
    not_ready = reason_not_to_run()
    if not_ready is not None:
        return not_ready
    server = groupware()
    if server is None:
        return Outcome("no_groupware")
    settings = load_settings()
    remote = latest_backup(settings)
    if remote is None:
        return Outcome("unreachable", {"host": settings.ssh_host})
    backup_name = Path(remote).name
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    if apply and state.get("backup") == remote:
        return Outcome("processed", {"backup": backup_name})
    report(f"EPIM deletion sync, backup: {backup_name}")

    deleted_after = datetime.fromisoformat(state["deleted_after"]) if "deleted_after" in state else None
    backup, restored = fetch_restored(settings, remote)
    try:
        epim_bin = read_epim(restored, deleted_after)
    finally:
        restored.unlink(missing_ok=True)
        backup.unlink(missing_ok=True)

    def find_event(entry: EpimEntry) -> list[dict[str, Any]]:
        assert entry.start is not None
        day = entry.start.date()
        return server.events(day, day, entry.title)

    plans = {
        "events": (plan_deletions(epim_bin.events, epim_bin.active_events, find_event), server.delete_event),
        "contacts": (plan_contact_deletions(epim_bin.contacts, epim_bin.active_contacts,
                                            lambda name: server.contacts(name)), server.delete_contact),
        "tasks": (plan_task_deletions(epim_bin.tasks, epim_bin.active_tasks,
                                      lambda title: server.tasks(title, None)), server.delete_task),
    }
    for kind, (plan, _delete) in plans.items():
        _report_plan(report, kind, plan)
    total = sum(len(plan.delete) for plan, _delete in plans.values())
    if total > settings.max_deletions:
        return Outcome("stopped", {"total": total, "limit": settings.max_deletions, "backup": backup_name},
                       stop=Stop(settings, state, remote, total))
    if apply:
        for kind, (plan, delete) in plans.items():
            for entry, object_id in plan.delete:
                delete(object_id)
                report(f"deleted {kind}: {entry.start or ''} {entry.title}")
        STATE_FILE.write_text(json.dumps({"backup": remote, "deleted_after": epim_bin.newest.isoformat()}), encoding="utf-8")
    if deleted_after is None:
        return Outcome("first_run", {"backup": backup_name})
    if not apply:
        return Outcome("planned", {"backup": backup_name}, count=total)
    if not total:
        return Outcome("nothing_to_delete", {"backup": backup_name})
    return Outcome("deleted", {"backup": backup_name}, count=total)


async def deletion_sync_task() -> None:
    """The plugin's background part: a run at once, then one every ``EPIM_DELETION_SYNC_INTERVAL_MINUTES`` (read
    anew after each run, so a changed interval counts from the next pause on). A run blocks, so it goes to a thread; a
    stop is told from here, on the server's loop. Each run's end is kept for the settings form (``status_rows``)."""
    _status.ended = False
    log_message("EPIM deletion sync started")
    while True:
        try:
            outcome = await asyncio.to_thread(run, True, log_message)
            if outcome.stop is not None:
                await notify_stop(outcome.stop)
        except Exception as exc:  # noqa: BLE001 — the background part must not end; logged, the next run tries again
            log_exception("EPIM deletion sync failed", exc)
            outcome = Outcome("failed", {"error": str(exc) or type(exc).__name__})
        _status.last_run, _status.outcome = datetime.now().astimezone().isoformat(timespec="seconds"), outcome
        try:
            minutes = load_epim_settings().deletion_sync_interval_minutes
        except Exception as exc:  # noqa: BLE001 — without an interval the part ends, but loudly: logged and in the form
            log_exception("EPIM deletion sync ends: its interval cannot be read", exc)
            _status.ended = True
            return
        await asyncio.sleep(minutes * 60)


def status_rows() -> list[StatusRow]:
    """The settings form's one row of the deletion sync: what it does now (the plugin off, the part ended, a run going
    on, waiting for the next), when its last run ended and how."""
    from ....lib.plugin_registry import is_plugin_enabled
    from . import plugin

    if not is_plugin_enabled(plugin.name):
        state = "state_off"
    elif _status.ended:
        state = "state_ended"
    elif _run_lock.locked():
        state = "state_running"
    else:
        state = "state_waiting"
    result = _status.outcome.text(None) if _status.outcome is not None else _text("no_run_yet", None)
    return [{"state": _text(state, None), "last_run": _status.last_run, "result": result}]


def main() -> int:
    """Show the plan of a run, nothing deleted, the marker untouched, nobody notified."""
    from ....lib.plugin_registry import is_plugin_enabled
    from . import plugin

    if not is_plugin_enabled(plugin.name):
        print(f"EPIM deletion sync: {_text('state_off', 'en')}")
        return 0
    return 1 if run(apply=False, report=print).stop is not None else 0


if __name__ == "__main__":
    sys.exit(main())
