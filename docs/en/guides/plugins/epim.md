# EPIM Plugin

> **Deutsche Version:** [epim.md](../../../de/guides/plugins/epim.md)

**File:** `aifred/plugins/tools/epim/`

Access to an EssentialPIM database (Firebird 2.5, embedded): appointments, contacts, notes, todos and the titles of password entries. Each module is **Off**, **Read** or **Read and write** on its own in the plugin settings; by default calendar, contacts, notes and todos are readable and passwords are off.

## Tools

| Tool | Description | Tier | Offered |
|------|-------------|------|---------|
| `epim_search` | Appointments, contacts, notes, todos, password titles; lists of categories, calendars, todo lists, note trees | READONLY | for readable modules |
| `epim_get` | One appointment, contact, or note with all tabs | READONLY | for readable modules |
| `epim_create` | Create an appointment, contact, note, todo | WRITE_DATA | for writable modules |
| `epim_update` | Change an appointment, contact, note, note tab, todo | WRITE_DATA | for writable modules |
| `epim_delete` | Move to the EPIM trash | WRITE_SYSTEM | for writable modules |

Each tool's entity-type enum lists only the enabled modules; a tool without an enabled module is not offered. The instructions consist of tool fragments (`prompts/<lang>/epim_*.txt`) and module fragments (`prompts/<lang>/modules/<module>.txt`, write rules in `<module>.write.txt`) — the model only sees the rules of the enabled modules.

**Not enabled yet**, until EPIM's own write format is established by a reference recording: creating notes and todos, changing note text, marking todos done, creating or changing password entries. The tool says so explicitly.

## Protecting the database

For every module that is not writable, independent locks apply:

1. Tool and entity type are not offered.
2. The database layer checks the module on every call (`EpimModuleDisabled`, `EpimWriteDisabled`).
3. Every read runs in a read-only transaction that ends right away.
4. With no writable module, the file is in Firebird's `read_only` mode — the engine rejects any change. Saving the settings applies this mode.

Further rules, also for writable modules:

- Every transaction ends with its call (commit or rollback as one unit), with a 10 s lock timeout instead of waiting forever. Database calls run in a worker thread and never block the event loop.
- AIfred connects without EPIM's database triggers (`DB_CONNECT0` would register every session in `CONNECTIONS`). Table triggers run as usual.
- When the file is replaced (a new mirror), the next call reconnects.
- Arguments are parsed strictly: dates only as `YYYY-MM-DD` or `YYYY-MM-DD HH:MM`; unknown fields produce an error instead of vanishing; an end before the start is refused.
- Recurring appointments (EPIM materializes every occurrence as its own row) and entries with sub-entries are not changed or deleted — that is left to EPIM.
- Contact fields: the codec writes only when it understands the stored fields completely and can re-encode them byte-identically; otherwise it refuses. Reads report incompletely stored fields (`field_data_error`).
- Deleting moves the entry to the EPIM trash (`STATUS=1`, `DELETED`), the way EPIM does it.

## EPIM specifics

- EPIM stores "no date" as 1899-12-30 (Delphi's zero date); AIfred returns `null` for it.
- All-day appointments: EPIM's end is the midnight after the last day; AIfred takes and returns the inclusive last day.
- EPIM shows note text from `FORMATEDTEXT` (zlib-compressed RTF); `TEXT` is the plain copy.
- Standard contact fields carry no name in the database; their names live in `contact_fields.py` (established fields only). Date fields hold Delphi day numbers.

## Mirror from Aragon

The working database lives on Aragon (Windows). The script `aragon/push-epim-to-mini.ps1` copies it to the Mini once EssentialPIM is closed (the exclusive open fails otherwise). On the Mini, `install-mirror` rebuilds the copy with a Firebird backup and restore, compares the record count of every table, makes it read-only and atomically replaces the configured file; the previous one stays as `.previous`. With a writable module, `install-mirror` refuses, so AIfred's changes are not overwritten.

## Deletions to the groupware

EPIM's option to delete entries on the other side stays off when syncing with the server: in about every fourth run EPIM loses entries while reading, takes them for deleted on the server and, with the option on, deletes them locally. The server delivers everything.

Without the option a deletion in EPIM does not reach the server. The plugin's background part `epim_deletion_sync` (`deletion_sync.py`) does that part: it reads the newest backup EPIM wrote itself, takes what entered the recycle bin since the last run and deletes it on the server as long as EPIM holds no active entry like it. Events need exactly one non-recurring match with the same title and start, contacts exactly one with the same name (the server may keep no recycle bin for contacts). Tasks often stand on the server as copies in several lists: all with the same title go, but at most one per list. Series and ambiguous matches are only reported. Deletions made on the server are not covered, they stay in EPIM.

It reaches the server only through the core: another plugin offers it as the groupware (hook `groupware`, `lib/groupware.py`; today the appointments, contacts and tasks of Nextcloud), no plugin imports the other. The part runs while the plugin is on, at once at the start and then every `EPIM_DELETION_SYNC_INTERVAL_MINUTES` minutes (default 60, like the hourly systemd timer until Paket 8b). A changed interval counts from the next pause on; the pause going on ends with the old value. With the plugin off it does not run. Only one run goes at a time: when the plugin is switched off and on again during a run, the old one finishes in its thread and the new part's first run is skipped. A run does nothing and says why when the setting "Carry deletions over to the groupware" is off, `data/epim/deletion_sync.json` is missing or no plugin offers a groupware (the cloud's plugin off or not there); only then it asks for the groupware, and if two plugins offer one, it fails with an error. If the interval cannot be read (a broken `settings.json` of the plugin), the part ends with an error in the log and runs again only after switching the plugin off and on or a restart.

The plugin's settings window shows under "Deletion sync" what the sync does now (plugin off, ended, a run going on, waiting), when its last run since AIfred started ended and with which result (deleted, nothing to delete, nothing new, stopped by the brake, not reachable, not set up, setting off, no groupware, skipped, error). Each run's details stand in the log (`logs/aifred_debug.log`).

The sync's settings live in `data/epim/deletion_sync.json` (`ssh_host`, `ssh_port`, `ssh_user`, `backup_dir`, `backup_glob`, `work_dir`, `max_deletions`, `notify_channel`, `notify_recipient`, `stop_subject`, `stop_text`), its marker in `data/epim/deletion_sync_state.json`. Above `max_deletions` a run deletes nothing and tells the user once per backup. With the EPIM machine off the run ends at once without an error, and a backup already processed changes nothing. A deletion reaches the server with the next backup EPIM writes. The plan of a run, without deleting anything, moving the marker or notifying anyone:

```
AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.tools.epim.deletion_sync
```

## Configuration

In the plugin settings (stored in `aifred/plugins/tools/epim/settings.json`):

| Field | Meaning |
|-------|---------|
| `EPIM_DB_PATH` | Path to the `.epim` file |
| `EPIM_MODULE_CALENDAR`, `_CONTACTS`, `_NOTES`, `_TODOS` | `off`, `read` (default) or `write` |
| `EPIM_MODULE_PASSWORDS` | `off` (default), `read` (titles only) or `write` |
| `EPIM_DELETION_SYNC` | `on` (default) or `off`: carry deletions over to the groupware |
| `EPIM_DELETION_SYNC_INTERVAL_MINUTES` | Minutes between two runs of the sync (default 60) |

The embedded Firebird library lives in `lib/firebird25/` (not versioned).

## Maintenance

```
python -m aifred.plugins.tools.epim.maintenance validate FILE
python -m aifred.plugins.tools.epim.maintenance rebuild SOURCE DEST
python -m aifred.plugins.tools.epim.maintenance set-mode FILE read-only|read-write
python -m aifred.plugins.tools.epim.maintenance snapshot FILE OUT.json
python -m aifred.plugins.tools.epim.maintenance diff BEFORE.json AFTER.json
python -m aifred.plugins.tools.epim.maintenance install-mirror INCOMING
python -m aifred.plugins.tools.epim.maintenance make-fixture SOURCE DEST
```

`make-fixture` creates the database for the integration tests (`data/epim/test-fixture.epim`): EPIM's complete schema with triggers and views, but only the lookup tables, no entries.
