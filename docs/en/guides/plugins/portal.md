# Portal Channel Plugin

> **Deutsche Version:** [portal.md](../../../de/guides/plugins/portal.md)

**File:** `aifred/plugins/channels/portal_channel/`

Channel plugin for the surveillance cameras at the house doors (tested with a Reolink TrackMix). The doors are a
**list**: each door is a camera and a room (the door's name), and AIfred speaks through its speaker. Listening does not
exist yet (the microphones come later), so the channel has no input and no allowlist.

## How it speaks

The camera offers its speaker as the **ONVIF backchannel** of its RTSP server: a DESCRIBE on the stream with the header
`Require: www.onvif.org/ver20/backchannel` returns a third track `PCMU/8000 sendonly`. Per announcement:

1. The text goes through the TTS service (`lib/speech_synthesis`, in the sender's voice, language from the channel's
   setting).
2. ffmpeg turns the 48 kHz PCM into 8 kHz mono, which becomes G.711 µ-law.
3. One **backchannel session per announcement**: DESCRIBE, SETUP (`RTP/AVP/TCP;interleaved=0-1`), PLAY, RTP packets of
   20 ms in real time on the same connection, TEARDOWN, close the connection. Half a second of silence stands before
   and after the text (the programme of the device test of 05.12.2026, where opening took 140 ms).

The backchannel client lives in one place: `backchannel.py` (`RtspSession`, `tracks_of`, `mulaw`, `send`, `speak`).
The channel and the test script both use this module. Sending blocks (socket, real time), so it runs in a thread
(`asyncio.to_thread`), never on the event loop.

An announcement takes the same path as with every channel that speaks in rooms: the announce tool, Horarium and the
alert rules name the channel `portal` (target empty or `*` = all doors, otherwise the name of a door); `announce_rooms`
then returns the names of the doors meant (an unknown name: none). `send_reply` looks the door up by the room's name; a
door that does not exist is an error naming it. When an announcement fails (camera not reachable, login refused, no
backchannel, TTS without audio) the channel reports the error with its reason and traceback in the log and the room
counts as not reached. The log also carries the time to the first audio and to the whole text from the TTS service, the
opening of the backchannel and the sending time.

**One announcement at a time per door, different doors at the same time:** the channel holds one `asyncio.Lock` per door
around TTS and sending. Two backchannel sessions at one camera are untested (whether they disturb each other); the owner
decided so (05.12.2026). There is no lock over all doors.

## Recordings: intercom messages from the pucks

The channel tells the core that it also plays **finished recordings** at the door (`plays_recordings`, `play_recording`).
This is how an intercom message at the puck ("Hallo Durchsage, an Portal, ich komme gleich") reaches the door without
FreeEcho.2 and Portal knowing each other: the core asks every channel that is on
(`message_processor.recording_rooms_of_other_channels`), and the intercom calls `play_recording_in_room`.
`play_recording` converts the WAV with ffmpeg to 8 kHz mono, puts the same silence before and after, and sends through the
same path as `send_reply`: a shared helper (`_say_at_door`) holds the **door's lock**, so a recording and a spoken text at
one door run one after the other. Errors (unknown door, ffmpeg, camera not reachable, no backchannel) go up with their
reason; the intercom then reports the door as not reached. "To all" at the puck never reaches the doors, only a door's
name does. In the intercom's "voice" mode the door speaks only the message, without the caller's room (text and paths:
`docs/en/architecture/message-hub.md`, section Intercom).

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
| Microphone stream | Stream whose audio track is the microphone; empty = `h264Preview_01_sub` (only the test script uses it for now). |
| Volume (%) | Makes the sound at this door quieter, 1 to 100 (amplitude); empty = 100, as loud as the camera is set. 60 % sounds only a little quieter, it gets clearly quieter from about 30 to 40 %. Applies to spoken text and puck recordings alike (`backchannel.scaled`, in the one place `_say_at_door`). |
| User | The camera's user. Required. |
| Password | The camera's password (password field). Never shown: an empty field keeps the stored one, typing replaces it. |

The rows (without the password) are stored in `aifred/plugins/channels/portal_channel/doors.json` (machine-local, kept
out of Git), the passwords in the credential broker, that is in the `.env`, per door as `PORTAL_DOOR_<id>_PASSWORD`. The
id is a hash of the name: a name may hold spaces and umlauts, an environment variable may not, and two different names
must never end up in the same variable. The price: **the password hangs on the name.** Renaming a door means entering the
password again (the form refuses it otherwise, naming the door), and a deleted or renamed door takes its old password
out of the `.env`. Saving is all or nothing: one wrong row (name, address or user missing, name twice, port out of
range, no password) refuses the whole table.

The only other field is `PORTAL_LANGUAGE`, the language of the announcements for the TTS service (`de` or `en`).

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
| `prepare` | Only builds what would be sent (three beeps and a sentence) as `sent.wav`. Plays nothing. |
| `listen --seconds N` | Records the camera's microphone for N seconds. |
| `play` | Three beeps and a spoken sentence at the speaker while the microphone records along; then the evaluation (delay and level of the beeps in its own microphone). |

**`play` and `listen` run only with the owner at the door:** `play` is heard at the door, `listen` records at the
door. The recordings lie in `.agent-orc/previews/door-test-<time>/` (`sent.wav`, `mic.wav`, `report.txt`). `probe`
and `prepare` are harmless at any time.

Tests: `tests/test_portal_backchannel.py` (µ-law, SDP, RTP packets, sessions, ffmpeg, the microphone evaluation) and
`tests/test_portal_channel.py` (rooms, `send_reply`, `play_recording`, the lock per door, with the fake TTS service, without a camera) and
`tests/test_portal_doors.py` (the table of the doors: checks, passwords, form, test script).
