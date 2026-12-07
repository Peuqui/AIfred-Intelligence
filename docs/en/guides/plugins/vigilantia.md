# Vigilantia (camera plugin)

> **Deutsche Version:** [vigilantia.md](../../../de/guides/plugins/vigilantia.md)

**File:** `aifred/plugins/tools/vigilantia/`

The Vigilantia plugin is AIfred's eyes. It lets the assistant access connected
webcams and other image sources, take snapshots, have a VLM describe what it
sees, recognise enrolled faces, and run a continuous background watch that
records motion and face events into a persistent chronicle.

All of the camera code lives in the plugin's folder (since Paket 5c-4, 01.12.2026; before, under `aifred/lib/`):
`tools.py` is the plugin itself (the tools and what it reports to the core; `__init__.py` hands it to the registry only on request, so the face worker process does not load the whole plugin at its start), beside it `frame_sources/` (capture), `vision_filters/` (motion,
InsightFace faces, YOLO persons, zones), `vision_watcher` (supervisor of the background watch task), `vision_store`
(the SQLite database), `api/` (the endpoints `/api/vigilantia/…`), `config.py` (its constants: name, data paths under
`data/vigilantia/`, defaults; "`config.py`" in this text means this file), `prompts/<lang>/camera/` (the prompts of
the camera descriptions) and `i18n.json` (its texts). From the core it takes its interfaces (plugin → core is allowed), the core does not
know it: the image description the chat uses as well (the VLM call `vision_analyzer`, who describes `vision_routing`
by the describer list `describer_list`, the image model `image_model`/`vision_prewarm`, `image_describe`, `frame.py`,
the helpers for image files and upload paths `vision_utils`), the alert bus (`alert_bus`, `envelope`), the GPU release
(`gpu_release`, `nvidia_smi`, `vision_gpu_select`), the plugin interface (`plugin_base`, `plugin_registry`,
`function_calling`, `bubble`, `upload_files`, `security`), credentials (`credential_broker`), refusals (`user_error`)
and general helpers (`config`, `logging_utils`, `prompt_loader`, `formatting`, `atomic_write` …).

The watcher itself is only lifecycle and wiring. Its building blocks (one module
each, in the plugin's folder):

| Module | Job |
|---|---|
| `vision_watch_types` | `WatchConfig`, `WatchStatus`, `EdgeAiConfig` (defaults from `config.py`) |
| `vision_frames` | freshest frame, pre-roll ring buffer, paced iterator for the cycles |
| `vision_output` | output chain: blackout (GDPR) → overlay stamp → save |
| `vision_detect` | face, person and category detectors + one recognizer per process |
| `vision_recorder` | writes events (face, person, edge class, motion), cluster ids, live bus |
| `vision_faces` | face recognition of one frame incl. bundling the alerts per band |
| `vision_motion` | motion path (MOG2 → face/person) |
| `vision_edge_source` + `vision_edge_onvif` | event source of the camera detections (protocol, Reolink poll, ONVIF subscription) |
| `vision_edge_ai` | edge-AI path: trigger cycle and reaction (snap, confirmation, alerts, pre-roll) |
| `vision_burst` | face-hunt burst after a person trigger |
| `vision_continuous_vlm` | continuous VLM of the live teleprompter |
| `vision_settings` | access to the plugin's `settings.json` (next to the module in the plugin's folder) |
| `camera_utils` | folders of the pictures and films, settings per camera (resolution, briefing, alias, name), overlay stamp, JPEG helpers |
| `camera_prompts` | prompt blocks of the camera descriptions (stamp, IR, persons, head count, live, events) |

A key design point: **the describer list decides who describes**
([vision-routing.md](../../architecture/vision-routing.md)): models of other machines, this machine
(the Vision-LLM via its `-visiond` profile beside the chat model, Ollama only as an optional side
channel) and the loaded main model when it sees itself. Automatic paths never evict the running chat
model; only an explicit request may.

## Tools

The tools are only presented to the LLM while the plugin is switched on; off,
the assistant does not see it at all.

| Tool | Description | Tier |
|------|-------------|------|
| `vigilantia_list_sources` | List all registered image sources (webcams, IP cameras) with availability, resolution and configured context. | READONLY |
| `vigilantia_rescan_sources` | Re-scan the system for newly attached/detached image sources (e.g. a webcam that was just plugged in). | READONLY |
| `vigilantia_capture` | Take a photo or record a film of a source, saved into the current session, through the output chain (zone blackout, timestamp). Without `duration_s`: one photo (`image_url`). With `duration_s`: one picture every `interval_s` seconds, assembled in real time into an MP4 (`film_url`, `data/vigilantia/recordings/<source>/<date>/`, same retention as the burst films); the film plays in the chat. Limits in `config.py`: `VISION_RECORD_MAX_DURATION_S` (120 s), `VISION_RECORD_MIN_INTERVAL_S` (0.2 s). | READONLY |
| `vigilantia_analyze` | Have the VLM describe ALREADY-captured camera images or a film (takes nothing; describer by rule B). Only files from the plugin's own folders; a picture of the conversation (an upload, a file) is described by the core tool `describe_image`, with the plugin off too. Several images go as a temporal sequence. Logs a `vlm_analysis` event. | READONLY |
| `vigilantia_enroll_face` | Snapshot the source, detect the most prominent face, and store its embedding under `name`. Repeating with an existing name appends another embedding (multi-angle enrollment). | WRITE_DATA |
| `vigilantia_start_watch` | Start a continuous background watch on a source: captures frames at `fps`, detects motion, and (if enabled) runs face recognition. Events are logged to Vigilantia's database. | WRITE_DATA |
| `vigilantia_stop_watch` | Stop a running watch on a source. No-op if nothing was running. | WRITE_DATA |
| `vigilantia_list_active_watches` | List currently-running watch tasks with per-watch counters (frames seen, motion events, face events). | READONLY |
| `vigilantia_query_events` | Query past events (`motion` / `face_known` / `face_unsure` / `face_unknown` / `vlm_analysis`), filterable by source, event type, and time window. With `describe=true`, missing scene descriptions for the queried window are generated by the VLM first (cluster analysis, see below). | READONLY |

### Tool parameters

- **`vigilantia_capture`** — `source_id` (required), `duration_s` (default `0`: one photo; otherwise a film this long),
  `interval_s` (film only, default `0.5`). `film_url` and `image_url` go to `vigilantia_analyze`; for a film the model gets
  pictures spread evenly over its length (`VISION_DESCRIBE_MAX_FRAMES`, 10); a film goes in alone. A happening's burst
  films are named by `vigilantia_query_events` as `film_urls` (per lens `wide`, `zoom` a list, one film per burst); they go with the last deleted event of their
  happening. An event after a burst has no single picture any more (`image_url` and `zoom_image_url` empty); its
  picture lives in the films, and the bubble hangs its description on the film shown.
- **`vigilantia_analyze`** — `image_urls` (required: URL(s) from `vigilantia_capture` or `vigilantia_query_events`, or one film alone; any other URL is refused with a pointer to `describe_image`), `prompt` (optional; without it the general default question
  `prompts/<lang>/vision/default_question.txt` applies, the same as for images in the chat), `source_id` (optional; applies the camera briefing).
  The description has no length limit; its limit is the model's context. If a model repeats the same sentence
  `REPETITION_GUARD_REPEATS` times (3), the call closes the stream and keeps the text up to the repetition
  (`lib/repetition_guard.py`, `vision_analyzer._stream_completion`); the log reports it.
- **`vigilantia_enroll_face`** — `name` (required), `source_id` (required), `notes`
  (optional).
- **`vigilantia_start_watch`** — `source_id` (required), `fps` (optional; default
  from settings), `run_face_detect` (optional; default from settings).
- **`vigilantia_stop_watch`** — `source_id` (required).
- **`vigilantia_query_events`** — `source_id`, `event_type`, `since_hours`, `limit`
  (default `50`, capped at `500`), `describe` (bool, default `false`) — all
  optional.

Per-camera resolution and a static "briefing" (prompt context) are read from
`vision_store` for each call; the resolution is set in the Live tab, the briefing
on the Settings page at each camera. The briefing is prepended to the analyze prompt so the VLM sees the static context
("entrance, door with mailbox") before the variable instruction.

## Snapshot vs. Analyze vs. Watch

There are three ways the plugin uses a camera:

1. **Snapshot** — grab one frame, optionally save it to the session. No model
   inference. Fast.
2. **Analyze** — grab 1–10 frames and run the VLM. Returns a text description
   plus VLM stats (TTFT / inference / tokens-per-second), which the chat bubble
   renders as a collapsible `<vlm_output>` with a metrics footer. The analysed
   frame appears in the bubble at the point of the turn where it was analysed,
   so you see what the VLM saw; a snapshot burst shows all frames, each image
   once per turn. Every analyze
   call is logged as a `vlm_analysis` event.
3. **Watch (Vigilantia armed)** — a continuous background task. See below.

## Camera sources (USB & RTSP/IP)

Image sources are organised as `FrameSource` plugins under
`aifred/plugins/tools/vigilantia/frame_sources/` and registered in a registry. Each type ships a
`discover()` function; `rescan()` re-runs them all (e.g. after plugging in a
webcam).

- **USB webcams** (`v4l2_source`) — auto-detected (`/dev/video*`) and registered
  without configuration.
- **RTSP / IP / Wi-Fi cameras** (`rtsp_source`) — configured via `settings.json`
  (key `rtsp_cameras`), not auto-scanned. Per entry:

  ```json
  "rtsp_cameras": [
    {"name": "TrackMix", "host": "192.168.1.50", "port": 554,
     "path": "Preview_01_sub", "cred": "trackmix"}
  ]
  ```

  No credentials live in `settings.json`. User and password come from the
  **CredentialBroker** (`rtsp_<cred>` → environment variables
  `RTSP_<CRED>_USER` / `RTSP_<CRED>_PASSWORD` in `.env`). The full
  `rtsp://user:pass@host:port/path` URL is only assembled locally at connect
  time and never logged, stored or handed to the LLM — consumers see only the
  display name. Without `cred` the connection is unauthenticated; on a secured
  camera that fails closed (no image).

### Camera capabilities (optional `rtsp_cameras` fields)

The core is **capability-driven, not model-driven**: what a camera can do is
declared as a field in its `rtsp_cameras` entry — the code never branches on a
model name, only on these fields. A new camera (different model or brand) is a
config entry, not a code change.

| Field | Meaning | Effect in the core |
|-------|---------|--------------------|
| `profile` | `webcam` (default) or `ai_camera` | `ai_camera` → on-device detection triggers (edge-AI trigger instead of MOG2); see [AI cameras](#ai-cameras-edge-ai) |
| `snap_channel` | channel index for the Snap API (fresh full frame, no RTSP buffer) | snapshot tool + multipose preview pull a lag-free still through it; absent → buffered RTSP hub |
| `face_channel` | channel of the zoom/tele lens (dual-lens cameras) | face enrollment + recognition snap this channel (more face pixels) |
| `api_port` | camera HTTP-API port (snap/edge-AI), e.g. `443` | connection for snap/AI calls |
| `onvif_port` | ONVIF port (PTZ), e.g. `8000` | [PTZ control](#ptz-control-onvif) |
| `ptz` | `true` if pan/tilt-capable | enables the PTZ path |

Example of a dual-lens PTZ AI camera (wide + zoom on one head), modelled as
**two sources** of the same device — wide for overview/VLM, zoom as its own
source for detail shots:

```json
"rtsp_cameras": [
  {"name": "Front Door", "host": "192.168.0.251", "port": 554,
   "path": "h264Preview_01_sub", "cred": "reolink", "ptz": true,
   "onvif_port": 8000, "profile": "ai_camera", "api_port": 443,
   "face_channel": 1, "snap_channel": 0},
  {"name": "Front Door Zoom", "host": "192.168.0.251", "port": 554,
   "path": "h264Preview_02_main", "cred": "reolink",
   "api_port": 443, "snap_channel": 1}
]
```

The brand-specific snap/AI implementation (currently Reolink) is bundled in
`plugins/tools/vigilantia/vision_snap.py` (on-demand snaps, SSOT) and `plugins/tools/vigilantia/reolink_ai.py` (edge-AI
API) — the single dispatch point where a second brand would later plug in as
an additional driver without touching the callers.

## Motion detection

Motion detection uses OpenCV's `BackgroundSubtractorMOG2` (Mixture of
Gaussians), one stateful detector per source. Each frame is reduced to grayscale
with a light Gaussian blur to dampen JPEG quantisation noise, then the
foreground mask gives a motion `area_ratio` (fraction of changed pixels) and the
largest contour's bounding box. `motion_min_area_ratio` filters out micro-noise
(wind in a tree, compression artefacts), and `motion_warmup_frames` ignores the
first frames while the background model stabilises. CPU only, ~5–15 ms per frame
at 640×480.

With a **zone mask** (see below) the foreground mask is restricted to the
observed zone before evaluation, and the threshold is computed relative to that
zone's pixel count.

## Zone masks (ignore / blackout / ROI)

Each camera source can have a painted **zone mask** that affects motion
detection and stored images. The mask is a grid (e.g. 48×36), four-valued per
cell — the three types can be mixed freely in one image:

- **red — ignore motion:** motion in the zone triggers nothing (e.g. swaying
  trees). The image stays visible and is saved unchanged.
- **black — black out pixels (GDPR):** pixels are blacked out before the image
  is saved *and* before it goes to the VLM — public space (street, neighbour's
  property) never lands on disk. Motion there is suppressed too.
- **green — region of interest (ROI):** as soon as green cells exist, motion is
  evaluated **only** there, everything else ignored. Green takes precedence over
  red. ROI affects motion detection only — the VLM still gets the full frame
  minus blackout (context).

**Threshold relative to the observed area:** `motion_min_area_ratio` (e.g. 2 %)
is relative to the **unmasked** area, not the full frame — masking large areas
away does not lower sensitivity in the rest.

**Editor:** In Vigilantia's settings a per-source button "Edit zone mask" opens a
dialog (`ZoneEditor.vue`, 🗺️ on the camera card). It shows the **live MJPEG image** as background; you
paint on top with the brush (left mouse paints the selected type, right erases;
brush size and grid resolution via sliders). Saving writes the mask to
`zone_masks[<source_id>]` in `settings.json` and takes effect **immediately in
the running watcher** (live reload, no restart needed). The "Mask active"
checkbox is a master switch for a quick counter-check: off = the mask stays
saved but has no effect.

Implementation: `aifred/plugins/tools/vigilantia/vision_filters/zone_mask.py` (model + application),
applied in the `MotionDetector` (motion) and in `vision_output` (blackout
before save/VLM).

## PTZ control (ONVIF)

For pan/tilt/zoom IP cameras there is a minimal ONVIF client
(`aifred/plugins/tools/vigilantia/ptz_control.py`, raw SOAP over `requests`, no extra dependency):
`continuous_move` / `stop` / `absolute_move` / `goto_preset` plus `nudge` and
`aim_at_offset` (coarse "follow the bounding box"). Auth goes through the
CredentialBroker like RTSP; it is configured via the same `rtsp_cameras` entries
(`ptz: true`, optional `onvif_port`, default 8000). 

**Operation in the live view:** For cameras with `ptz: true` a control pad sits at
the top right of the live image (directions, zoom ±, the home position in the
middle) with three speed levels Fine / Medium / Fast (default Fine,
`VISION_PTZ_SPEEDS` in `config.py`). Holding a button moves the head; releasing it
or leaving the button stops it; a tap moves at least `VISION_PTZ_MIN_MOVE_SEC`
(0.15 s), i.e. only a small step on the Fine level. While the button is held the
page sends a heartbeat every 0.4 s ("still pressed") that keeps the head moving.
As a dead-man safety it stops `VISION_PTZ_DEADMAN_SEC` (1 s) after the last sign of
life, even if the release never reaches the server. The control goes through the
`PtzDriver` (`ptz_driver`) in `ptz_control.py`; `nudge` and `aim_at_offset` are
prepared for a later "follow the bounding box" logic.

## Speaking into a camera

When a channel can speak at a camera's address (its host, as its table in the settings keeps it), a talk button
stands in the live view beside the tools: hold to speak, and on release the recording goes over the core to that
channel and is played at the device; the state (speaking, sending, sent, error) stands as text beside the button.
The core answers the question "can somebody speak at this camera?" for the camera's host; what speaks there is the
channel's business — the live view names none.

## Watch mode (Vigilantia armed)

`vigilantia_start_watch` launches a background task that captures frames at the
configured `fps`, runs motion detection, and — when `run_face_detect_on_motion`
is set — runs face detection and recognition on motion events. Events flow into
Vigilantia's database:

- **`motion`** — motion above the area threshold (carries `area_ratio` + bbox).
- **`face_known` / `face_unsure` / `face_unknown`** — face detected and matched
  (or not) against enrolled persons.
- **`vlm_analysis`** — when continuous/on-motion VLM is enabled, from a manual
  `vigilantia_analyze` call, or from cluster analysis (bulk-describe, see below). The
  descriptive text lives in the `classification.description` field.

`min_event_interval_sec` debounces events so a single passer-by does not flood
the log. Event frames are saved to disk when `save_event_frames` is true, so the
chronicle entries carry a thumbnail.

## AI cameras (edge-AI)

Cameras with `profile: ai_camera` (see [capabilities](#camera-capabilities-optional-rtsp_cameras-fields))
detect person/vehicle/animal **on-device**. AIfred reacts to that detection
instead of running MOG2/YOLO over the stream itself — the camera is the cheap
pre-filter that only wakes us on a hit.

**Event source** (`watch.edge_ai_event_source`, default `onvif`):

* `onvif` — AIfred subscribes to the camera's ONVIF events (PullPoint,
  `PeopleDetect` / `VehicleDetect` / `DogCatDetect`). The camera reports on its
  own, there is no constant polling; the subscription is renewed every 2 minutes
  and rebuilt with backoff after a drop (warning in the log). The camera's plain
  pixel motion is deliberately ignored: in measurement it did not precede the
  person and also fires on leaves and shadows.
* `poll` — the Reolink API's `GetAiState` every `edge_ai_poll_interval_sec`
  (default 0.5 s). For cameras without ONVIF detection events.

Both implement the same protocol (`EdgeAiEventSource`): a rising edge per class
and whether a class is active right now (the burst runs while the person is
reported). The camera ends the person report after roughly 10 s of standing
still, which is why the burst linger is 20 s (`burst_linger_sec`).

**Reaction** (`EDGE_AI_REACT` in `config.py`, per class): which camera classes
trigger anything at AIfred at all? A class set to `False` is dropped before the
flow begins: no snap, no YOLO check, no event, no alert.

| Class | Default | Meaning |
|-------|---------|---------|
| `person` | `True` | AIfred reacts |
| `vehicle` | `False` | AIfred does not react: YOLO hardly confirmed the camera's vehicle reports any more (distant/small cars). The image describer still describes vehicles when it finds some in a picture. |
| `animal` | `True` | AIfred reacts |

With `vehicle: True` the vehicle report goes through the flow described below again.

**Trigger, finding and report:** The on-device AI fires generously (it hallucinates
people from a chair/laundry/shadows, especially in IR night mode), and YOLO in turn
misses dark, blurred or distant people. Both are uncertain, so AIfred **does not
discard a camera report of a class it reacts to**: such a camera trigger is always
an event with an alert.
AIfred's own detector supplies the **finding** that goes along with the report to
the evaluation (the image describer and Alfred check the picture). Unconfirmed
triggers appear with `detector: edge_ai_unconfirmed` in the chronicle, in the alert
text ("Reported by the camera, not confirmed by the image detector (YOLO)." — in
German in the alert) and as a warning in the journal.

**Confirmation policy** (`EDGE_AI_CONFIRM` in `config.py`, per class) says whether
our YOLO checks the class:

| Class | Default | Meaning |
|-------|---------|---------|
| `person` | `True` (check) | YOLO counts the class; without a hit the report goes on as "unconfirmed" |
| `vehicle` | `True` (check) | ditto; only takes effect when `EDGE_AI_REACT["vehicle"]` is on |
| `animal` | `False` (trust) | believe the camera — nano-YOLO is weak on small/distant animals; no check, no note in the text |

When `True`, ONE multi-class YOLO inference runs per image (`detect_category_counts`,
NMS per class): on the wide image AND, if there is one, on the zoom image (the zoom
lens often sees a near, blurred subject more sharply); per class the better result
counts. It supplies the **count** for the report (`person`/`vehicle` counted
exactly; at least 1 person without a hit). `animal` stays camera-trusted and
without a count. The face-hunt burst runs for every reported person.

**Dual-lens snap:** On a trigger, wide + zoom (if `face_channel` is set) are
pulled FRESH and in parallel via the Snap API with a shared timestamp, no RTSP
buffer lag. A **settle time** precedes it (`edge_ai_settle_sec`, default 1.0 s,
SSoT `VISION_EDGE_AI_SETTLE_SEC` in `config.py`) so the PTZ head can centre the subject before the
frame is taken.

**Aggregated alerts:** All faces of one happening are collapsed into ONE alert
per band — `face_known` names ALL recognised people (uncapped), `face_unknown`/
`face_unsure` count. On a confident match the VLM receives the names up front so
it addresses each by name ("Peuqui and Anna at the desk") instead of "a man
with glasses".

**Schedule window:** Each camera can carry an active window (`schedule_enabled`
+ `schedule_start`/`schedule_end`, wraparound-correct). A `schedule_supervisor`
(app lifespan) starts/stops the watchers at the window boundaries.

**Time format:** The active window and the quiet hours (`quiet_enabled` +
`quiet_start`/`quiet_end`) are both `"HH:MM"` (default window 18:00 to 08:00,
quiet hours 22:00 to 06:00); `vision_autostart.clock_minutes` is the only
reader, and the API refuses an hour value such as `22`.

## Face recognition (InsightFace)

Detection and embedding run via **InsightFace `buffalo_l`** (RetinaFace
detection + ArcFace embedding in one pass). On first use, InsightFace downloads
the model (~280 MB) to `~/.insightface/models/buffalo_l/`.

InsightFace runs in a **worker process of its own**
(`vision_filters/face_worker.py`), started by the first detection; AIfred hands
it every frame over a socket pair and gets the faces back. On a card the process
sees only that card (`CUDA_VISIBLE_DEVICES` = its UUID) and takes about 930 MiB
there. Two reasons for the process:

- **The card can really be cleared.** GPU-Orc asks AIfred as it asks the STT and
  TTS suites: `GET /api/gpu/holders` names the item `face-worker` with its card
  and memory (from nvidia-smi), `POST /api/gpu/release` ends the process and
  answers `released` only once nvidia-smi no longer lists it on the card (else
  `failed`). During a detection the answer is `busy`; `force` ends it anyway (the
  running detection then fails with the reason). Guarded by
  `Authorization: Bearer <GPU_RELEASE_API_TOKEN>`. Inside AIfred's own process,
  180 MiB of CUDA context stayed on the card after unloading.
- **A crash of onnxruntime does not hit AIfred**: the next detection starts a
  new worker.

The worker never goes on a card while GPU-Orc's traffic light is red (a big
model loading, or the cards held free): it then starts on the CPU and moves back
onto the card at the first detection after green.

Each detected face yields a 512-dim L2-normalised embedding. Matching is cosine
similarity (a dot product on the normalised vectors), bulk-vectorised with NumPy.
A person can have **multiple embeddings** (different angles / lighting) — the
recogniser max-pools, so the highest similarity of *any* embedding for a person
counts. Two thresholds define three bands:

- `similarity >= threshold_known` → **known**
- `threshold_unsure <= similarity < threshold_known` → **unsure** (best
  candidate named, but not certain)
- below `threshold_unsure` → **unknown**

The "unsure" band exists deliberately so a doorkeeper workflow can treat
ambiguity as "unknown" rather than a false positive.

## Personarium (identity management)

Enrolled people live in the `faces` table of the database (`VisionStore`). The **Personarium**
UI modal lists every identity with an avatar (last crop), embedding count and
last-seen timestamp, and lets you rename a person, delete one, or remove
individual embeddings; open faces are assigned (and learned), dismissed or
recognised again. The rules live in `plugins/tools/vigilantia/personarium.py`; the
persons tab of the Vue page and the REST endpoints under `/api/vigilantia/face/*`
share them.

**At the door** (per person, on the persons tab): when a channel speaks to visitors, this choice decides how it
addresses the person: *greet by name* (the default for every known person), *do not address* (residents, say) or
*treat like strangers*. Plus an optional **own greeting** (empty = the channel's general greeting). Both live in the
columns `address` and `greeting` of the `faces` table, so with the person: deleting the person deletes both, and the
data-protection view (`GET /api/vigilantia/face/list`, also while the plugin is off) shows both. To change it:
`POST /api/vigilantia/face/{id}/address` with `{"address": "by_name" | "not" | "as_stranger", "greeting": "…"}` (any
other value: 422). Vigilantia puts the choice into every face alert (`AlertEvent.people`, see the
[alert pipeline](../../architecture/proactive-alerts.md)): each known person with name, choice and greeting; a face that
was seen but not recognised (every unsure one too, whose guessed name never counts as a name) without a name and as
"treat like strangers". A person alert without a face names nobody.

What a channel that speaks to visitors receives, then, is the face alert with the people and their way of being
addressed — a person alert without a recognised face carries none. For it to reach that channel, the camera must
send its alerts to it: the **notification rules** of the Vigilantia page name it as a sink (a switch per channel per
category, see the [alert pipeline](../../architecture/proactive-alerts.md)). Whether the message starts a reaction
there is the receiver's call — at the portal, the door's source and the "Talk to visitors" switch (see
[Portal](portal.md), "Requirements / how it fits together").

`vigilantia_enroll_face` is the LLM-facing single-shot path. Calling it again with an
existing name appends another embedding to the same person — iterative
enrollment is the intended workflow.

## Multi-Pose enrollment

For robust recognition under head movement, the **Multi-Pose** UI wizard guides
the user through several poses (frontal / left / right / up / down). Each pose is
captured individually — instruction → live snapshot → face detect → embedding
into the capture list — and all embeddings are written as one sample bundle at
the end. It can create a new person or add more poses to an existing identity
(launched from Personarium). The pose info is purely instructional; embeddings
themselves are pose-agnostic and the pose label is not stored in the database.

## Casus (event chronicle)

**Casus** is the event-management UI modal: a chronological list of all of Vigilantia's
events (`motion` / `face_known` / `face_unsure` / `face_unknown` / `vlm_analysis`)
with filters (source, type, identity) and per-row actions — delete an event (it asks first), or
assign an unknown face to a person after the fact. It reads and writes the
`VisionStore` directly. The same data is exposed to the LLM through
`vigilantia_query_events`, so the assistant can answer questions like "what happened
at the door today?" or "who was here last?". A **bulk-analyze button** kicks off
cluster description of every still-undescribed event (with progress + cancel) —
the same run the nightly job performs (see *Bulk-describe* below).

Each row shows a preview thumbnail (face crop or downscaled full frame); a click
opens the full image large, which you page through like a slideshow with the
arrow keys and arrow buttons (left = older, right = newer). Events of a finished
burst have no single picture any more (it lives in the happening's film): their
row shows at most the face crop, and the film button plays the burst films in the
file viewer (one per lens, a choice first when there are several). A happening
without a burst runs there as a series of pictures to page through. A refresh button
reloads the list manually — deliberately manual rather than auto-refresh so
filtering/tagging/scrolling is not disturbed (the live stream lives in the
Vigilantia feed).

A live **Vigilantia feed** card on the main page shows the last N events across
all sources (with thumbnail).

## Bulk-describe (cluster analysis)

Motion and face events initially carry only metadata (timestamp, `area_ratio`,
recognized person) — the actual scene description lives in the
`classification.description` field and only comes into being through a VLM call.
Background surveillance deliberately keeps the VLM **off** (GPU-friendly), so
those descriptions are backfilled separately. For undescribed events,
`vigilantia_query_events` therefore returns only "motion at 14:03" and recognized
faces, no narration — until the description has been generated.

To keep the backfill affordable, events are **clustered** before the VLM: one
call per *happening*, not per frame. A person walking through the frame for 40 s
firing 30 motion events is described once. Clustering runs on a perceptual hash
(pHash) plus a time bucket — visually similar frames within the same time window
land in one cluster, the representative (oldest member) is described, and the
description is applied idempotently to all members. Implementation:
`aifred/plugins/tools/vigilantia/vision_cluster.py` (clustering) + `aifred/plugins/tools/vigilantia/vision_bulk.py`
(`run_bulk_describe` — the shared orchestration). Two knobs in `config.py`:

- `VISION_CLUSTER_BUCKET_SECONDS` (default `300`) — time window within which
  similar frames are merged into one cluster; after it a new cluster opens even
  for still-similar frames (prevents endless clusters when "a person sits in
  front of the cam for 8 h").
- `VISION_CLUSTER_PHASH_THRESHOLD` (default `5`) — Hamming distance between two
  64-bit hashes below which two frames count as "similar".

**The algorithm in detail** (`cluster_events` in `vision_cluster.py`): the
undescribed events are walked in chronological order, keeping *one open* cluster
per source. For each event:

1. The saved frame is read from disk and its **64-bit perceptual hash** is
   computed. If the file is missing or no hash can be formed, the event gets
   `cluster_id = ""` (solo — described individually).
2. If the timestamp is more than `BUCKET_SECONDS` past the start of the open
   cluster, that cluster is closed and a new one started (the time-bucket cap —
   stops one continuous happening from absorbing everything).
3. Otherwise the new pHash is compared against the hashes of the current
   cluster's members. If the **Hamming distance to *any* member is ≤
   `PHASH_THRESHOLD`**, the frame joins that cluster; otherwise a new cluster is
   opened.

Each cluster gets a **deterministic ID** of the form
`{camera-slug}-{time-bucket}-{hash-prefix}` (the bucket floored to the
`BUCKET_SECONDS` boundary). Deterministic means the same frame lands in the same
cluster ID on a repeated run — so runs are idempotent and non-overlapping.
`write_clusters` persists the computed IDs into each event's `cluster_id` column.

Then only the **representative** of each cluster (the first, oldest member) is
described by the VLM; `apply_cluster_description` fans the text out to all members
sharing that `cluster_id`. Solo events (empty `cluster_id`) are described
individually. On read, `vigilantia_query_events` groups by `cluster_id` again and
returns one row per cluster (`frames_in_cluster` = member count).

Three paths trigger the same run:

1. **Casus button** — manual bulk run from the UI, with progress bar, cancel and
   stops and says so when no image describer of the list can describe.
2. **Cleanup run** — the daily garbage collection at `GARBAGE_COLLECTION_HOUR`
   (default `03:00`) **describes** all still-undescribed events **first**, then
   prunes. So every frame has a description before it is deleted at TTL expiry,
   and the day's chronicle is complete by morning — even without an open preview
   popup. Two parts, one switch each in the plugin's settings form
   (Settings → Plugins → gear at "Vigilantia", reachable with the plugin off too; the retention in days is there as
   well; the only way to change these three values, no longer on the Vigilantia page; stored as `face_recognition.gc_describe`
   "Describe at night", `face_recognition.gc_prune` "Delete old events after the
   retention", both on by default, read with the plugin off too): describing
   belongs to the plugin (only with Vigilantia on and the switch on); pruning past
   `retention_days` runs with Vigilantia off as well, so camera pictures
   never stay past their time. Past the retention it deletes the day folders of the pictures, face crops and films
   and every event, whatever its type (until 06.12.2026 person events stayed without their pictures but with their
   description): the plugin reports the run as a privacy part (`background_parts()` → `vigilantia_gc`,
   `BackgroundPart(…, privacy=True)`). Code: `vision_gc_task` / `run_vision_gc` in
   `aifred/plugins/tools/vigilantia/vision_cleanup.py`.
3. **On-demand** — `vigilantia_query_events` with `describe=true` backfills missing
   descriptions only for the window just queried. This covers fresh same-day data
   the user asks about before the nightly run kicks in. The cost stays bounded by
   the time window plus clustering.

## Model lifecycle

Two models back this plugin, both loaded on demand:

- **InsightFace `buffalo_l`** — face detection + embedding. Auto-downloaded to
  `~/.insightface/models/buffalo_l/` on first use (~280 MB). Lazy init, one
  instance per process. Provider and GPU are configurable; on a GPU-poor host it
  falls back to `CPUExecutionProvider`.
- **VLM (the Vision-LLM of the agents)** — image description. The model is chosen only there
  (main page → "Agents and models" → Vision-LLM, stored as `backend_models[<backend>]["vision"]`);
  the Vigilantia settings show it, the plugin has no model choice of its own. The order of the
  describers is in the settings ("Image describers (order)").
  Multi-image inputs are sent as a temporal sequence. The model is held in VRAM
  via `keep_alive` (default `30m`); in `live` mode `keep_alive` is forced to `-1`
  so the model stays permanently loaded for always-on surveillance (both the core setting `image_model`, see below).

GPU placement is automatic (`gpu_id: "auto"`). The chat LLM owns the fastest
compute class; the VLM and InsightFace co-locate on the *side-channel tier* (the
class below), with a soft floor of compute capability ≥ 7.0 (Volta+) so a slow
Pascal card is only used as a last resort. See `aifred/lib/vision_gpu_select.py`.

## Image model (core setting)

How the image model stays is, since 5c-2b, no longer a setting of the plugin but of the core (`image_model` in
`data/settings.json`, `aifred/lib/image_model.py`; UI: Settings → "Image model"), because the chat's image
description needs it too:

- **`mode`** — `on-demand` (default): the VLM loads when needed and stays `keep_alive` (typically 30 min); `live`:
  it stays loaded (`keep_alive=-1`) for always-on / doorkeeper surveillance, loads when switched on and at server
  start, while its space is held, and is unloaded as soon as that no longer holds (reserve off, back to on-demand, the
  last plugin with the need switched off; `image_model.follow_live`).
- **`reserve`** — hold its space on the cards even without a plugin that needs it.
- **`host`**, **`keep_alive`**, **`num_ctx`** — the Ollama side channel (in the file only).

The plugin reports `needs_image_model` (while it is on): a tool may look at a camera in the middle of an answer, so
the core holds the image model's space (`image_model.space_held`), whether the eye is armed or not.

## Configuration

All settings live in `aifred/plugins/tools/vigilantia/settings.json` and are loaded
fresh on every call, so you can tune them from the plugin manager without
restarting. Key groups:

- **`face_recognition`** — `providers`, `gpu_id` (int / `"auto"` / `null` for
  CPU-only), `det_size`, `model_name` (`buffalo_l`), `threshold_known`,
  `threshold_unsure`, `retention_days`, `gc_describe` and `gc_prune` (the two
  switches of the cleanup run, on by default; all three are changed in the plugin form, not on the Vigilantia page).
- **`watch`** — `default_fps`, the motion thresholds (`motion_min_area_ratio`,
  `motion_history_frames`, `motion_var_threshold`, `motion_warmup_frames`),
  `min_event_interval_sec`, `save_event_frames`, `run_face_detect_on_motion`,
  `burst_interval_sec`, `burst_linger_sec`, `preroll_sec`.
- **`events`** — `default_query_limit` (the default `limit` of `vigilantia_query_events`). There is no retention
  per event type: the one retention `face_recognition.retention_days` applies.
- **`rtsp_cameras`** — list of RTSP/IP cameras (`name`, `host`, `port`, `path`,
  `cred`, optional `ptz` / `onvif_port`). Credentials **not** here, but via the
  CredentialBroker (`.env`).
- **`zone_masks`** — per-source painted zone mask (`cols`, `rows`, `cells` as
  digits 0–3, `enabled`); written by the zone editor.

Ollama must be reachable (default `http://localhost:11434`) and the configured
VLM must be pulled. InsightFace requires `insightface` + `onnxruntime` (GPU or
CPU) installed.

## Data

Everything Vigilantia stores lies under `data/vigilantia/` (`config.VIGILANTIA_DIR`):

| Place | Content |
|---|---|
| `vigilantia.db` | cameras, events, persons with their face embeddings (`config.VIGILANTIA_DB_PATH`) |
| `faces/` | face crops: `enroll/face_<id>/` for good, `<camera>/<date>/` deleted after the retention; under `/_upload/face_crops/` |
| `preview.json` | the live view's settings (`config.VIGILANTIA_PREVIEW_FILE`) |
| `toolcall/`, `motion/`, `photos/`, `films/`, `recordings/` | the cameras' pictures and films, each folder on its own under `/_upload/vigilantia/<folder>/` |
| `models/` | the person detector's weights (`VISION_MODELS_DIR`) |

Only the picture and film folders are served (the plugin's `upload_folders`); the database, `preview.json` and
`models/` are never reachable under `/_upload/` and never a channel's attachment.

## Usage examples

- "Take a photo of the front door." → `vigilantia_capture`
- "What do you see on the webcam right now?" → `vigilantia_analyze`
- "Remember this person as Alex." → `vigilantia_enroll_face` (repeat for more angles)
- "Watch the entrance and tell me if someone shows up." → `vigilantia_start_watch`
- "Who was at the door today?" → `vigilantia_query_events`
