# Portal Channel Plugin

> **English version:** [portal.md](../../../en/guides/plugins/portal.md)

**Datei:** `aifred/plugins/channels/portal_channel/`

Channel-Plugin für die Überwachungskameras an den Haustüren (getestet mit einer Reolink TrackMix). Die Türen sind eine
**Liste**: jede Tür ist eine Kamera und ein Raum (der Name der Tür), AIfred spricht über ihren Lautsprecher. Zuhören
gibt es in diesem Stand noch nicht (die Mikrofone kommen später); der Kanal hat deshalb keinen Eingang und keine
Allowlist.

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
Alarm-Regeln nennen den Kanal `portal` (Ziel leer oder `*` = alle Türen, sonst der Name einer Tür); `announce_rooms`
liefert dann die Namen der Türen, die gemeint sind (ein unbekannter Name: keine). `send_reply` sucht die Tür nach dem
Namen des Raums; eine Tür, die es nicht gibt, ist ein Fehler mit ihrem Namen. Schlägt eine Ansage fehl (Kamera nicht
erreichbar, Anmeldung abgelehnt, kein Rückkanal, TTS ohne Audio), meldet der Kanal den Fehler mit Grund und Traceback im
Log und der Raum gilt als nicht erreicht. Im Log stehen außerdem die Zeit bis zum ersten Audio und bis zum ganzen Text
des TTS-Dienstes, das Öffnen des Rückkanals und die Sendedauer.

**Eine Ansage nach der anderen je Tür, verschiedene Türen gleichzeitig:** Je Tür hält der Kanal ein `asyncio.Lock` um
TTS und Senden. Zwei Rückkanal-Sitzungen an einer Kamera sind ungetestet (ob sie sich stören); der Eigentümer hat das
so entschieden (05.12.2026). Ein Lock über alle Türen gibt es nicht.

## Aufnahmen: Durchsagen von den Pucks

Der Kanal meldet dem Kern, dass er auch **fertige Aufnahmen** an der Tür abspielt (`plays_recordings`, `play_recording`).
So erreicht eine Durchsage am Puck („Hallo Durchsage, an Portal, ich komme gleich“) die Tür, ohne dass FreeEcho.2 und
Portal voneinander wissen: der Kern fragt jeden Kanal, der an ist (`message_processor.recording_rooms_of_other_channels`),
und die Durchsage ruft `play_recording_in_room`. `play_recording` wandelt die WAV mit ffmpeg in 8 kHz mono, setzt dieselbe
Stille davor und danach und sendet über denselben Weg wie `send_reply`: eine gemeinsame Hilfsmethode (`_say_at_door`) hält
das **Lock der Tür**, eine Aufnahme und ein gesprochener Text an einer Tür laufen also nacheinander. Fehler (Tür
unbekannt, ffmpeg, Kamera nicht erreichbar, kein Rückkanal) gehen mit Grund hoch; die Durchsage meldet die Tür dann als
nicht erreicht. „An alle“ am Puck erreicht die Türen nie, nur ihr Name. Im Modus „Text“ der Durchsage spricht die Tür nur
die Nachricht, ohne den Raum des Absenders (Text und Wege: `docs/de/architecture/message-hub.md`, Abschnitt Durchsagen).

## Konfiguration

Einstellungen im Zahnrad des Plugins; eigene Umgebungsvariablen, die Zugangsdaten anderer Plugins werden nicht gelesen.
Der Kanal lässt sich einschalten, sobald mindestens eine Tür vollständig ist (Name, Adresse, Benutzer, Passwort).

**Tabelle „Türen“**, eine Zeile je Tür:

| Spalte | Beschreibung |
|--------|--------------|
| Name (= Raum) | Der Name der Tür, zugleich der Raum, den Ansagen, Aufträge und Alarm-Regeln nennen. Pflicht, je Tür eindeutig. |
| Adresse | Adresse der Kamera im Netz. Pflicht. |
| Port | RTSP-Port, 1 bis 65535; leer = 554. |
| Strom des Lautsprechers | Strom, dessen DESCRIBE den Rückkanal anbietet; leer = `h264Preview_01_main`. |
| Strom des Mikrofons | Strom, dessen Audiospur das Mikrofon ist; leer = `h264Preview_01_sub` (vorerst nur vom Testskript benutzt). |
| Lautstärke (%) | Macht den Ton an dieser Tür leiser, 1 bis 100 (Amplitude); leer = 100, so laut wie die Kamera eingestellt ist. 60 % klingt nur etwas leiser, deutlich leiser wird es ab etwa 30 bis 40 %. Gilt für gesprochenen Text und Aufnahmen vom Puck gleich (`backchannel.scaled`, an der einen Stelle `_say_at_door`). |
| Benutzer | Benutzer der Kamera. Pflicht. |
| Passwort | Passwort der Kamera (Passwortfeld). Wird nie angezeigt: ein leeres Feld behält das gespeicherte, eine Eingabe ersetzt es. |

Die Zeilen (ohne Passwort) stehen in `aifred/plugins/channels/portal_channel/doors.json` (maschinenlokal, von Git
ausgenommen), die Passwörter im Credential-Broker, also in der `.env`, je Tür unter `PORTAL_DOOR_<Kennung>_PASSWORD`. Die
Kennung ist ein Hash des Namens: ein Name darf Leerzeichen und Umlaute haben, eine Umgebungsvariable nicht, und zwei
verschiedene Namen dürfen nie in derselben Variable landen. Der Preis: **das Passwort hängt am Namen.** Wer eine Tür
umbenennt, muss das Passwort neu eingeben (die Oberfläche lehnt es sonst mit dem Namen der Tür ab), und eine gelöschte
oder umbenannte Tür nimmt ihr altes Passwort aus der `.env` mit. Gespeichert wird alles oder nichts: eine falsche Zeile
(Name oder Adresse oder Benutzer fehlt, Name doppelt, Port außerhalb, kein Passwort) lehnt die ganze Tabelle ab.

Das einzige weitere Feld ist `PORTAL_LANGUAGE`, die Sprache der Ansagen für den TTS-Dienst (`de` oder `en`).

## Testskript

`scripts/door_audio_test.py` prüft eine Kamera von Hand. `--door NAME` wählt die Tür aus der Tabelle; ohne Angabe gilt
die einzige Tür, bei mehreren bricht das Skript mit der Liste der Namen ab. `--host`, `--port`, `--user`, `--password`,
`--speaker-path`, `--mic-path` ersetzen einzelne Werte für einen Lauf (ein Passwort auf der Kommandozeile ist in der
Prozessliste sichtbar); ohne jede Tür in der Tabelle reichen Adresse, Benutzer und Passwort von der Kommandozeile:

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
`tests/test_portal_channel.py` (Räume, `send_reply`, `play_recording`, das Lock je Tür, mit dem Fake-TTS-Dienst, ohne Kamera) und
`tests/test_portal_doors.py` (die Tabelle der Türen: Prüfungen, Passwörter, Formular, Testskript).
