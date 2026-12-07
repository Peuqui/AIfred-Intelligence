# Portal Channel Plugin

> **Deutsche Version:** [portal.md](../../../de/guides/plugins/portal.md)

**File:** `aifred/plugins/channels/portal_channel/`

Channel plugin for the surveillance cameras at the house doors (tested with a Reolink TrackMix). The doors are a
**list**: each door is a camera and a room (the door's name), and AIfred speaks through its speaker. The channel
can listen on request (section "Listening"); on its own it only reacts to an alert that says who is at the door —
the visitor conversation (section "Visitor conversation"). It has no allowlist. Which function needs what
(Vigilantia, FreeEcho.2, the doors table) stands in the section "Requirements / how it fits together".

## Requirements / how it fits together

The channel speaks and listens at the door; it does not recognise who stands there. What it does and when depends on
who sends it a message and what else is on:

| Function | Needs Vigilantia? | Needs otherwise |
|---|---|---|
| Announcements at the door (the announce tool, Horarium, alert rules, recordings from the pucks, the tool's question) | no | the doors table complete (name, address, user, password), the channel on |
| Intercom puck ↔ door (the answer after an announcement) | no | FreeEcho.2 on; the switch "Listen for an answer after an announcement" (on), the door free, no calibration |
| Talk button in the live view (speaking from the browser into the door) | **yes** — the button stands in Vigilantia's live view | the portal on; who speaks is the signed-in user |
| Visitor conversation (the door greets and talks itself) | **yes** — only Vigilantia makes messages with people | see below |

**How the door knows who stands there:** the only producer of a message with people is Vigilantia — a **face alert**
of the watcher (face recognition, `face_known` / `face_unsure` / `face_unknown`) that carries the recognised people
with their way of being addressed. A person alert without a recognised face (YOLO) carries no people and stays an
announcement at the door. For the message to start a visit:

- Vigilantia is on, the eye armed, and the camera's watch runs with face recognition; the camera sends its alerts to
  the portal channel (Vigilantia's notification rules, the sink `portal`; the
  [alert pipeline](../../architecture/proactive-alerts.md) describes the way).
- The door takes the message only from its source: its "Source of the alerts" column names the camera's source, as
  Vigilantia grants it (`cam/rtsp_<name>`).
- The switch "Talk to visitors" is on (off by default), and the agent at the door exists, is on and has no tools.
- Known visitors are greeted by name when they stand in Vigilantia's persons (the choice "At the door" — face data,
  then). Without face data everyone is a stranger and is greeted only within the hours for strangers.

With Vigilantia off no message with people arrives — there are no visits; everything else in the table keeps
running. The sections below explain the functions in detail and do not repeat this.

## How it speaks

The camera offers its speaker as the **ONVIF backchannel** of its RTSP server: a DESCRIBE on the stream with the header
`Require: www.onvif.org/ver20/backchannel` returns a third track `PCMU/8000 sendonly`. Per announcement:

1. The text goes through the TTS service (`lib/speech_synthesis`, in the sender's voice, language from the channel's
   setting). The service delivers the speech piece by piece, per sentence or paragraph.
2. ONE ffmpeg per announcement turns the 48 kHz PCM into 8 kHz mono continuously (`speech.spoken_samples`: the PCM goes in piece
   by piece, the 8 kHz samples come out piece by piece, with no seam between the pieces); the door's volume applies to every
   piece. The result becomes G.711 µ-law.
3. One **backchannel session per announcement**, **opened as soon as the first piece of speech is there** (not before: the
   visitor would hear silence while the service works): DESCRIBE, SETUP (`RTP/AVP/TCP;interleaved=0-1`), PLAY, RTP packets of
   20 ms in real time on the same connection, TEARDOWN, close the connection. The first sentence sounds at the door as soon as
   it is finished; the following ones are made meanwhile. The silence of the field "Silence before the announcement" (default 0.5 s) stands before the text and
   that of "Silence after the announcement" (0.5 s) after the end of the speech (the programme of the device test of 05.12.2026,
   where opening took 140 ms); both are read with every announcement. **If the next piece is not there in time, the channel sends silence in the beat** (the packets go on, no gap in
   the RTP stream; the speech then continues exactly where it was). How long that bridging lasted in total is in the log.

**Tones before and after every announcement** (as on the puck, Peuqui 06.12.2026): before anything the door says
(announcement, answer, a recording from the puck) the tone of the field "Tone before every announcement" sounds, after it the
one of "Tone after every announcement". The defaults are the puck's: Dong-Ding before, Ding-Dong after (`notification_wav` and
`notification_end_wav` in `freeecho2.conf`). The choice is "Off" and every file in the plugin's `sounds/` folder (copied
from FreeEchoDot2 `audio_samples/`: Ding, Dong, Ding-Dong, Dong-Ding, ping, pong). The tone before is there at once: the
backchannel opens with it, it sounds while the TTS service is still making the speech. The tone after comes only after what
was said in full, not after an announcement that was stopped or failed. Both go through the same stream as the speech (the
door's volume, half duplex: the door is deaf during the tones too). The one place is `speech.with_tones`, used in
`_say_at_door`; a file that is gone is an error of the announcement, not silence.

The backchannel client lives in one place: `backchannel.py` (`RtspSession`, `tracks_of`, `mulaw`, `SampleStream`, `send`,
`speak`). The channel and the test script both use this module. The samples travel through a `SampleStream` from the producer
(the channel on the event loop, feeding the TTS stream) to the sender: the sender thread (`asyncio.to_thread`, never on the
event loop) takes packet after packet in real time and checks a stop signal before each one. A file (a recording, the test
script's programme) is the same stream, only complete at once (`SampleStream.complete`): there is ONE way to send.

An announcement takes the same path as with every channel that speaks in rooms: the announce tool, Horarium and the
alert rules name the channel `portal` (target empty or `*` = all doors, otherwise the name of a door); `announce_rooms`
then returns the names of the doors meant (an unknown name: none). `send_reply` looks the door up by the room's name; a
door that does not exist is an error naming it. When an announcement fails (camera not reachable, login refused, no
backchannel, TTS without audio) the channel reports the error with its reason and traceback in the log and the room
counts as not reached. If the TTS stream breaks off in the middle of an announcement, the announcement ends after what has
been said (loudly in the log) and the caller gets the error "the speech stream broke off"; if the service delivers nothing at
all, the backchannel is never opened (with a tone before, only that sounds, without the tone after). Per announcement the log carries: the time to the first audio and to the whole speech from
the TTS service (`speech.py`), and in the channel's line the time to the first finished piece, the opening of the backchannel,
**the first sound at the door counted from the request** (after the door's lock; the lead silence "Silence before the announcement" is included),
the sending time and the time bridged with silence.

**One announcement at a time per door, different doors at the same time:** the channel holds one `asyncio.Lock` per door
around TTS and sending. Two backchannel sessions at one camera are untested (whether they disturb each other); the owner
decided so (05.12.2026). There is no lock over all doors.

## Recordings: intercom messages from the pucks

The channel tells the core that it also plays **finished recordings** at the door (`plays_recordings`, `play_recording`).
This is how an intercom message at the puck ("Hallo Durchsage, an Portal, ich komme gleich") reaches the door without
FreeEcho.2 and Portal knowing each other: the core asks every channel that is on
(`message_processor.recording_rooms_of_other_channels`), and the intercom calls `play_recording_in_room`.
`play_recording` converts the WAV with ffmpeg to 8 kHz mono (one single piece that is complete at once), puts the same silence
before and after, and sends through the same path as `send_reply`: a shared helper (`_say_at_door`) holds the **door's lock**, so a recording and a spoken text at
one door run one after the other. Errors (unknown door, ffmpeg, camera not reachable, no backchannel) go up with their
reason; the intercom then reports the door as not reached. "To all" at the puck never reaches the doors, only a door's
name does. In the intercom's "voice" mode the door speaks only the message, without the caller's room (text and paths:
`docs/en/architecture/message-hub.md`, section Intercom).

## Intercom with the puck

An announcement from inside the house is a request to listen at the door (the microphone is otherwise open only on
request). The announcement tells the channel which room it came from (`play_recording_in_room` with `reply_to`: the
sender's channel and room); afterwards the door listens **once** — within the form's "wait for an answer" — and what
the visitor says goes back as a **recording** (their voice, not the recognised text) to exactly that room:
`visits.listen_for_reply` writes the utterance as a WAV (16 kHz mono, the microphone's format) to a temporary file and
plays it there through the core (`play_recording_in_room`, again with `reply_to`: the door's channel and room). The
file is gone afterwards, also when playing it back fails; an error there is logged with its traceback, and the
announcement itself still counts as sent. Without an answer the log says so.

**When the door listens:** only while the switch "Listen for an answer after an announcement" is on (default: on),
no calibration is running (the answer's recognition would take exactly the GPU the measurement holds) and the door is
free (no visit or question runs at it). Otherwise the door only plays, as without the announcement from inside the
house, and the reason is in the log. The listening runs as its own task under the door's entry (the door counts as
occupied, no visit starts beside it), but it never holds up the announcement's caller: `play_recording` is done once
the recording was at the door. Switching the channel off ends the listening and closes the microphone. There is no
pause after the listening — the pause belongs to a visit.

**Half duplex, like a walkie-talkie:** while the door speaks (the announcement, then its echo) it is deaf; what the
visitor says goes back as a recording, and "reply" at the puck goes back to the door (the puck channel's reply
window, see `docs/en/architecture/message-hub.md`, section Intercom). This makes a back and forth in which only one
side speaks at a time.

## Listening

The camera delivers its microphone as the audio track of every RTSP stream (AAC, 16 kHz). `PortalChannel.listen(room)`
returns a `Listening` (`listening.py`) that is used as `async with`; `next_utterance(timeout_s)` returns what a visitor says
as text (`Heard`: the text, the utterance, how long the recognition took and the time the text was there; `None` when the
time runs out first). The channel holds a conversation only as a visit (section "Visitor conversation"); whoever calls
`listen` otherwise is the caller (the test script's `hear`).

**The microphone never runs permanently.** It opens only on request (a conversation, later after AIfred's greeting; an
explicit request to listen, that is the test mode `hear` or later a user who listens in) and only inside the `async with`.
When the block is left, at its end as well as by an error in the middle of listening or by a cancellation, ffmpeg is ended
(forced after 5 s and logged loudly) and the reader thread ends; a stall while opening (the stream delivers nothing, login
refused) ends the process too and reports ffmpeg's own words. Nothing opens the microphone by itself, not even the start of
the channel: `listener_loop` runs nothing. Without a request there is no microphone process (test:
`test_no_microphone_process_runs_without_a_request`).

**From pieces to utterances:** `microphone.py` (`Microphone`) starts ffmpeg (16 kHz mono, 16 bit) and cuts the stream into
pieces of 20 ms with their arrival time (one thread; `on_piece` is called there, `Listening` hands the pieces over with
`loop.call_soon_threadsafe` into an `asyncio.Queue`). The camera's login stands in ffmpeg's URL and is visible in the
process list of this machine while the microphone is open. `utterances.py` (`UtteranceDetector`, pure logic) finds the
utterances in them: the level of a piece is its RMS in dBFS, averaged over 100 ms; the background is a low quantile of the
levels of the last seconds while nobody speaks (it stands still during an utterance). Each utterance goes as WAV (16 kHz
mono) through `transcribe_audio_auto` (language = the channel's setting) in a thread; an empty recognition does not count as
an utterance (it is logged). The log carries: opening the microphone with the time to the first sound, each utterance
(duration, peak level, background, why it ended), the recognition's duration and the number of characters; the recognised
text itself is not logged.

All numbers are fields of the plugin's form (the ONE list `SETTINGS` in `config.py`; `credential_fields` builds the form from it,
fields of the same group stand in one row). An empty field is the default; the values live in the channel's `settings.json` and in the
environment (`PORTAL_<KEY>`, read through the credential broker). A change applies without a restart: the announcement's and the echo
tail's with every announcement, the listening's when the microphone opens (`DetectorSettings.from_form`; the detector itself reads no
environment, a conversation in progress keeps its values), the time limits with every connection. Durations in ms are converted by
`setting_seconds` in the one place; the detection counts in pieces of 20 ms (hence the smallest unit of 20 ms). The source of the
defaults is the device test of 05.12.2026 with the TrackMix (background about -50 dBFS RMS, the owner's speech -28 to -38 dBFS RMS,
also well recognised turned away; a tone from its own speaker arrived in the microphone at -5.8 dBFS against -73 dBFS background,
0.43 to 0.47 s after sending):

| Field | Key | Default | Bounds | Meaning and origin |
|-------|-----|---------|--------|--------------------|
| Language of the announcements | `PORTAL_LANGUAGE` | de | de, en | Language of the speech output (and of the speech recognition when listening). |
| Silence before the announcement (ms) | `PORTAL_LEAD_SILENCE_MS` | 500 | 0 to 5000, whole number | Silence before the text, so that the speaker's amplifier does not start up into the first syllable; the same programme as the audio test of 05.12.2026, whose speech was heard loud and clear. |
| Silence after the announcement (ms) | `PORTAL_TAIL_SILENCE_MS` | 500 | 0 to 5000, whole number | Silence after the end of the speech, so that the end is not cut off at the TEARDOWN (the same audio test). |
| Start of speech: distance above the background noise (dB) | `PORTAL_START_DB` | 12 | 1 to 60 | Beginning: the level lies this far above the background noise. +12 dB over -50 dBFS is -38 dBFS, the quiet end of the measured speech. |
| Start of speech: loud for at least (ms) | `PORTAL_START_MIN_MS` | 200 | 20 to 2000, whole number | How long the level must stay above the threshold; 200 ms keep a click or a bang out. The averaging (see below) counts in: a burst from about 0.12 s and 20 dB over the background is already enough. |
| End of speech after silence of (ms) | `PORTAL_END_SILENCE_MS` | 3000 | 20 to 30000, whole number | End: how long it must be quiet below background + `PORTAL_END_DB`. Default as on the puck (the form of FreeEcho.2 offers 3000 ms); with 0.8 s a visitor who paused to think in mid-sentence was cut off (Peuqui, 06.12.2026). |
| End of speech: distance above the background noise (dB) | `PORTAL_END_DB` | 6 | 1 to 40 | Below background + 6 dB counts as quiet (-44 dBFS over a background of -50 dBFS, under the dips of speech). |
| Lead before the start of speech (ms) | `PORTAL_UTTERANCE_LEAD_MS` | 300 | 20 to 5000, whole number | The pieces just before the recognised beginning belong to the utterance (the first syllable is quieter than the threshold). |
| Longest utterance (s) | `PORTAL_UTTERANCE_MAX_S` | 30 | 1 to 600 | Whoever speaks on and on (monologue, steady noise) is cut here and handed over in parts, not held without end (as long as the puck's longest utterance). |
| Deaf after the announcement for (ms) | `PORTAL_ECHO_TAIL_MS` | 800 | 0 to 5000, whole number | Tail of half duplex (see below): the echo is loud (-5.8 dBFS) and arrives 0.47 s after sending; the speaker's own sound dies away within the rest. |
| Background noise: time window (s) | `PORTAL_NOISE_WINDOW_S` | 5 | 2 to 60 | The background is the quantile of the levels of the last seconds while nobody speaks. |
| Background noise: share of the quietest pieces (%) | `PORTAL_NOISE_PERCENT` | 20 | 1 to 99, whole number | Which quantile: a low one stays at the noise although speech fills a part of the window. |
| Background noise: learning time before detection (s) | `PORTAL_NOISE_WARMUP_S` | 1 | 0.1 to 2 | Nothing is detected before this much background has been seen. The bounds see to it that the warm-up always fits into the window (at most 2 s against at least 2 s). |
| Level averaged over (ms) | `PORTAL_SMOOTHING_MS` | 100 | 20 to 1000, whole number | The level of a piece is the power mean of the last so many ms (it also stretches a short burst by that much): single pieces of speech dip far below their average (plosives, gaps between syllables), and speech at -38 dBFS lies close to the start threshold. |
| Microphone: wait for the first sound (s) | `PORTAL_MIC_TIMEOUT_S` | 10 | 1 to 120 | How long opening the microphone waits for the stream's first sound (login, DESCRIBE, SETUP). |
| Connection to the camera: time limit (s) | `PORTAL_CONNECT_TIMEOUT_S` | 10 | 1 to 120 | How long the TCP connect and every answer of the camera wait (`RtspSession`; the module knows no configuration, the time comes as a parameter from the caller). |

**What stays fixed is format or protocol, not a setting:** the clocks (8 kHz backchannel, 16 kHz microphone), the packet size of 20 ms,
the µ-law table, the microphone's piece of 20 ms (`MIC_CHUNK_S`, the unit the detection counts in), the full scale dBFS is measured
against, the level of digital silence (-100 dBFS, the logarithm of zero has no value), the ONVIF name of the backchannel, the range
of ports and of the volume, the defaults of the doors table and the language `de`, the number of ffmpeg error lines in the log (10),
the read size of the conversion and the 5 s that ffmpeg and the threads get to end after the close before they are forced.

**Half duplex:** the door's own speaker comes back into its microphone very loudly. So the door is deaf while it speaks and
the field "Deaf after the announcement for" (default 0.8 s) after that. The marker is ONE place per door in the channel (`PortalChannel._speaking`, a
`Speaking(start, until)`): `_say_at_door` sets it before sending (until infinity: the duration is not known beforehand, the rest
of the speech is still being made) and ends it when sending is over, also on an error, at the end of sending plus the tail. If the
announcement is cancelled, the sender thread really stops: it ends after the packet it is sending, the session ends with
TEARDOWN, ffmpeg is ended and the speech that is still being made is dropped (`TTSBuffer.discard`); the tail runs from that
actual stop (no more "deaf until the planned end"). Listening reads it for each piece: what arrives in that time (the piece's
arrival time) is discarded, and an utterance in progress is forgotten (`UtteranceDetector.reset()`). Speech and recordings
from the puck (`play_recording`) both go through `_say_at_door` and so mark alike.

## Visitor conversation

An alert of the alert bus that says who is at the door (people in its metadata) is **never** read out at the door:
"a face was recognised: Peter" would tell everyone standing there. It starts a visit, or it is dropped, loudly in
the log with its reason: the switch "Talk to visitors" is off (off by default), the alert's source is not the one
the door takes in its "Source of the alerts" column, a visit already runs at the door, the door rests in the pause
after its last visit, the agent set for the door does not exist, is switched off or has tools, or nobody may be
addressed. A message without people stays an announcement as before.

**Who the door addresses:** a known visitor (recognised and set to "At the door") is greeted by name at any time —
with their own greeting from Vigilantia's persons when they are the only one and have one, else with the greeting
for known visitors and the names together ("Anna and Ben"). A stranger is talked to only within the hours for
strangers, with the greeting for strangers; beside known visitors strangers count no extra. When nobody is
addressed, there is no visit.

**The course:** the visit runs as a task of its own, at most one per door; afterwards the door rests for its "Pause
after a visit". The greeting goes out at once, without a model, spoken in the agent's voice at the door, and is kept
in a session of the visit's own ("Visit at <door>, <date time>", in the language of the announcements; a visit's
title belongs to the door, the session is only its own). Then the door listens — the microphone is open only while
the visit runs — and answers: as soon as a sentence of the visitor is recognised, the "Tone after a recognised
sentence" (the pong) sounds, then the form's agent gets the sentence as a turn of its own (no intent detection, in
the language of the announcements) and its answer is spoken at the door. The visit ends when the visitor has said
its sentences or its time is up — the door then says the "Farewell" — or, when the visitor stays quiet, without one.
After that the microphone is closed.

**The summary:** when the visitor said at least one sentence, the visit's agent afterwards writes a summary for the
residents — a task turn in the visit's session: who was there (as they named themselves or as they were greeted),
what they wanted, what message they left, and a call-back number, if one was given. It is **not** spoken at the
door; it stands in the visit's session.

**Inward:** within the hours of "Message inward" the summary goes to every row of the "message inward" table
(channel and target; the target as always: empty the channel's default, `*` every room of a channel that speaks in
rooms), as a message of the visit's agent with the subject "Visit at <door>". A row that cannot be reached does not
keep the others from theirs; outside the hours nothing goes out, the session keeps the summary all the same.

**Deleting:** the session of a visit (conversation and summary) is deleted for good after the days of the field
"Keep visits" — once a day at the core's fixed maintenance hour, by a privacy part of the plugin that runs while the
channel is switched off too. Nothing goes to the trash; the doors' sessions without a visit (announcements) stay.

## Sending AIfred to the door

The user can send their agent to the door themselves: in their session they say e.g. "go and ask at the door what
they want", and the agent calls the tool `portal_ask_at_door` (tool tier "communicate"; the channel must be on). The
course is in `visits.ask_at_door`:

- The **question** is **spoken at the door**, in the voice of the agent that called the tool — the same way as a
  visit (tones, silence before and after, half duplex). Everyone at the door is listening: the tool's description
  tells the model to put nothing personal into the question; the rules of the section "Security at the door" hold
  for it as for everything spoken there.
- The door **hears one answer**: the microphone is open only for this question, within the form's "Wait for an
  answer" (there is no pong). What is recognised is the **tool's result** and comes back into the user's session
  like that — the job stays there, nothing more of it is said at the door. The answer is a stranger's input; the
  tool result says so to the model too.
- If it stays **quiet** within the wait, the result says so plainly ("heard" false, empty answer) — no error.
- The exchange stands **in a session of its own** ("Asked at the door: <door>, <time>", in the language of the
  announcements; the wording of the question and the visitor's answer are kept in it). Like a visit's session it is
  deleted after the days of "Keep visits".

**One thing at a time per door:** while a visit runs at the door (or another question), the tool is refused with the
error that a conversation is running there; while the question runs the door counts as occupied — no visit alert
starts beside it. While a **calibration** runs the question is refused too (speaking would take exactly the graphics
card the measurement holds). After the question the door does **not** rest — the pause belongs to a visit. The
"Talk to visitors" switch does not apply here: it only switches the door's own addressing; the tool exists as long as
the channel is on. If the channel is switched off while a question runs, the question ends (the microphone closes)
and the tool call gets the error.

## Speaking from the browser

In the cameras' live view a talk button stands at a camera when a door hangs at the same address as the camera: the
user holds the button down and speaks, and on release the recording goes over the core to the door and is played
there — the same way as an announcement (tones, silence before and after, half duplex, one thing per door). The
core answers the question "can somebody speak at this camera?" from the door table (the "address" column counts,
compared without a scheme and a port, case ignored); who speaks there is the signed-in user — their name stands in
the service's log as the door line's label. The live view's interface is independent of this and names no channel.
While it sends, the button is greyed out ("Sending …"); whatever goes wrong (channel off, camera unreachable)
stands as text beside the button.

## Security at the door

The door is the most public way into the house. For everything AIfred says there: **nothing is given away at the
door** (Peuqui, 06.12.2026). The conversation with visitors is built (section "Visitor conversation"); these rules
hold for everything spoken there — and the agent at the door answers without tools, because a visitor could
otherwise read a calendar through even the lowest tool tier.

- **A recognised face is a convenience, not an identity card.** A photo on a phone or poor light fool the recognition.
  What AIfred says only because of a face must be harmless even when a stranger stands there.
- **The door service knows nothing it could give away.** It gets no presence, no memory, no calendar and no other
  conversations. What a visitor says is foreign input; a ban in the prompt does not hold against it, missing knowledge
  does.
- **The answer is always the same,** whether anyone is home or not: wording, course and timing. The door cannot be used
  to find out whether the house is empty.
- **Strangers** can leave a message ("Thank you, I will pass it on."), never "nobody is home" or "he is coming". The
  message goes inside (a puck or an outward channel) without the visitor noticing the way. Standing instructions of the
  owner ("parcels in front of the garage, please") always apply the same.
- **Known guests** are greeted by their choice "At the door" in Vigilantia's persons (by name, not, like strangers);
  messages left for a person are released by the owner on purpose.
- **There is nothing personal at the door,** not for the owner either (morning briefing, appointments, mail): the door
  stays public, there is no second factor for it (Peuqui, 06.12.2026).
- **Nothing is ever switched through the door:** no opening the door, no alarm system, no jobs, no purchases.
- The owner can take over at any time (puck, live view); then he gives the presence away himself, on purpose.

## Configuration

Settings in the plugin's gear; its own environment variables, the credentials of other plugins are not read. The
channel can be switched on as soon as at least one door is complete (name, address, user, password).

**The "Doors" table**, one row per door:

| Column | Description |
|--------|-------------|
| Name (= room) | The door's name, also the room that announcements, jobs and alert rules name. Required, unique per door. |
| Address | The camera's address in the network. Required. |
| Port | RTSP port, 1 to 65535; empty = 554. |
| Speaker stream | Stream whose DESCRIBE offers the backchannel; empty = `h264Preview_01_main`. |
| Microphone stream | Stream whose audio track is the microphone; empty = `h264Preview_01_sub` (listening and the test script read it). |
| Volume (%) | Makes the sound at this door quieter, 1 to 100 (amplitude); empty = 100, as loud as the camera is set. 60 % sounds only a little quieter, it gets clearly quieter from about 30 to 40 %. Applies to spoken text and puck recordings alike (`backchannel.scaled`, in the one place `_say_at_door`). |
| Source of the alerts | The source of an alert event, as Vigilantia names it (e.g. `cam/rtsp_reolink`): only an alert of this source starts a visit at this door; empty means the door takes no alert as a visit — it is only announced to. |
| User | The camera's user. Required. |
| Password | The camera's password (password field). Never shown: an empty field keeps the stored one, typing replaces it. |

The rows (without the password) are stored in `aifred/plugins/channels/portal_channel/doors.json` (machine-local, kept
out of Git), the passwords in the credential broker, that is in the `.env`, per door as `PORTAL_DOOR_<id>_PASSWORD`. The
id is a hash of the name: a name may hold spaces and umlauts, an environment variable may not, and two different names
must never end up in the same variable. The price: **the password hangs on the name.** Renaming a door means entering the
password again (the form refuses it otherwise, naming the door), and a deleted or renamed door takes its old password
out of the `.env`. Saving is all or nothing: one wrong row (name, address or user missing, name twice, port out of
range, no password) refuses the whole table.

**Table "Message inward"**, one row per delivery:

| Column | Description |
|--------|-------------|
| Channel | The channel the summary of a visit goes to (a choice: every channel but the portal itself). Required. |
| Target | The target in the channel, free: empty takes the channel's default, `*` means every room of a channel that speaks in rooms. |

The rows are stored in `aifred/plugins/channels/portal_channel/inward.json` (machine-local, kept out of Git).
Saving is all or nothing: one wrong row (no channel, the portal itself, a channel that does not exist) refuses the
whole table. Whether and when the summary of a visit is delivered belongs to the visit conversation.

The other fields are `PORTAL_LANGUAGE` (the language of the announcements for the TTS service, `de` or `en`), `PORTAL_START_TONE` and
`PORTAL_END_TONE` (the tones before and after every announcement, see "How it speaks") and the numbers of the
announcement, the listening and the time limits: names, defaults, bounds and origin are in the table in the section "Listening";
they are fields of the form, no longer constants in the code. A value outside its bounds is refused when saving.

**The fields of the conversation at the door** (each with its explanation in the form, an empty field is the default;
what happens with them is in the visit conversation):

| Field | Key | Default | Bounds | Meaning |
|-------|-----|---------|--------|---------|
| Talk to visitors | `PORTAL_VISIT_ENABLED` | Off | Off, On | Switches the visit conversation at the door on; off, the door stays an announcement. |
| Listen for an answer after an announcement | `PORTAL_REPLY_LISTEN` | On | Off, On | Opens the door's microphone once for the answer wait after an announcement from inside the house; what the visitor says goes back as a recording to the room the announcement came from (section "Intercom with the puck"). Off: the door only plays and does not listen. |
| Agent at the door | `PORTAL_VISIT_AGENT` | `tuerdienst` | the switched-on agents without tools | The agent a visitor talks to: it answers without tools (see "Security at the door"). If a chosen agent is granted tools later, the door takes no visit alert any more until another agent is chosen. |
| Talk to strangers from (hour of day) | `PORTAL_STRANGER_FROM_HOUR` | 7 | 0 to 23, whole number | Strangers (no recognised name) are talked to only within this window; a known name at any time. |
| Talk to strangers until (hour of day) | `PORTAL_STRANGER_TO_HOUR` | 22 | 0 to 23, whole number | The second hour of the window for strangers. |
| Pause after a visit (s) | `PORTAL_VISIT_PAUSE_S` | 180 | 0 to 3600 | For this long the door takes no new alert as a visit; 0 switches the pause off. |
| Most sentences of the visitor | `PORTAL_VISIT_MAX_SENTENCES` | 5 | 1 to 20, whole number | After this many sentences the visit ends and AIfred says goodbye. |
| Most a visit lasts (s) | `PORTAL_VISIT_MAX_DURATION_S` | 180 | 10 to 1800 | After at most this many seconds the visit ends. |
| Wait for an answer (s) | `PORTAL_VISIT_ANSWER_WAIT_S` | 10 | 2 to 60 | This long AIfred waits for the visitor's next sentence; silence ends the visit without a farewell. |
| Greeting for known visitors | `PORTAL_GREETING_KNOWN` | "Good day, {name}! This is AIfred, the butler. …" | Text | `{name}` is the known visitor's name; empty = the default in the language of the announcements (the placeholder shows it). |
| Greeting for strangers | `PORTAL_GREETING_STRANGER` | "Good day, this is AIfred, the butler. …" | Text | What the door says to a stranger. |
| Farewell | `PORTAL_FAREWELL` | "Thank you, I will see to it. Goodbye!" | Text | What the door says when the visit ends. |
| Tone after a recognised sentence | `PORTAL_HEARD_TONE` | `pong.wav` | Off or a file of `sounds/` | Sounds as soon as a sentence of the visitor has been recognised, before AIfred answers. |
| Keep visits (days) | `PORTAL_VISIT_RETENTION_DAYS` | as `SESSION_TRASH_RETENTION_DAYS` (7) | 1 to 3650, whole number | This long a visit's session stays; after that the plugin's privacy part deletes it for good. |
| Message inward from (hour of day) | `PORTAL_INWARD_FROM_HOUR` | 7 | 0 to 23, whole number | Within this window the summary of a visit is delivered to the rows of the "message inward" table. |
| Message inward until (hour of day) | `PORTAL_INWARD_TO_HOUR` | 22 | 0 to 23, whole number | The second hour of the window for the delivery inward. |

## Test script

`scripts/door_audio_test.py` tests a camera by hand. `--door NAME` picks the door from the table; without it the only
door is used, with several doors the script stops and lists their names. `--host`, `--port`, `--user`, `--password`,
`--speaker-path`, `--mic-path` replace single values for one run (a password on the command line is visible in the
process list); with no door in the table, address, user and password from the command line are enough:

```bash
AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.channels.portal_channel.scripts.door_audio_test probe
```

| Mode | Effect |
|------|--------|
| `probe` | Only asks what the camera offers (RTSP DESCRIBE): the tracks, among them `PCMU/8000 sendonly`. Plays nothing, records nothing. |
| `prepare` | Only builds what would be sent (the sounds of the pucks: ping, pong, Ding-Dong, Dong-Ding, and a sentence) as `sent.wav`. Plays nothing. |
| `listen --seconds N` | Records the camera's microphone for N seconds. |
| `hear --seconds N [--say TEXT]` | Opens the door's microphone as the channel does (`listen`) and prints every recognised utterance with its times: end of the speech recognised → text in ms, duration of the recognition, device, text. With `--say` the door first speaks the text through the same path as the channel (`send_reply`): this tests half duplex, the echo must not produce an utterance. Works through the door of the table, without `--host` and the like. |
| `play` | The sounds and a spoken sentence at the speaker while the microphone records along; then the evaluation (delay and level of each sound in its own microphone, looked for at its strongest frequency: ping 1000 Hz, pong 600 Hz). The sounds lie in the plugin's `sounds/`, copied from FreeEchoDot2. |

**`play`, `listen` and `hear` run only with the owner at the door:** `play` and `hear --say` are heard at the door, `listen`
and `hear` record at the door. The recordings lie in `.agent-orc/previews/door-test-<time>/` (`sent.wav`, `mic.wav`, `report.txt`). `probe`
and `prepare` are harmless at any time.

Tests: `tests/test_portal_backchannel.py` (µ-law, SDP, RTP packets, `SampleStream` with gap and stop, sessions, ffmpeg, the
microphone evaluation; the session without a camera: `tests/fake_portal_session.py`) and
`tests/test_portal_channel.py` (rooms, `send_reply`, `play_recording` including the intercom with the puck — the answer goes back as a recording, the switch off, the door busy, the calibration, returning before the listening ends, the end when switched off —, the lock per door, with the fake TTS service, without a camera; at the
end sending from the first sentence on in real time: the backchannel opens with the first piece, a late piece, volume per piece,
cancellation, seamless conversion) and
`tests/test_portal_visits.py` (the visitor conversation: trigger and refusals, who the door addresses, greeting, listening and
answering, the pong, the farewell, the summary and its delivery inward, the agent at the door, the daily privacy run) and
`tests/test_portal_ask.py` (the question the user sends their agent to the door with: spoken and heard, its own visit
session, no answer, refusals with a visit, a calibration and an unknown door, the door during and after the question,
the tool and the microphone) and
`tests/test_portal_settings.py` (the fields of the form: defaults, bounds, empty = default, refusals), `tests/test_portal_doors.py` (the table of the doors: checks, passwords, form, test script), `tests/test_portal_inward.py` (the table "message inward": rows, checks, form), `tests/test_portal_utterances.py` (the detection
on artificial level sequences), `tests/test_portal_listening.py` (listening with stand-ins for microphone and speech recognition, the
microphone process with a Python process instead of ffmpeg) and the half duplex and microphone section of `tests/test_portal_channel.py`
(marker per door, no microphone process without a request, none after the close, also after an error and a cancellation).
