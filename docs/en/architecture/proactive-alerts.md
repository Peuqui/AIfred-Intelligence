# Proactive Alert Pipeline

> **Deutsche Version:** [proactive-alerts.md](../../de/architecture/proactive-alerts.md)

Status (2026-09-25): **implemented** (packages 1–5). Vigilantia is the first
producer; Telegram (text + photo) and FreeEcho.2 (chime + voice) are
implemented sinks, and any other channel plugin can be picked as a sink.
Rules are maintained in the Vigilantia settings (rule UI).

AIfred should speak up on its own when something important happens —
not only when asked. Instead of a camera-specific "notifier", we
build a **generic, pluggable pipeline**: Vigilantia is just the first
*producer*, Telegram just the first *sink*. If the core is agnostic,
each additional producer/channel costs almost nothing.

## Architecture in one sentence

Any **producers** emit a neutral **`AlertEvent`** to a
central **dispatcher**; a **rule engine** decides (matching,
dedup, quiet hours) which **sinks** (channel plugins) it goes to; the sinks deliver
proactively. The core knows nothing concrete — producers and sinks plug in.

```
Producer (vigilantia, system, scheduler, …)
        │  emit(AlertEvent)
        ▼
   Dispatcher  ──►  Rule engine  ──►  Throttle (dedup per happening + quiet hours)
        │
        ▼
   Sinks (channel plugins: telegram, discord, email, freeecho2, …)
```

## The fixed core (`aifred/lib/alert_bus.py`)

Stays small forever and producer/channel-agnostic.

- **`AlertEvent`** — neutral dataclass, the producer interface (since 5c-2c, 01.12.2026):
  - `producer` (the producer's name, e.g. `"vigilantia"`; also the channel of its alerts' sessions), `category` (what
    happened, in the producer's words; rules filter on it), `source_id` (where), `severity`
    (`"info" | "warning" | "critical"`),
  - `title`, `body` (display text),
  - `dedup_key` (throttle axis, see below),
  - `attachments` (list of `envelope.Attachment(path, label)`: the files that go out with it, in display order,
    each with the label its producer gives it; a channel that carries several sends them together, one that carries
    one takes the first that fits; films play in the browser session under their label),
    `media_gallery` (image URLs for the browser session),
  - `describe` (optional: the producer's own describer, `async () -> str | None`; the bus asks it only when a rule
    wants a description, see below),
  - `session_key` (optional: several sources of one device share one browser
    session), `session_title` (fixed title of the routed session),
  - `people` (optional: who is there, `list[envelope.PersonPresent]`; empty = the producer says nothing of it): per
    person `name` (`None` = nobody recognised them), `address` (how a channel that speaks to those present addresses
    them: `by_name`, `not` or `as_stranger`, the `ADDRESS_*` constants in `envelope.py`) and `greeting` (their own
    greeting, `""` = the channel's general one). The producer that knows who is there fills it (Vigilantia from its face
    recognition and the "At the door" choice per person); the bus hands it to every channel as plain data in the sink
    metadata (`metadata["people"]`, a list of dicts with `name`, `address`, `greeting`; no key without `people`); a
    channel that speaks to those present reads it, every other ignores it. The channel does not know the producer.
  - `timestamp`.
  - No producer-specific fields in the core: the bus imports no module of the camera and names none of its words,
    no channel reads a lens out of a file name (guards in `tests/test_core_names_no_plugin.py`).
- **`AlertRule`** — `producer`, `sinks` (list of channel names, optionally
  `"channel:target"`), optional filters (`category`, `source_id`,
  `min_severity`), optional `quiet_hours`, `rule_id`, `compose` (text mode,
  see below). Filters are AND-combined, `None` = any.
- **`AlertDispatcher`** — `emit(event)`: find matching rules → skip during
  quiet hours → dedup → hand over to a `deliver` function per rule (injectable
  for tests, default = `_default_deliver`). Throttle state: `(rule, dedup_key) →
  last sent`, recorded only after a successful delivery. The dispatcher core
  (matching + throttle) stays pure and doesn't deliver anything itself — that
  is done by the SSoT delivery (see below).

Gating such as `armed` is **producer-specific** and stays in the
producer (Vigilantia only emits when armed) — the core stays agnostic.

## Pluggable roles

1. **Producer** — calls `get_default_dispatcher().emit(...)`. There is no
   formal producer registration (manifest) yet; the Vigilantia producer
   (`aifred/plugins/tools/vigilantia/vision_alerts.py`) emits directly.
2. **Sink** — no new sending path: delivery goes through the **existing
   `send_reply` method** of the channel plugins (SSoT), wrapped in
   `message_processor.announce_to_channel(channel, recipient, text, *, sender,
   session_id, attachments, metadata)` — recipient resolution (user_mapping →
   first mapped user → allowlist fallback) included. The **scheduler** uses
   exactly this function too (`_deliver_announce` delegates to it).
   The voice belongs to the sender: an alert from a template or an image description comes from no
   agent (`Sender(title, None)`), a speaking sink reads it in the announcement voice; worded by an agent
   (`compose` `llm` / `vlm+llm`) it is that agent's reply bubble and speaks in its voice (`Sender.of_agent`
   of the last part). The bubble keeps the voice (`voice`), the browser reads it again in it too.
   `send_reply` gets the attachments as `OutboundMessage.attachments`: Telegram sends several as an album (at most
   ten per album, a document on its own), one as its own message, the parts of a film that is too large with the
   attachment's label; Discord attaches the first picture (a film can be over its upload limit).
   A sink entry `"channel:target"` is expanded by `resolve_announce_targets`
   into concrete recipients.
3. **Action** (later) — not every reaction is a "message": webhook,
   script, arming/disarming a camera. Channel send is just *one* kind of action.

**FreeEcho.2 (Puck) as a sink — implemented.** The Puck holds a persistent
WebSocket (`_devices[room]`) and, since the audio bus refactor phase, also accepts
server-initiated push sequences. When the dispatcher calls
`announce_to_channel("freeecho2", recipient, text, …)`, it runs
through the same SSoT path as all other sinks (`send_reply` with a dummy
`InboundMessage(sender="system")`):

- **Target expansion** (`resolve_announce_targets` asks the channel, the plugin's `announce_rooms`): sink `"freeecho2"` or
  `"freeecho2:*"` → all currently connected Pucks, `"freeecho2:@group"` → the
  connected rooms of that group from `data/freeecho2_groups.json`,
  `"freeecho2:<room>"` → that room, but only if it is connected (otherwise no
  recipient, no send). FreeEcho.2 has no allowlist — the hardware is on the
  LAN, no sender filter. Every path (alert, Horarium, tool, announce API)
  expands first; `_resolve_channel_recipient` names no channel.
- **`send_reply`** recognizes the autonomous call by `sender == "system"`
  (or `outbound.metadata.proactive=True`) and puts chime + TTS into the
  room's **alert queue** (`enqueue_alert`, `alert_queue.py`): one worker per
  room plays the items one after another via the `AudioOrchestrator` — either
  `play_alarm(tts_pcm, start_tone, end_tone)` (conspicuous `alarm_wav` sound) or
  `play_notification(tts_pcm, start_tone, end_tone)` (gentle `notification_wav` sound,
  optionally `notification_end_wav` at the end); while music/audiobook/TTS runs it is
  paused on the puck first (`pause_for_announcement`, acknowledged) — and waits for the Puck's `_done` before the next
  item (with a timeout derived from the playback length). The emit path does
  not block. The sequence on the wire:
  `audio_flag(alarm|notification, start_tone)` →
  `audio_start` → PCM chunks (0..n) → `audio_end(end_tone)`, then `done`. The Puck first plays the
  start tone, buffers the stream in parallel and switches seamlessly to
  the speech — no "speaking out of nowhere" effect.
- **Sound choice via metadata.audio_type** — `_default_deliver` maps
  `ev.severity`: `critical` and `warning` → `"alarm"`, otherwise (`info`) →
  `"notification"`. The value travels via `announce_to_channel(..., metadata=
  {"audio_type": ...})` and is read by the channel; the sink metadata carries nothing else (except `people`, when the
  producer says who is there, see `AlertEvent.people`). Other sinks (Telegram, email, …) silently ignore the
  field. Schema drift (unknown `audio_type`) falls back to
  `"notification"`, so that a caller bug doesn't swallow the push.
- **User wake reply** stays unchanged (no chime), because `send_reply`
  sees `original.sender == "<room>"` there instead of `"system"`.

Tests: `tests/test_freeecho2_proactive_push.py` — recipient resolver,
send_reply routing (system sender vs. metadata.proactive vs. silent_reply),
audio_type mapping (alarm vs. notification vs. unknown fallback), and
alert_bus severity mapping (critical/warning → alarm, info → notification);
`tests/test_freeecho2_alert_queue.py` — the per-room alert queue.

## Delivery & modes (SSoT, one path for all text modes)

`_default_deliver(ev, rule)` is the one delivery — all text modes share
it:

1. **Generate text** per `compose` mode (rule field `compose`, otherwise
   `config.ALERT_COMPOSE_DEFAULT`, currently `"template"`):
   - `"template"` — fixed format string from `AlertEvent` (deterministic,
     no LLM).
   - `"llm"` — `_compose_via_llm` builds a synthetic `InboundMessage` and
     calls **`process_inbound`** (AIfred phrases it; it creates the
     session itself in the process — like the scheduler). Sees only title
     and body, not the image.
   - `"vlm"` — the bus asks the producer's describer (`AlertEvent.describe`, after the throttle, so once per
     happening); the description goes into the body. Vigilantia (`vision_alerts._describe_happening`) has the active
     VLM describe the happening (the cluster's image series, otherwise the single moment zoom + wide) and writes the
     description back to Vigilantia's events; a burst summary brings its description ready-made (a describer that only
     returns it). The mode is named after the image model the first producer describes with; stored in
     `data/alert_rules.json`.
   - `"vlm+llm"` — VLM description, then AIfred phrases the final text with
     it as context.

   If the LLM or the describer fails, the template text stays (a failing describer costs only the description,
   loudly in the log). Vigilantia's description lands in Vigilantia's events (`apply_cluster_description`), so the
   nightly bulk describe skips them.
2. **Browser session** (control trail): `record_autonomous_turn` writes the
   turn via the same primitives as `process_inbound` (`routing_table` +
   `create_empty_session` + `update_chat_data` + `write_hub_notification`) →
   appears as a **normal session** in the browser, with `media_gallery` as
   the images and the films among the attachments as players under their label. (In LLM mode, `process_inbound` has
   already done this.)
   `session_title` is set as long as the session has no title.
3. **Channels**: `announce_to_channel` per sink (and per expanded recipient)
   of the rule (SSoT, see above), with the alert's `session_id`, so a reply
   to an alert mail lands in that session.

A browser session itself counts as a delivery — so alerts are visible
(in the browser) even if a channel is not configured.

## Live clustering (foundation, replaces batch-only)

Live alerts fire at the moment of detection — **before** the describe run
clusters. So that the alert `dedup_key` can deliver "one alert per occurrence"
(instead of a blind time cooldown), clustering happens **live in the
watcher**.

- The matching core is the **`IncrementalClusterer`** in `vision_cluster`
  (stateful per source, one open cluster): an event joins it as long as the
  gap to the last event is ≤ `VISION_CLUSTER_GAP_SECONDS` and the total
  duration ≤ `VISION_CLUSTER_MAX_SECONDS`, otherwise a new happening begins.
  The pHash only serves as the ID suffix and validity check (0 = unusable),
  not for splitting; the ID `{source-slug}-{start-ts}-{hash-prefix}` is
  deterministic.
- The **watcher** computes the pHash from the in-memory frame
  (`_cluster_id_for`, cheaper than a disk re-read in the batch) and writes the
  `cluster_id` directly when saving the event.
- `cluster_events` (batch) remains as a **backfill** for events without
  `cluster_id` (legacy data / watcher was off) — same core, SSoT.
- The bulk describe run only clusters events without `cluster_id` and
  describes each happening once as a keyframe sequence.

Side effects: the "freshness gap" in `vigilantia_query_events` (fresh events
without `cluster_id`) disappears, and describe becomes leaner.

Residual risk: a watcher restart resets open clusters → an occurrence
spanning the restart is split (rare, acceptable).

## Throttling / dedup

- A non-empty `dedup_key` identifies one happening: every repeat of the
  same key is suppressed for as long as the dispatcher remembers it
  (`ALERT_DEDUP_RETENTION_SEC`, 1800 s); a new key alerts immediately.
  Events without a key are never throttled. There is no time cooldown per
  rule (anymore).
- Vigilantia: `dedup_key` = `cluster_id` (one alert per occurrence; two
  different people shortly after each other = two clusters = two alerts),
  fallback `source_id:category`. The burst messages (`BurstReport`, on sources
  with a face-hunt burst) append a
  running index (`…:burst-report-<n>`): there, several messages per happening
  are intended, but few. During the burst there is text only, no images and no
  description (no describer, no attachments, no gallery): a first report
  (`burst_report_deadline_sec`) with the result of the face or person recognition (names,
  unknown/unsure, number of people in the title), then only short text notes on real news (new
  name, band upgrade, more people; a note waits `VISION_BURST_NEWS_SETTLE_SEC` until the state has settled, so detections
  in quick succession give ONE message)
  and, when the burst ends, the wrap-up (`BurstReport.finish`, at EVERY normally ended burst, also without a report,
  not on cancel). `vision_burst_media.finish_burst_media` works in a fixed order on the set of the occurrence's events
  with a still image, captured ONCE (`VisionStore.list_cluster_frame_events`): (1) one film per lens, (2) ONE description
  from the same images (`vision_event_summary`, no image numbers), written to all events of the set (no describer free:
  info line, real error: warning, burst without description), (3) only when all films exist, delete the still images
  and clear their paths (`drop_event_frames`; otherwise they stay). Then, only with an observation, the summary without
  still image and gallery, with the finished description (its describer only returns it, nothing is described
  again; in the text only with "vlm" in the rule) and the films. The films, one per lens (wide,
  zoom) with at least one image, made from all burst images (including those where nothing was detected — kept as
  `edge_ai_burst_frame` film images) including the
  pre-roll (`vision_film`, MP4 under `data/vigilantia/films/` as `<occurrence>_<HHMMSS of the first image>_<lens>.mp4`, each lens at its full resolution (canvas = the largest image of the film, the pre-roll is scaled up with borders), a key frame every `VISION_FILM_KEYFRAME_SEC`,
  as `AlertEvent.attachments` labelled with their lens (`vision_film.film_label`, "Wide angle"/"Zoom"); Telegram as
  an album of up to 10 videos/photos (more go into a further album), the browser session as players; a video over the Bot API's 50 MB limit is cut by Telegram alone, via `lib/video_split.py`, without re-encoding at key frames into parts under the limit: the parts follow one another as own messages where the film stands, "Wide angle – part 2/3"; the file on disk stays one piece. The limit is per request, not per file: an album whose files are over it together is split first, into several albums or single messages in its order, the caption at the first, the rest of a long text after the last film; only a film over the limit on its own is cut; before, on 22.11.2026, a wide and a zoom film of 44.5 + 13.0 MB failed with "413 Request Entity Too Large"). The burst is thus the small film of the occurrence
  from the first to the last detection — the images show the progress, not a text
  per intermediate state. The header line names the moment of the occurrence (its
  start, in the summary start to end), not the time of sending. Without a burst (single alert) the attachments are
  the still of the subject view (zoom) and the wide view of the same moment; gallery and description as before. The send lock of the `BurstReport` (no second
  send at the same time, a message that falls due meanwhile is caught up) stays, because even plain text
  can take seconds over network channels and the compose mode `llm`.
- Other producers would supply their own keys (scheduler → task ID,
  system → metric name).
- Per rule optional `quiet_hours`. In addition, the Vigilantia producer
  filters per camera (source settings): `alerts_enabled`, `alert_types`,
  `quiet_enabled` + `quiet_start`/`quiet_end` (both `"HH:MM"`, wraps past midnight;
  `vision_autostart.in_clock_window`).

## Rule config

Central in `data/alert_rules.json` — a JSON list of rule objects.
**File missing → no rules → no alerts** (safe default; the
feature only activates once rules exist). Unknown keys
are ignored (the schema may grow). Example:

```json
[
  {
    "rule_id": "vigilantia-face_unknown",
    "producer": "vigilantia",
    "category": "face_unknown",
    "source_id": null,
    "min_severity": "info",
    "sinks": ["telegram", "freeecho2"],
    "compose": "vlm",
    "quiet_hours": [22, 7]
  }
]
```

`category`/`source_id` = `null` means "all". `sinks` are channel names from
the `plugin_registry`, optionally with a target (`"freeecho2:@downstairs"`).
`quiet_hours` `[start, end]` (local, wraps past midnight). Loaded by
`get_default_dispatcher()`; `reload_rules()` rebuilds the dispatcher live
(the throttle state is reset in the process).

**Rule UI:** the Vigilantia settings (`GET`/`PATCH /api/vigilantia/alert-rules`, `api/vigilantia.py`) show one row per
Vigilantia category (`person`, `vehicle`, `animal`, `face_known`, `face_unsure`, `face_unknown`;
`vision_alerts.VISION_RULE_CATEGORIES`), one switch per channel that is on and an "image text" switch
(`compose: "vlm"`). The view per category is the producer's (`vision_alerts.vision_rules`, `change_vision_rule`); the
bus offers only the rule file (`alert_bus.rule_entries`, `save_rule_entries`, which calls `reload_rules()`). Changes
write `data/alert_rules.json` (`rule_id` = `vigilantia-<category>`) — effective without a service restart.

## Future producers (no pre-building, just plugging in)

System health (GPU temp, disk, service crash), scheduler/reminders,
completion notices of long tasks (deep research, calibration), threshold
watchdogs, calendar/EPIM. Each = "`emit` an `AlertEvent`".

## Work packages

1. **Core** — `AlertEvent`, `AlertRule`, `AlertDispatcher` (matching +
   throttle). Pure lib, unit-testable without I/O. — done
2. **Live clustering** — incremental clusterer (SSoT), watcher writes
   `cluster_id` on detection, batch becomes backfill, describe slimmed down. — done
3. **Telegram proactive send** — sink capability "send to target", text + photo. — done
4. **Vigilantia producer** — `emit` from the watcher (armed), `dedup_key = cluster_id`. — done
5. **Central rule config** + wiring. — done
6. **Tests + checks** (`tests/test_alert_bus.py`, `tests/test_vision_alerts.py`,
   FreeEcho.2 tests see above); rule UI — done; more producers/sinks — open.

## Status & open items

Done: core (package 1), live clustering (2), Telegram proactive send (3),
Vigilantia producer + rule config + wiring (4/5), rule UI, FreeEcho.2 sink,
compose modes `template`/`llm`/`vlm`/`vlm+llm`. The Vigilantia producer reports
faces (`face_known`, `face_unsure`, `face_unknown`), persons (`person`) and
edge-AI objects (`vehicle`, `animal`) of armed cameras; on sources with a
face-hunt burst, face and person detections go out as burst messages (text, summary with film),
elsewhere as immediate alerts.

Open / later:
- Formalize producer registration (manifest) — the rule UI currently
  knows only the fixed categories of Vigilantia; the Vigilantia producer emits directly.
- More producers (system health, scheduler as an alert producer).
- Actions (webhook, script, arming/disarming a camera).
