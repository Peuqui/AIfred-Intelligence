# Message Hub — Architecture & Implementation Plan

> **Deutsche Version:** [message-hub.md](../../de/architecture/message-hub.md)

**Date:** 2026-03-28
**Status:** Packages 1-5 implemented — e-mail channel ready for testing

---

## Concept

AIfred becomes the central dispatcher for all communication channels.
Each channel (e-mail, Discord, Telegram, Signal) is a plugin with its own identity.
AIfred is an independent participant — it does NOT monitor the user's channels,
but has addresses of its own (its own e-mail account, its own Discord bot, etc.).

---

## Architecture Overview

```
                        ┌──────────────────────────┐
                        │      Message Hub          │
                        │   (Background Workers)    │
                        └────────────┬─────────────┘
                                     │
              ┌──────────────────────┼──────────────────────┐
              │                      │                      │
    ┌─────────▼────────┐  ┌─────────▼────────┐  ┌─────────▼────────┐
    │  IMAP Listener   │  │  Discord Bot     │  │  Telegram Bot    │
    │  (IMAP IDLE)     │  │  (WebSocket)     │  │  (Bot API)       │
    └─────────┬────────┘  └─────────┬────────┘  └─────────┬────────┘
              │                      │                      │
              └──────────────────────┼──────────────────────┘
                                     │
                                     ▼
                          ┌─────────────────────┐
                          │  InboundMessage      │
                          │  (Envelope)          │
                          │  - channel           │
                          │  - channel_id        │
                          │  - sender            │
                          │  - text              │
                          │  - target_agent      │
                          │  - metadata          │
                          └──────────┬──────────┘
                                     │
                          ┌──────────▼──────────┐
                          │   Routing Table     │
                          │   (SQLite)          │
                          │   channel+id → session │
                          └──────────┬──────────┘
                                     │
                          ┌──────────▼──────────┐
                          │   AIfred Engine     │
                          │   (or Sokrates/     │
                          │    Salomo depending │
                          │    on target_agent) │
                          └──────────┬──────────┘
                                     │
                          ┌──────────▼──────────┐
                          │   Outbound Reply    │
                          │   (back through     │
                          │    the same channel)│
                          └─────────────────────┘
```

---

## Envelope Normalization (InboundMessage)

Every incoming message is normalized into a unified format.
The AIfred engine never sees channel-specific details — it takes text in
and gives text out. The channel plugins take care of the rest.

```python
@dataclass
class InboundMessage:
    channel: str            # "email", "discord", "telegram", "freeecho2", "scheduler"
    channel_id: str         # thread ID, channel ID, conversation ID
    sender: str             # e-mail address, Discord user, Telegram user
    text: str               # the actual message content
    timestamp: datetime
    metadata: dict          # channel-specific (subject, attachments, etc.)
    target_agent: str = "aifred"  # which agent should answer?

@dataclass
class OutboundMessage:
    channel: str            # back through the same channel
    channel_id: str         # to the same thread/channel
    recipient: str          # to the same sender
    text: str               # reply text
    media: str | None = None  # optional image (local path or URL) to attach
    metadata: dict          # channel-specific (subject for e-mail, etc.)
```

---

## Routing Table (SQLite)

A simple mapping: which conversation on which channel belongs to which AIfred session.

```sql
CREATE TABLE routes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL,           -- "email", "discord", etc.
    channel_id TEXT NOT NULL,        -- thread ID, channel ID
    session_id TEXT NOT NULL,        -- AIfred session ID
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(channel, channel_id)
);
```

- New message → look up the route → session found? Forward it.
- No route? → Create a new session, store the route.
- Session deleted (moved to the trash)? → Delete the route. On the next message: new session. A session brought back from the trash has no route.

---

## Agent Routing

When a message is addressed to a specific agent, that agent answers.
There is no function per agent: the message runs as a turn of the turn service
(`turn_service.run_turn`, since 07.11.2026 the same as in the Vue chat); this
works for AIfred, Sokrates, Salomo and every custom agent from the agent
configuration. Afterwards `process_inbound()` sets `message.target_agent`.

Detection runs in the turn (`detect_query_intent_and_addressee()`, the same as
in the browser): addressee, language, mode switch. Routing priority (highest wins):

1. `metadata["wake_agent"]` — internal triggers and channels hard-pin the
   agent this way (e.g. the scheduler, see `scheduler.py`, or the FreeEcho.2
   wake word), as `TurnOrigin.pinned_agent`. Detection still runs, but its
   addressee is overridden (only if the wake agent is configured).
2. The addressee the LLM detected in the current message
3. The session's `active_agent` (sticky from the previous turn; every address
   and every pinned agent becomes the new one)

When the session is in a multi-agent mode, several agents speak; the channel
gets every contribution of the turn in order, each with "— Name —"
(`outbound_text`; Peuqui 07.11.2026: whoever wants a debate wants to hear it).
A speaking channel also gets each contribution with its speaker and bubble
(`OutboundMessage.parts`, `outbound_parts`): FreeEcho.2 reads each in its agent's
voice, with a pause at each change of speaker (`SPEAKER_CHANGE_PAUSE_MS`), and
every bubble keeps what was spoken of it. A mode switch's confirmation is spoken
by the agent addressed, an announcement by AIfred. An agent switched off does not answer, nor does another in
its place. A text AIfred builds itself as a task (a scheduled job, an alert:
`InboundMessage.task`) skips the detection: it holds no person's words, its
agent is pinned, it speaks the interface's language (07.11.2026: a job's
template read as "switch to the standard mode", the job delivered only the
confirmation).

---

## Auto-Reply Toggle

- Default: **OFF** (`auto_reply` in `settings.json` → `channel_toggles`)
- Toggle per channel in the Plugins tab of the settings page (see
  [Activation](#activation)). It is only shown for channels without
  `always_reply` — currently e-mail. Discord, Telegram and FreeEcho.2 declare
  `always_reply = True` and always reply (no toggle).
- When ON: AIfred replies immediately and automatically via the channel
  (`plugin.send_reply()`)
- When OFF: the reply is generated and stored in the session, but not sent

---

## User Assignment

AIfred is a **single-owner system** as far as the Message Hub is concerned:
- All incoming messages land in sessions belonging to the **operator** (owner)
- AIfred monitors the owner's mailbox, not the mailboxes of other users
- If somebody sends the owner an e-mail, it is a message to the owner
- Multi-user routing (separate sessions per user) is a topic for the future

AIfred does have a user system (accounts.json, whitelist, session-owner binding),
but for the Message Hub only the primary user matters for now.

---

## Allowlist / Security

- Configurable per channel: who is allowed to contact AIfred?
  - E-mail: `EMAIL_ALLOWED_SENDERS` — addresses or `@domain`; empty = nobody,
    `*` = everyone
  - Telegram/Discord: numeric user IDs; empty = nobody, `*` is blocked
- Unknown senders are ignored (only logged, no reply)
- Extensible later: a pairing mechanism like OpenClaw

---

## Implementation Packages

### Package 1: Background worker infrastructure + envelope ✅
- [x] `aifred/lib/message_hub.py` — worker management (register, start, stop)
- [x] `aifred/lib/envelope.py` — InboundMessage / OutboundMessage dataclasses
- [x] Lifecycle: start with the app, stop on shutdown (lifespan of the server, `message_hub_lifespan` in `lib/server_startup.py`)
- [x] Logging into the existing debug log

### Package 2: Routing table ✅
- [x] `aifred/lib/routing_table.py` — SQLite-based
- [x] CRUD: get_route(), set_route(), delete_route(), delete_routes_for_session()
- [x] Auto-cleanup when a session is deleted (`session_trash.py` calls
  `delete_routes_for_session()` when it moves the session to the trash)

### Package 3: IMAP IDLE listener ✅
- [x] `aifred/plugins/channels/email_channel/` — IMAP IDLE for push notifications
- [x] Detect incoming mail (In-Reply-To header for thread matching)
- [x] UID-based detection of new mail
- [x] Auto-reconnect on connection errors
- [x] Registered with the Message Hub as a worker
- [x] Allowlist check (who is allowed to mail?) — `EMAIL_ALLOWED_SENDERS`

### Package 4: Processing pipeline + auto-reply ✅
- [x] `aifred/lib/message_processor.py` — bridge between hub and engine
- [x] Incoming message → routing table → create/find session
- [x] Call the AIfred engine directly (call_llm)
- [x] Send the reply via SMTP (when auto-reply is ON)
- [x] Update the session with the conversation (update_chat_data)
- [x] Agent routing (Sokrates/Salomo when addressed in the text)
- [x] Config: MESSAGE_HUB_OWNER (auto-reply later moved to `channel_toggles`)

### Package 5: Settings & UI ✅
- [x] Toggles persisted in `settings.json` → `channel_toggles` (`monitor`,
  `listener`, `auto_reply` per channel) instead of the originally planned
  config keys MESSAGE_HUB_ENABLED, EMAIL_MONITOR_ENABLED, AUTO_REPLY_*
- [x] "Channels" section in the Plugins tab of the settings page
  (`aifred/ui/agent_editor/plugins.py`)
- [x] Toggle per channel: plugin on/off, monitor on/off, auto-reply on/off
- [x] Allowlist configuration (credentials page via the gear icon)

### Package 6: Additional channels
- [x] Discord bot plugin (`plugins/channels/discord_channel/`)
- [x] Telegram bot plugin (`plugins/channels/telegram_channel/`)
- [x] FreeEcho.2 voice channel (`plugins/channels/freeecho2_channel/`)
- [x] Auto-discovery + registration via `plugin_background.sync_background_parts()` (at start and after every switch)
- [ ] Cross-channel routing

---

## Voice routes (FreeEcho.2)

A wake word can lead to an external service instead of the LLM pipeline (e.g. "Hallo Orc" → Agent-Orc).
`voice_routes.json` in the FreeEcho.2 plugin (local to the machine, template `voice_routes.example.json`) maps the
agent name of the wake frame to a target (`label`, the readable name of the service, `url`, `token_file`,
`timeout_seconds`); it is edited in the settings of the FreeEcho.2 plugin as a table (Service, Name, URL, Token file,
Timeout), `voice_routes.save_voice_routes` validates like `load_voice_routes` and writes the file atomically, a change
applies from the next utterance. The name `intercom` belongs to the intercom (see below) and is refused as a route.
After speech recognition `_route_voice` sends `room`, `text` (the text AFTER the wake word), `route` (the route's name,
so the target can report it back with its announcements), `wake` (the wake phrase from the field `phrase` of the wake
frame; it is set only there, the target names it in its announcements) and the puck's recording unchanged (`audio`,
WAV, 16 kHz, mono, 16 bit) as multipart/form-data by `POST` with the bearer token from the token file, and closes the
round at the puck with `done` (`reason=routed_to_<name>`). On any error, a wake frame without `phrase` too: log it
loudly, `reason=route_failed`, NO fallback to the LLM pipeline.

The exchange is documented like on the other channels, but in a session of its own per room and route (title
"FreeEcho.2 <room> · <service>" with the route's `label`, written once when it is created; routing key
`voice:<route>:<room>`, `routing_table.channel_route_key`), not in the room's session, so that AIfred's own
conversation does not read the dialogue with the target as context; the recording with the debug lines of the speech
recognition goes there too (`message_processor.record_routed_voice_turn`): chat history (who said what, where it went,
what came back) AND llm_history (user message in the external-message fence, outcome as an autonomous event). The
outcome is a sentence in the channel's language (`voice_route_outcome_<action>`). Announcements through
`POST /api/audio/announce` with the field `route` land in that same route session via `record_autonomous_turn`,
without `route` in the room's session.

---

## Intercom between the pucks (FreeEcho.2, `intercom.py`)

An intercom without a language model: the user speaks into one puck, the recording plays as an announcement in another
room. Set up at the puck: a wake word of its own ("Hallo Durchsage") with the agent name `intercom`
(`INTERCOM_AGENT`); AIfred recognises the intercom by this name in the wake frame alone, before the voice routes.

After speech recognition the first words name the target, a leading filler word is skipped ("an Küche, das Essen ist
fertig"; the filler words per language are `intercom_filler_words` in the i18n):

- the room name of a known puck (rooms come from the register frame; `_known_rooms` holds every room that registered
  since AIfred started, also while its puck is off), never the caller's own room;
- a room of **another channel** that can play recordings (e.g. the doors of the Portal channel): by its name only, never
  through "all" (an announcement "to all" must not sound out at the front door). The core asks for the names
  (`message_processor.recording_rooms_of_other_channels`, see below), the plugin knows none of those channels; if a puck
  room has the same name, the puck wins;
- "alle" / "all": every other known room (pucks only);
- "Antwort" / "reply": the room that last sent this room an intercom message, unless that is longer ago than the reply
  window (setting "Intercom: 'reply' works for this long", default 10 min); otherwise the calling puck says "There is
  nothing to answer".

The name is compared by letters and by sound (`lib/name_matching.py`: Kölner Phonetik, the same method as the agent
addressing in Agent-Orc, not imported); the first one to three words count as the name ("Buero Puck 2"), from the
setting "minimum similarity of the spoken room name" (default 0.75) it is a match. An unknown room is reported with the
word heard ("Room Keller not found"), and nothing plays.

Rooms of other channels (`intercom.other_rooms`: room → channel) are not probed, the probe is for pucks. In mode
`recording`, `intercom.play_in_other_rooms` plays the trimmed WAV there through `message_processor.play_recording_in_room`
(the puck's recording, 16 kHz; the other channel converts it itself; `reply_to` names the sender's channel and room, so a
channel that listens afterwards can give its answer back there); in mode `voice` the text goes through
`announce_to_channel` to the other channel, and **only the message**, without "Announcement from <caller's room>": whoever
stands outside should not hear which room of the house is speaking. When delivery there fails (camera not reachable,
room removed meanwhile, channel off), the room counts as not reached and the feedback names it with the unreachable ones;
a room of another channel is remembered for "reply" only once its channel plays the answer back there (see below). In
mode `recording` the entry in the chat "Intercom" is made only if the recording played somewhere.

**Back and forth with a channel that listens** (e.g. the Portal's door, "Intercom with the puck" in its docs): when the
other channel can play recordings (`plays_recordings`), FreeEcho.2 also plays its recording in a puck room
(`FreeEchoChannel.play_recording`, the same path as an intercom message in a target room: converted to the puck's PCM,
into the alert queue, with the start and end tone of the plugin setting). When the recording came with `reply_to`, the
room remembers the other room as its last caller (`intercom.remember_callers`, the same reply window): "Hallo Durchsage,
Antwort, …" at the puck then goes back to it — the other channel is never named, its room arrives as (channel, room)
with the recording. FreeEcho.2 itself does not listen after a foreign recording; listening and answering are the other
channel's business.

Reachability: before sending, `_shared.probe_room` probes every target room of the pucks in parallel (a WebSocket PING; the puck's
PONG answers the probe, at most `FREEECHO2_PROBE_TIMEOUT_S`). Only the reachable rooms get the message, are remembered
and documented in the chat; the feedback names the others ("Küche not reachable", with "all": "sent to all, Bad not
reachable"). The server also drops dead connections itself: the puck pings every 10 s; when no frame arrives for
`FREEECHO2_SILENT_DISCONNECT_S` (30 s), `_handle_ws` clears the room (`_devices` etc., `_known_rooms` stays) and only
then closes the half-open socket. The read loop answers the puck's PINGs itself (`autoping=False`).

How the message plays in the target room is a plugin setting (`FREEECHO2_INTERCOM_PLAYBACK`, read by
`_shared.intercom_playback_mode`, an unknown value is a loud error):

- `recording` (default): the user's own recording (their voice, the room name at its start stays in);
- `voice`: the recognised text ("Announcement from <calling room>: <text>", text `intercom_spoken`), spoken in the
  voice of the row "Announcements" (Audio page). `intercom.speak_in_rooms` sends it per room through
  `announce_to_channel` (sender `intercom_sender()`: no agent, named like the chat "Intercom"), i.e. with the same
  metadata as an announcement into rooms (kind "notification", start and end tone per plugin setting, the room's
  alert queue). It counts as sent only where the delivery did not fail; a room where it failed is listed among the
  unreachable ones in the feedback. A failure of the speech output is not reported back (`send_reply` only logs it).

Trimming is the same in both modes: `intercom.trim_to_speech` trims the recording in place to the speech. The STT-Suite reports on request (`speech_span`, for the intercom only) the start of the first and the
end of the last word (`Transcription.speech`); the recording keeps `FREEECHO2_INTERCOM_SPEECH_LEAD_S` before and
`FREEECHO2_INTERCOM_SPEECH_TRAIL_S` after it (config.py of the plugin); the puck's own "ping" and the silence at the edges are gone.
In mode `recording` `intercom.play_in_rooms` converts the puck's 16 kHz WAV with `speech_synthesis.convert_to_pcm`
to the pucks' PCM and puts it into the target room's alert queue (`enqueue_alert`, kind "notification", start and end
tone per plugin setting): the same queue as every announcement, it waits for a running answer or music. The caller
hears a short feedback through `announce_to_channel` (sent to <room> / to all, room not found, nothing to answer;
texts `intercom_*` in the channel's language), spoken in the voice "Announcements" (a sender without an agent: the
voice belongs to the sender), and the round at the puck closes with `done` (`reason=intercom_sent`,
`intercom_unreachable`, `intercom_room_not_found`, `intercom_nothing_to_answer`, `intercom_no_other_room`).

Every message sent is documented in ONE chat "Intercom" for all rooms (channel `intercom`, a side channel of the plugin:
`FreeEchoChannel.side_channels` with emoji 📣 and name, routing key `intercom/rooms`): an entry "<from> → <to>" with the recognised text and, to
listen to, what played in the target room. In mode `recording` that is the trimmed recording, put on the entry after it
went into the alert queue (`intercom.keep_recording`). In mode `voice` it is the spoken version: the entry is made first
(field `voice` = the announcement voice), and `speak_in_rooms` gives it to the first delivery that does not fail
(`session_id` and `bubble` to `announce_to_channel`); that reading keeps what it spoke there at its end
(`speech_synthesis.keep_spoken_audio`). The other rooms speak without the entry, so with "all" too it carries exactly one
version. If the text reaches no room, the entry stays without audio (logged), like an announcement that did not arrive
(`announce_into_rooms`). Chat history only: neither this chat's `llm_history` nor a room's gets anything, there is no
turn of a language model. The session's channel id decides nothing about delivery; it only sets the emoji and the
name in the list.

Stage 2 (not built): a conversation in both directions at once (duplex), the puck sends audio continuously and the
server passes it live to the target room. What is missing is a live stream from puck to puck (today only the recording
after the wake word and playback through the alert queue).

---

## Design Principles

- Envelope normalization (InboundMessage/OutboundMessage)
- Own identity per channel (no reading along in user accounts)
- Allowlist/security as a first-class feature
- Mention gating in groups (Discord: only react to @AIfred)

---

## Setup & Workflow

### Prerequisites

1. **E-mail credentials** are read from environment variables. Usually
   you enter them on the credentials page (gear icon in the e-mail row, see
   [Activation](#activation)): saving writes the password and
   `EMAIL_ENABLED=true` to `.env`, the other fields to
   `aifred/plugins/channels/email_channel/settings.json` (loaded into the
   environment at boot, takes priority over `.env`). Setting them directly in
   `.env` works as well:
   ```
   EMAIL_ENABLED=true
   EMAIL_IMAP_HOST=imap.example.com
   EMAIL_IMAP_PORT=993
   EMAIL_SMTP_HOST=smtp.example.com
   EMAIL_SMTP_PORT=587
   EMAIL_USER=aifred@example.com
   EMAIL_PASSWORD=secret
   EMAIL_FROM=aifred@example.com
   EMAIL_ALLOWED_SENDERS=you@example.com, @family.example
   EMAIL_SENT_FOLDER=Gesendet   # optional, this is the default
   ```
   Without `EMAIL_ALLOWED_SENDERS` every mail is blocked (empty = nobody).

2. **Message Hub owner** (required, set by `scripts/install-all.sh` with the
   first user):
   ```
   MESSAGE_HUB_OWNER=yourname
   ```
   The AIfred account that owns the sessions the hub creates and counts as
   owner for scheduler and webhook runs. AIfred refuses to start without it.

### Activation

1. Start AIfred (or restart it if you edited `.env` by hand)
2. In the web UI: menu icon (☰, top right) → **Settings** → tab **Plugins**
   → section **Channels** → row **Email**: switch ON (if the plugin is not
   configured yet, the credentials page opens)
3. Below it: **Monitor: ON** (starts the IMAP IDLE listener)
4. Optional: **Auto-Reply: ON** (appears only once Monitor is ON; AIfred answers automatically by e-mail)

### Flow: Incoming E-Mail

```
New e-mail in the mailbox
  │
  ▼
IMAP IDLE listener detects the new UID
  │
  ▼
E-mail is fetched → InboundMessage (envelope)
  ├── channel: "email"
  ├── channel_id: Message-ID / In-Reply-To (thread)
  ├── sender: sender address
  ├── text: body (max 10,000 characters)
  └── metadata: subject, Message-ID, references
  │
  ▼
Sender gate: allowlist (EMAIL_ALLOWED_SENDERS), SPF/DKIM/DMARC "fail",
auto-generated mail (RFC 3834) → dropped, only logged
  │
  ▼
Routing table (SQLite): thread known?
  ├── YES → load the existing session
  └── NO  → create a new session (owner = MESSAGE_HUB_OWNER)
  │
  ▼
The server's turn: turn_service.run_turn() (the same as in the Vue chat)
  ├── the session at once: chat history "[Email] sender — subject" + body
  │   (channel name in the UI language, build_user_chat_content()),
  │   LLM history: the text wrapped in <external_message>
  ├── intent, agent routing: "Sokrates, ..." → Sokrates answers
  ├── model, context, temperature, thinking per agent from settings.json
  └── the reply (or replies) as bubbles, the session's multi-agent mode applies
  │
  ▼
Auto-reply active?
  ├── YES → send via SMTP (Re: subject, In-Reply-To header)
  └── NO  → visible in the session only
```

### Flow: Toggling the Monitor at Runtime

The e-mail monitor can be switched on/off from the UI **without a restart**:

- **Switching on:** the worker is registered + an asyncio task is started
- **Switching off:** the worker is deregistered + the task is cancelled
- **Persistence:** the setting is stored in `settings.json` and
  automatically active again on the next app start

### Database

The routing table lives in `data/message_hub/routing.db` (SQLite).
It is created automatically on first access.

---

## Module Overview

| Module | File | Purpose |
|--------|------|---------|
| Envelope | `aifred/lib/envelope.py` | InboundMessage / OutboundMessage dataclasses |
| Message Hub | `aifred/lib/message_hub.py` | worker lifecycle (register, start, stop) |
| Routing Table | `aifred/lib/routing_table.py` | SQLite: (channel, channel_id) → session_id |
| IMAP Listener | `aifred/plugins/channels/email_channel/__init__.py` | IMAP IDLE, detects new mail (IMAP/SMTP helpers in `client.py`) |
| Processor | `aifred/lib/message_processor.py` | session management, engine call, auto-reply |
| Lifespan | `aifred/aifred.py` | startup/shutdown hook + worker registration |
| Settings | `aifred/state/_settings_mixin.py` | UI toggles + persistence |
| UI | `aifred/ui/agent_editor/plugins.py` | channel toggles (listener, auto-reply) in the Plugins tab |
| Config | `aifred/lib/config.py` | MESSAGE_HUB_OWNER (auto-reply comes from `channel_toggles` in `settings.json`) |
| i18n | `aifred/lib/i18n/` | translations (DE/EN, `de.json` / `en.json`) |

---

## Dependencies

No new system dependencies for packages 1-5.
- `sqlite3` — Python standard library
- `imaplib` — Python standard library
- `smtplib` — Python standard library (already in use)
- `asyncio` — Python standard library

For later packages:
- `discord.py` — Discord bot (pip install)
- `python-telegram-bot` — Telegram bot (pip install)
- `signal-cli-rest-api` — Signal (Docker container)
