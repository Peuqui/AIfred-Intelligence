# Google Suite Plugin

> **Deutsche Version:** [google-suite.md](../../../de/guides/plugins/google-suite.md)

**Files:** `aifred/plugins/tools/google_suite/`

Google Calendar, Contacts, Tasks, and Drive via OAuth 2.0. Orchestrator plugin with four services, each off, read only, or read and write. Requires a one-time OAuth flow in Google Cloud Console. The OAuth mechanism (token storage, auto-refresh, API endpoints) is described in [oauth.md](oauth.md).

## Setup

1. [Google Cloud Console](https://console.cloud.google.com/) → New project → **APIs & Services** → **Credentials** → **Create Credentials** → OAuth 2.0 Client ID (type: **Web application**)
2. Enable the following APIs: **Google Calendar API**, **People API**, **Tasks API v1**, **Google Drive API**
3. Add to **Authorized redirect URIs**:
   ```
   https://example.com:8443/api/oauth/google/callback
   ```
4. Add credentials to `.env`:
   ```
   GOOGLE_CLIENT_ID=1234567890-abc.apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=GOCSPX-...
   ```
5. Choose a level per service in the plugin settings (Plugin Manager → gear; default: all four "Read"), save
6. In the same window **Connect to Google** → Google login → consent → done. AIfred requests the permissions of the services switched on.

The plugin brings its provider itself (`aifred/plugins/tools/google_suite/oauth.py`, reported as `oauth_provider`); `GET /api/plugins/google_suite/oauth-link?origin=…` gives the sign-in page with the permissions of every service switched on, `GET /api/plugins/google_suite/form` reports whether rights are missing (`rights_missing`).

## Services and levels

`aifred/plugins/tools/google_suite/settings.json` (written by the settings window):
```json
{
  "GOOGLE_MODULE_CALENDAR": "read",
  "GOOGLE_MODULE_CONTACTS": "read",
  "GOOGLE_MODULE_TASKS": "read",
  "GOOGLE_MODULE_DRIVE": "read"
}
```

Each service is `off`, `read` or `write` (shared building block `aifred/lib/plugin_modules.py`, as for EPIM and Nextcloud). An unknown value makes saving fail instead of silently counting as some level.

AIfred enforces the level itself, not Google:

- **Off:** no tools, no permission at Google; Drive off also removes Drive from the documents page.
- **Read:** only the read tools (`READ_TOOL_NAMES` in the service's `tools.py`). The writing ones are not in the toolkit; if the model calls one anyway, execution refuses it as an unknown tool. Drive on the documents page: browse, preview and download, no upload, and the source refuses `upload()`.
- **Read and write:** all tools of the service, uploads to Drive.

At Google, AIfred requests the full right for every service switched on, whatever its level:

| Service | Permission at Google |
|---------|----------------------|
| Calendar | `calendar` |
| Contacts | `contacts` |
| Tasks | `tasks` |
| Drive | `drive` |

`userinfo.email` and `userinfo.profile` are always added.

**Changing a level:** any time, without reconnecting — between "Read" and "Read and write" nothing changes at Google. Reconnecting is only needed when a service is switched on that Google has not consented to yet (`oauth_grant_current()`: every service switched on needs its right, further rights do no harm). Until then the plugin is off, and the settings window shows the hint "Permissions for the services switched on are missing" and **Connect to Google** again. To withdraw a right from Google completely, remove the access in the Google account overview (Security → third-party access) and reconnect with the services you want.

## Calendar Tools

**File:** `aifred/plugins/tools/google_suite/calendar/tools.py`

| Tool | Description | Tier |
|------|-------------|------|
| `google_calendar_list_events` | List events within a time range | READONLY |
| `google_calendar_create_event` | Create a new event | WRITE_DATA |
| `google_calendar_update_event` | Update an existing event (only provided fields) | WRITE_DATA |
| `google_calendar_delete_event` | Delete an event | WRITE_DATA |
| `google_calendar_list_calendars` | List all calendars of the user | READONLY |

**Timestamps:** RFC 3339 format, e.g. `2026-04-22T10:00:00+02:00` or `2026-04-22T08:00:00Z`

### Parameters `google_calendar_list_events`

| Parameter | Required | Description |
|-----------|----------|-------------|
| `start` | Yes | Start time (RFC 3339) |
| `end` | Yes | End time (RFC 3339) |
| `calendar_id` | No | Calendar ID (default: `primary`) |
| `max_results` | No | Maximum number of results (default: 20) |

### Parameters `google_calendar_create_event`

| Parameter | Required | Description |
|-----------|----------|-------------|
| `title` | Yes | Event title |
| `start` | Yes | Start time (RFC 3339) |
| `end` | Yes | End time (RFC 3339) |
| `calendar_id` | No | Calendar ID (default: `primary`) |
| `description` | No | Description |
| `location` | No | Location |
| `attendees` | No | Comma-separated email addresses |

### Parameters `google_calendar_update_event`

| Parameter | Required | Description |
|-----------|----------|-------------|
| `event_id` | Yes | Event ID (from `list_events`) |
| `calendar_id` | No | Calendar ID (default: `primary`) |
| `title` | No | New title |
| `start` | No | New start time (RFC 3339) |
| `end` | No | New end time (RFC 3339) |
| `description` | No | New description |
| `location` | No | New location |

## Contacts Tools

**File:** `aifred/plugins/tools/google_suite/contacts/tools.py`

| Tool | Description | Tier |
|------|-------------|------|
| `google_contacts_list_all` | Retrieve all contacts (paginated) | READONLY |
| `google_contacts_list_groups` | List all contact groups/labels | READONLY |
| `google_contacts_list_by_group` | Retrieve all contacts in a group | READONLY |
| `google_contacts_search` | Search contacts by name or email | READONLY |
| `google_contacts_create` | Create a new contact | WRITE_DATA |
| `google_contacts_update` | Update an existing contact (only provided fields) | WRITE_DATA |
| `google_contacts_delete` | Delete a contact | WRITE_DATA |

**Resource names:** Format `people/c123456789` — returned by `google_contacts_search`, required for update/delete.

### Parameters `google_contacts_search`

| Parameter | Required | Description |
|-----------|----------|-------------|
| `query` | Yes | Search term (name or email) |
| `max_results` | No | Maximum results (default: 10) |

### Parameters `google_contacts_create`

| Parameter | Required | Description |
|-----------|----------|-------------|
| `display_name` | Yes | Full name |
| `email` | No | Email address |
| `phone` | No | Phone number |
| `organization` | No | Company / organisation |
| `notes` | No | Notes |
| `group` | No | Group name (e.g. `Family`) |

### Parameters `google_contacts_update`

| Parameter | Required | Description |
|-----------|----------|-------------|
| `resource_name` | Yes | Resource name from `google_contacts_search` |
| `display_name` | No | New name |
| `email` | No | New email |
| `phone` | No | New phone number |
| `organization` | No | New organisation |
| `notes` | No | New notes |
| `group` | No | Assign to group |

## Example Usage

> "What do I have on my calendar tomorrow?"

AIfred calls `google_calendar_list_events(start="2026-04-23T00:00:00+02:00", end="2026-04-23T23:59:59+02:00")`.

---

> "Create an appointment Friday 3pm dentist"

AIfred calls `google_calendar_create_event(title="Dentist", start="2026-04-25T15:00:00+02:00", end="2026-04-25T16:00:00+02:00")`.

---

> "What is the email address of John Doe?"

AIfred calls `google_contacts_search(query="John Doe")`.

---

> "Show all contacts in the group Family"

AIfred calls `google_contacts_list_by_group(group_name="Family")`.

---

> "Search my Drive for the project plan"

AIfred calls `google_drive_search(query="project plan")`.

## Tasks Tools

**File:** `aifred/plugins/tools/google_suite/tasks/tools.py`

| Tool | Description | Tier |
|------|-------------|------|
| `google_tasks_list_tasklists` | List all task lists | READONLY |
| `google_tasks_list` | Retrieve tasks from a list | READONLY |
| `google_tasks_create` | Create a new task | WRITE_DATA |
| `google_tasks_update` | Update a task | WRITE_DATA |
| `google_tasks_complete` | Mark a task as done | WRITE_DATA |
| `google_tasks_delete` | Delete a task | WRITE_DATA |

## Drive Tools

**File:** `aifred/plugins/tools/google_suite/drive/tools.py`

| Tool | Description | Tier |
|------|-------------|------|
| `google_drive_list_files` | List the contents of a folder inside the agent folder (without `folder_id`: the agent folder itself) | WRITE_DATA |
| `google_drive_search` | Full-text search inside the agent folder | WRITE_DATA |
| `google_drive_get_file` | Read a text file, also in portions by line (Google Docs → plain text, Sheets → CSV) | WRITE_DATA |
| `google_drive_create_file` | Create a new text file with content | WRITE_DATA |
| `google_drive_update_file` | Overwrite file content | WRITE_DATA |
| `google_drive_delete_file` | Permanently delete a file (no trash) | WRITE_SYSTEM |
| `google_drive_create_folder` | Create a new folder | WRITE_DATA |
| `google_drive_move_file` | Move a file to a different folder | WRITE_DATA |

The read tools are deliberately `WRITE_DATA`: they expose private Drive content and
therefore stay blocked for external channels (email, Discord, Telegram). Which tools the
"Read" level offers is therefore decided by `READ_TOOL_NAMES`, not by the tier. `google_drive_get_file` has no size limit: the
file passes through as a stream and only the chosen range of lines stays in memory
(`lib/line_window.py`). Binary files are refused.

## Agent Folder

**File:** `aifred/plugins/tools/google_suite/drive/agent_folder.py`

The agents work in **one** Drive folder only. Its name is the setting
`GOOGLE_DRIVE_AGENT_FOLDER` (plugin settings, default `AIfred-Intelligence`); the
folder is looked up directly under "My Drive" and created on first access if missing.

- **Free inside:** read, write, move, delete and create subfolders — in the agent folder and all its subfolders.
- **Never the folder itself:** the tools refuse to change, move or delete the agent folder.
- **Nothing outside:** any `file_id` or `folder_id` outside the agent folder is rejected with an error. Without `folder_id` the agent folder applies. Search returns only hits from inside.
- The boundary is resolved on every toolkit build; a renamed setting or a folder created meanwhile counts from the next turn.
- If "My Drive" holds several folders of that name the boundary is ambiguous and the tools report an error; so do they for an empty setting value.
- The user's **documents page** does not go through this boundary: it sees the whole Drive (see below).

## Drive on the Documents Page

**Files:** `aifred/lib/document_sources.py`, `aifred/plugins/tools/google_suite/drive/source.py`, `aifred/lib/file_areas.py`, `aifred/lib/source_ops.py`, `aifred/lib/api/files.py`

With Drive at least on "Read" and Google connected with the Drive right, the
documents page shows a second source, "Google Drive", next to the local folder
(choice at the top). It is a live view, not a mirror of the Drive. The page shows it like every
source in the file browser (VueFinder) as the area `source-google_drive`; the preview of the file clicked stands beside it on the right.

| Function | Behaviour |
|----------|-----------|
| Browsing | Open folders, the file browser's path bar. The view starts at "My Drive" |
| Search | The file browser's search field, searches the whole Drive by file name and full text (at most 100 hits, by relevance) |
| Preview | A click on a file shows it on the right: text, Markdown, tables, image, PDF, HTML page (sandboxed), audio and video; "Open in a new tab" is next to it. The source delivers the file as a stream (`/api/files/source-google_drive/preview` and `/text`) |
| Download | The file browser's context menu; the file is streamed; an HTML page is put together with the libraries it loads into one standalone file (`GET /api/files/source-google_drive/download`, login cookie). 404 for an unknown source, 502 if the source fails |
| Export | Google's own formats have no file and are exported: Docs → `.docx`, Sheets → `.xlsx`, Slides → `.pptx`, Drawings → `.pdf`. Other Google formats and folders cannot be downloaded |
| Upload | Only with Drive on "Read and write": the file browser's upload goes into the currently open Drive folder (root: "My Drive"), any kind of file, and indexes nothing. On "Read" there is no upload and the source refuses `upload()` |
| Indexing | Context menu "Index" per file or folder, as for every source; the icon shows how many sections of the file are in the index |

Not available for Drive: creating folders, renaming, moving, copying and deleting. Drive
satisfies only the `DocumentSource` protocol, not `EditableDocumentSource` (see below); the
file browser therefore does not offer these actions at all.

### Architecture: Document Sources

The documents page knows no plugins. A tool plugin offers a source through the optional
attribute `document_source` (an object satisfying the `DocumentSource` protocol in
`aifred/lib/document_sources.py`, or `None` while it offers none). `document_sources()`
collects them from the enabled, available plugins; a disabled plugin simply offers no
source (plugin atomicity, the core imports no plugin). Every source is an area of the file API (`source-<key>`,
`file_areas.file_area`); its work is done by `SourceOps` (`aifred/lib/source_ops.py`), and `source_actions` derives the
allowed actions from what the source itself can do.

| Part | Purpose |
|------|---------|
| `key`, `label(lang)` | stable id (`google_drive`) and name in the source choice |
| `writable` | `False`: no upload (and no changes), `upload()` refuses |
| `list_folder(folder_id)` | folder contents; folders are addressed by id, `""` = root |
| `search(query)` | search across the whole source |
| `download(file_id)` | streamed download (`SourceDownload`) |
| `upload(folder_id, name, data, mime)` | upload a file (only when `writable`) |

Besides, the protocol `EditableDocumentSource` for a source that can also change what it holds: `create_folder`,
`rename`, `delete`, `move`, `copy`, each answering with the id the item has afterwards. If the source has these methods and is
`writable`, the file browser offers the actions (Nextcloud: all of them), otherwise not; the core keeps no list of the sources
that can. The search index follows rename and move and loses the sections on delete.

Sources raise only `DocumentSourceError` (a message for the user, HTTP 502).
The page's store (`frontend/src/stores/documents.ts`) remembers the chosen source; listing and changes go through
the file browser. A further source (e.g. Nextcloud) therefore needs only a plugin with `document_source`.

### Parameters `google_drive_search`

| Parameter | Required | Description |
|-----------|----------|-------------|
| `query` | Yes | Search term or Drive query syntax (e.g. `name contains 'Report'`) |
| `page_size` | No | Maximum results (default: 20) |

### Parameters `google_drive_create_file`

| Parameter | Required | Description |
|-----------|----------|-------------|
| `name` | Yes | Filename with extension (e.g. `note.txt`) |
| `content` | Yes | File content |
| `folder_id` | No | Target folder ID (optional) |
| `mime_type` | No | MIME type (default: `text/plain`) |
