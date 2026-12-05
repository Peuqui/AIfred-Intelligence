# Portal Channel Plugin

> **English version:** [portal.md](../../../en/guides/plugins/portal.md)

**Datei:** `aifred/plugins/channels/portal_channel/`

Channel-Plugin für die Überwachungskamera an der Haustür (getestet mit einer Reolink TrackMix). Die Kamera ist ein
Kanal mit genau einem Raum, **Portal** (Name einstellbar): AIfred spricht über ihren Lautsprecher. Zuhören gibt es in diesem Stand noch nicht
(das Mikrofon kommt später); der Kanal hat deshalb keinen Eingang und keine Allowlist.

## Wie gesprochen wird

Die Kamera bietet ihren Lautsprecher als **ONVIF-Rückkanal** ihres RTSP-Servers an: Ein DESCRIBE auf den Strom mit dem
Header `Require: www.onvif.org/ver20/backchannel` liefert eine dritte Spur `PCMU/8000 sendonly`. Pro Ansage:

1. Der Text geht durch den TTS-Dienst (`lib/speech_synthesis`, mit der Stimme des Absenders, Sprache aus der Einstellung
   des Kanals).
2. ffmpeg macht aus dem 48-kHz-PCM 8 kHz mono; daraus wird G.711 µ-law.
3. Eine **Rückkanal-Sitzung je Ansage**: DESCRIBE, SETUP (`RTP/AVP/TCP;interleaved=0-1`), PLAY, RTP-Pakete zu 20 ms in
   Echtzeit auf derselben Verbindung, TEARDOWN, Verbindung schließen. Vor und nach dem Text steht je eine halbe Sekunde
   Stille (so lief der Gerätetest vom 05.12.2026, Öffnen dauerte dort 140 ms).

Der Rückkanal-Client liegt an einer Stelle: `backchannel.py` (`RtspSession`, `tracks_of`, `mulaw`, `send`, `speak`).
Kanal und Testskript benutzen beide dieses Modul. Das Senden blockiert (Socket, Echtzeit) und läuft deshalb in einem
Thread (`asyncio.to_thread`), nie auf der Event-Loop.

Die Ansage spielt über denselben Weg wie bei jedem Kanal, der in Räumen spricht: das Ansage-Werkzeug, Horarium und die
Alarm-Regeln nennen den Kanal `portal` (Ziel leer, `*` oder der Name der Tür, Standard `Portal`); `announce_rooms` liefert dann diesen Namen. Schlägt eine
Ansage fehl (Kamera nicht erreichbar, Anmeldung abgelehnt, kein Rückkanal, TTS ohne Audio), meldet der Kanal den Fehler
mit Grund und Traceback im Log und der Raum gilt als nicht erreicht. Im Log stehen außerdem die Zeit bis zum ersten
Audio und bis zum ganzen Text des TTS-Dienstes, das Öffnen des Rückkanals und die Sendedauer.

## Konfiguration

Einstellungen im Zahnrad des Plugins; eigene Umgebungsvariablen, die Zugangsdaten anderer Plugins werden nicht gelesen.
Host, Benutzer und Passwort sind Pflicht (ohne sie lässt sich der Kanal nicht einschalten).

| Key | Beschreibung |
|-----|--------------|
| `PORTAL_CAMERA_HOST` | Adresse der Kamera im Netz. |
| `PORTAL_CAMERA_PORT` | RTSP-Port (Standard 554). |
| `PORTAL_SPEAKER_STREAM` | Strom, dessen DESCRIBE den Rückkanal anbietet (Standard `h264Preview_01_main`). |
| `PORTAL_MIC_STREAM` | Strom, dessen Audiospur das Mikrofon ist (Standard `h264Preview_01_sub`); vorerst nur vom Testskript benutzt. |
| `PORTAL_CAMERA_USER` | Benutzer der Kamera (`settings.json` des Plugins). |
| `PORTAL_CAMERA_PASSWORD` | Passwort der Kamera (Passwortfeld, gespeichert in `.env`). |
| `PORTAL_ROOM` | Name der Tür als Raum, Ziel von Ansagen und Aufträgen (Standard `Portal`). |
| `PORTAL_LANGUAGE` | Sprache der Ansagen für den TTS-Dienst (`de` oder `en`). |

## Testskript

`scripts/door_audio_test.py` prüft die Kamera von Hand (Kamera-Werte aus den Portal-Einstellungen; `--host`, `--port`,
`--user`, `--password`, `--speaker-path`, `--mic-path` ersetzen einzelne Werte für einen Lauf, ein Passwort auf der
Kommandozeile ist in der Prozessliste sichtbar):

```bash
AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.channels.portal_channel.scripts.door_audio_test probe
```

| Modus | Wirkung |
|-------|---------|
| `probe` | Fragt nur, was die Kamera anbietet (RTSP DESCRIBE): die Spuren, darunter `PCMU/8000 sendonly`. Spielt nichts, nimmt nichts auf. |
| `prepare` | Baut nur, was gesendet würde (drei Pieptöne und ein Satz), als `sent.wav`. Spielt nichts. |
| `listen --seconds N` | Nimmt N Sekunden das Mikrofon der Kamera auf. |
| `play` | Drei Pieptöne und ein gesprochener Satz am Lautsprecher, während das Mikrofon mitschneidet; danach die Auswertung (Verzögerung und Pegel der Pieptöne im eigenen Mikrofon). |

**`play` und `listen` laufen nur, wenn der Eigentümer an der Tür steht:** `play` ist an der Tür zu hören, `listen`
zeichnet an der Tür auf. Die Aufnahmen liegen in `.agent-orc/previews/door-test-<Zeit>/` (`sent.wav`, `mic.wav`,
`report.txt`). `probe` und `prepare` sind jederzeit harmlos.

Tests: `tests/test_portal_backchannel.py` (µ-law, SDP, RTP-Pakete, Sitzungen, ffmpeg, Auswertung des Mikrofons) und
`tests/test_portal_channel.py` (Raum, Einstellungen, `send_reply` mit dem Fake-TTS-Dienst, ohne Kamera).
