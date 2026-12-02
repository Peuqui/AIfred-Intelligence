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
plugin is on, every ``EPIM_DELETION_SYNC_INTERVAL_MINUTES``). The server is the
groupware a plugin offers through the core (``lib.groupware``); with none on, a
run does nothing but say so in the log, as it does while the plugin's setting
"carry deletions over" is off or this file's settings are missing. To see the
plan of a run without deleting anything:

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
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ....lib.config import DATA_DIR
from ....lib.groupware import Groupware, groupware
from ....lib.logging_utils import log_exception, log_message
from . import firebird
from .settings import load_epim_settings

SETTINGS_FILE = DATA_DIR / "epim" / "deletion_sync.json"
STATE_FILE = DATA_DIR / "epim" / "deletion_sync_state.json"
SSH_CONNECTION_FAILED = 255

Report = Callable[[str], None]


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


def reason_not_to_run(server: Groupware | None) -> str | None:
    """Why this run does nothing: the plugin's setting "carry deletions over" is off, this sync's settings file is
    missing, or no plugin offers a groupware (``server`` None). None: it may run. While the plugin itself is off, its
    background part does not run at all."""
    if not load_epim_settings().deletion_sync:
        return "the EPIM plugin's setting for the deletion sync is off"
    if not SETTINGS_FILE.exists():
        return f"not set up, {SETTINGS_FILE} is missing"
    if server is None:
        return "no plugin offers a groupware (appointments, contacts, tasks) to delete in"
    return None


def run(apply: bool, report: Report) -> Stop | None:
    """One run: read the newest backup, plan per entry and, with ``apply``, delete in the groupware and move the
    marker on. Blocks (ssh, the restore, the server); what it says goes to ``report``. A run that exceeds
    ``max_deletions`` deletes nothing and returns the :class:`Stop` to tell the user about."""
    server = groupware()
    reason = reason_not_to_run(server)
    if server is None or reason is not None:
        report(f"EPIM deletion sync does nothing: {reason}")
        return None
    settings = load_settings()
    remote = latest_backup(settings)
    if remote is None:
        report(f"EPIM deletion sync: {settings.ssh_host} not reachable, trying again next run")
        return None
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    if apply and state.get("backup") == remote:
        report(f"EPIM deletion sync: nothing new, {Path(remote).name} is already processed")
        return None
    report(f"EPIM deletion sync, backup: {Path(remote).name}")

    deleted_after = datetime.fromisoformat(state["deleted_after"]) if "deleted_after" in state else None
    if deleted_after is None:
        report("first run: the recycle bin as it stands is the starting point, nothing to delete")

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
        report(f"STOPPED: {total} deletions exceed max_deletions ({settings.max_deletions}), nothing deleted")
        return Stop(settings, state, remote, total)
    if apply:
        for kind, (plan, delete) in plans.items():
            for entry, object_id in plan.delete:
                delete(object_id)
                report(f"deleted {kind}: {entry.start or ''} {entry.title}")
        STATE_FILE.write_text(json.dumps({"backup": remote, "deleted_after": epim_bin.newest.isoformat()}), encoding="utf-8")
    return None


async def deletion_sync_task() -> None:
    """The plugin's background part: a run at once, then one every ``EPIM_DELETION_SYNC_INTERVAL_MINUTES`` (read
    anew after each run). A run blocks, so it goes to a thread; a stop is told from here, on the server's loop."""
    log_message("EPIM deletion sync started")
    while True:
        try:
            stop = await asyncio.to_thread(run, True, log_message)
            if stop is not None:
                await notify_stop(stop)
        except Exception as exc:  # noqa: BLE001 — the background part must not end; logged, the next run tries again
            log_exception("EPIM deletion sync failed", exc)
        await asyncio.sleep(load_epim_settings().deletion_sync_interval_minutes * 60)


def main() -> int:
    """Show the plan of a run, nothing deleted, the marker untouched, nobody notified."""
    from ....lib.plugin_registry import is_plugin_enabled
    from . import plugin

    if not is_plugin_enabled(plugin.name):
        print("EPIM deletion sync does nothing: the EPIM plugin is off")
        return 0
    return 1 if run(apply=False, report=print) is not None else 0


if __name__ == "__main__":
    sys.exit(main())
