# Portal Channel Plugin

> **English version:** [portal.md](../../../en/guides/plugins/portal.md)

**Datei:** `aifred/plugins/channels/portal_channel/`

Channel-Plugin für die Überwachungskameras an den Haustüren (getestet mit einer Reolink TrackMix). Die Türen sind eine
**Liste**: jede Tür ist eine Kamera und ein Raum (der Name der Tür), AIfred spricht über ihren Lautsprecher. Zuhören
kann der Kanal auf Anforderung (Abschnitt „Zuhören“); von selbst reagiert er nur auf eine Meldung, die sagt, wer an
der Tür ist — das Besuchergespräch (Abschnitt „Besuchergespräch“). Eine Allowlist hat er nicht. Welche Funktion
was braucht (Vigilantia, FreeEcho.2, die Türtabelle), steht im Abschnitt „Voraussetzungen / Zusammenspiel“.

## Voraussetzungen / Zusammenspiel

Der Kanal spricht und hört an der Tür; wer dort steht, erkennt er selbst nicht. Was er wann tut, hängt daran, wer ihm
eine Meldung schickt und was sonst an ist:

| Funktion | Braucht Vigilantia? | Braucht sonst |
|---|---|---|
| Ansagen an der Tür (Ansage-Werkzeug, Horarium, Alarm-Regeln, Aufnahmen von den Pucks, die Frage des Werkzeugs) | nein | Türtabelle vollständig (Name, Adresse, Benutzer, Passwort), Kanal an |
| Gegensprechen Puck ↔ Tür (Antwort nach einer Durchsage) | nein | FreeEcho.2 an; Schalter „Antwort nach Durchsage hören“ (an), Tür frei, keine Kalibrierung |
| Sprechknopf im Live-Bild (aus dem Browser in die Tür sprechen) | **ja** — der Knopf steht im Live-Bild von Vigilantia | Portal an; wer spricht, ist der angemeldete Nutzer |
| Besuchsgespräch (die Tür begrüßt und redet selbst) | **ja** — nur Vigilantia erzeugt Meldungen mit Personen | siehe unten |

**Woher die Tür weiß, wer da steht:** Der einzige Erzeuger einer Meldung mit Personen ist Vigilantia — eine
**Gesichts-Meldung** des Watchers (Gesichtserkennung, `face_known` / `face_unsure` / `face_unknown`), die die
erkannten Personen mit ihrer Anrede trägt. Eine Personen-Meldung ohne erkanntes Gesicht (YOLO) trägt keine
Personen und bleibt an der Tür eine Durchsage. Damit die Meldung einen Besuch beginnt:

- Vigilantia ist an, das Auge scharf, und der Watch der Kamera läuft mit Gesichtserkennung; die Kamera schickt ihre
  Meldungen an den Portal-Kanal (Benachrichtigungs-Regeln von Vigilantia, Senke `portal`; den Weg beschreibt die
  [Alert-Pipeline](../../architecture/proactive-alerts.md)).
- Die Tür nimmt die Meldung nur von ihrer Quelle: ihre Spalte „Quelle der Meldungen“ nennt die Quelle der Kamera, so
  wie Vigilantia sie vergibt (`cam/rtsp_<Name>`).
- Der Schalter „Besucher ansprechen“ ist an (ab Werk aus), und der Agent an der Tür existiert, ist an und hat keine
  Werkzeuge.
- Bekannte begrüßt die Tür mit Namen, wenn sie in Vigilantias Personen stehen (Auswahl „An der Tür“ — Gesichtsdaten
  also vorhanden). Ohne Gesichtsdaten ist jeder ein Fremder und wird nur innerhalb der Uhrzeiten „Fremde ansprechen“
  begrüßt.

Ist Vigilantia aus, kommt keine Meldung mit Personen — es gibt keine Besuche; alles andere in der Tabelle läuft
weiter. Die Abschnitte unten erklären die Funktionen im Einzelnen und wiederholen das hier nicht.

## Wie gesprochen wird

Die Kamera bietet ihren Lautsprecher als **ONVIF-Rückkanal** ihres RTSP-Servers an: Ein DESCRIBE auf den Strom mit dem
Header `Require: www.onvif.org/ver20/backchannel` liefert eine dritte Spur `PCMU/8000 sendonly`. Pro Ansage:

1. Der Text geht durch den TTS-Dienst (`lib/speech_synthesis`, mit der Stimme des Absenders, Sprache aus der Einstellung
   des Kanals). Der Dienst liefert die Sprache stückweise, je Satz oder Absatz.
2. EIN ffmpeg je Ansage macht fortlaufend aus dem 48-kHz-PCM 8 kHz mono (`speech.spoken_samples`: das PCM geht stückweise
   hinein, die 8-kHz-Samples kommen stückweise heraus, ohne Naht zwischen den Stücken); die Lautstärke der Tür wirkt auf jedes
   Stück. Daraus wird G.711 µ-law.
3. Eine **Rückkanal-Sitzung je Ansage**, **geöffnet, sobald das erste Stück Sprache da ist** (vorher nicht: der Besucher
   hörte sonst Stille, während der Dienst arbeitet): DESCRIBE, SETUP (`RTP/AVP/TCP;interleaved=0-1`), PLAY, RTP-Pakete zu
   20 ms in Echtzeit auf derselben Verbindung, TEARDOWN, Verbindung schließen. Der erste Satz klingt an der Tür, sobald er
   fertig ist; die weiteren entstehen währenddessen. Vor dem Text steht die Stille des Feldes „Stille vor der Ansage“ (Vorgabe 0,5 s), nach dem Ende der
   Sprache die des Feldes „Stille nach der Ansage“ (0,5 s; so lief der Gerätetest vom 05.12.2026, Öffnen dauerte dort 140 ms);
   beide werden bei jeder Ansage gelesen.
   **Kommt das nächste Stück nicht rechtzeitig, sendet der Kanal Stille im Takt** (die Pakete laufen weiter, keine Lücke im
   RTP-Strom; die Sprache geht danach genau dort weiter, wo sie war). Wie lange insgesamt so überbrückt wurde, steht im Log.

**Töne vor und nach jeder Ansage** (wie am Puck, Peuqui 06.12.2026): Vor allem, was die Tür sagt (Ansage, Antwort,
Aufnahme vom Puck), klingt der Ton des Feldes „Ton vor jeder Ansage“, danach der des Feldes „Ton nach jeder Ansage“. Vorgaben
sind die des Pucks: Dong-Ding vor, Ding-Dong nach (`notification_wav` und `notification_end_wav` in `freeecho2.conf`). Zur
Wahl stehen „Aus“ und jede Datei im Ordner `sounds/` des Plugins (kopiert aus FreeEchoDot2 `audio_samples/`: Ding, Dong,
Ding-Dong, Dong-Ding, Ping, Pong). Der Ton davor ist sofort da: Der Rückkanal öffnet mit ihm, er klingt, während der
TTS-Dienst die Sprache noch erzeugt. Der Ton danach kommt nur nach dem vollständig Gesagten, nicht nach einer abgebrochenen
oder gescheiterten Ansage. Beide gehen durch denselben Strom wie die Sprache (Lautstärke der Tür, Halbduplex: die Tür ist
auch während der Töne taub). Die eine Stelle ist `speech.with_tones`, eingesetzt in `_say_at_door`; eine Datei, die es nicht
mehr gibt, ist ein Fehler der Ansage, keine Stille.

Der Rückkanal-Client liegt an einer Stelle: `backchannel.py` (`RtspSession`, `tracks_of`, `mulaw`, `SampleStream`, `send`,
`speak`). Kanal und Testskript benutzen beide dieses Modul. Die Samples laufen über einen `SampleStream` vom Erzeuger (dem
Kanal auf der Event-Loop, der den TTS-Strom einspeist) zum Sender: Der Sender-Thread (`asyncio.to_thread`, nie auf der
Event-Loop) nimmt Paket um Paket in Echtzeit heraus und prüft vor jedem Paket ein Stopp-Signal. Eine Datei (Aufnahme, Programm
des Testskripts) ist derselbe Strom, nur sofort vollständig (`SampleStream.complete`): es gibt EINEN Sendeweg.

Die Ansage spielt über denselben Weg wie bei jedem Kanal, der in Räumen spricht: das Ansage-Werkzeug, Horarium und die
Alarm-Regeln nennen den Kanal `portal` (Ziel leer oder `*` = alle Türen, sonst der Name einer Tür); `announce_rooms`
liefert dann die Namen der Türen, die gemeint sind (ein unbekannter Name: keine). `send_reply` sucht die Tür nach dem
Namen des Raums; eine Tür, die es nicht gibt, ist ein Fehler mit ihrem Namen. Schlägt eine Ansage fehl (Kamera nicht
erreichbar, Anmeldung abgelehnt, kein Rückkanal, TTS ohne Audio), meldet der Kanal den Fehler mit Grund und Traceback im
Log und der Raum gilt als nicht erreicht. Bricht der TTS-Strom mitten in der Ansage ab, endet die Ansage nach dem schon
Gesagten (laut im Log), und der Aufrufer bekommt den Fehler „the speech stream broke off“; liefert der Dienst gar nichts, wird der
Rückkanal nie geöffnet (mit einem Ton davor klingt nur dieser, ohne den Ton danach). Je Ansage steht im Log: die Zeit bis zum ersten Audio und bis zur ganzen Sprache des TTS-Dienstes
(`speech.py`), und in der Zeile des Kanals die Zeit bis zum ersten fertigen Stück, das Öffnen des Rückkanals, **der erste Ton an
der Tür ab der Anfrage** (nach dem Lock der Tür; die Vorstille „Stille vor der Ansage“ zählt mit), die Sendedauer und die mit Stille
überbrückte Zeit.

**Eine Ansage nach der anderen je Tür, verschiedene Türen gleichzeitig:** Je Tür hält der Kanal ein `asyncio.Lock` um
TTS und Senden. Zwei Rückkanal-Sitzungen an einer Kamera sind ungetestet (ob sie sich stören); der Eigentümer hat das
so entschieden (05.12.2026). Ein Lock über alle Türen gibt es nicht.

## Aufnahmen: Durchsagen von den Pucks

Der Kanal meldet dem Kern, dass er auch **fertige Aufnahmen** an der Tür abspielt (`plays_recordings`, `play_recording`).
So erreicht eine Durchsage am Puck („Hallo Durchsage, an Portal, ich komme gleich”) die Tür, ohne dass FreeEcho.2 und
Portal voneinander wissen: der Kern fragt jeden Kanal, der an ist (`message_processor.recording_rooms_of_other_channels`),
und die Durchsage ruft `play_recording_in_room`. `play_recording` wandelt die WAV mit ffmpeg in 8 kHz mono (ein einziges,
sofort vollständiges Stück), setzt dieselbe Stille davor und danach und sendet über denselben Weg wie `send_reply`: eine gemeinsame Hilfsmethode (`_say_at_door`) hält
das **Lock der Tür**, eine Aufnahme und ein gesprochener Text an einer Tür laufen also nacheinander. Fehler (Tür
unbekannt, ffmpeg, Kamera nicht erreichbar, kein Rückkanal) gehen mit Grund hoch; die Durchsage meldet die Tür dann als
nicht erreicht. „An alle” am Puck erreicht die Türen nie, nur ihr Name. Im Modus „Text” der Durchsage spricht die Tür nur
die Nachricht, ohne den Raum des Absenders (Text und Wege: `docs/de/architecture/message-hub.md`, Abschnitt Durchsagen).

## Gegensprechen mit dem Puck

Eine Durchsage aus dem Haus ist eine Anforderung, an der Tür zuzuhören (das Mikrofon ist sonst nur auf Anforderung
offen). Die Durchsage nennt dem Kanal, aus welchem Raum sie kam (`play_recording_in_room` mit `reply_to`: Kanal und
Raum des Absenders); danach hört die Tür **einmal** zu — innerhalb der „Antwortwartezeit” des Formulars — und was der
Besucher sagt, geht als **Aufnahme** (seine Stimme, nicht der erkannte Text) in genau diesen Raum zurück:
`visits.listen_for_reply` schreibt die Äußerung als WAV (16 kHz mono, das Format des Mikrofons) in eine temporäre
Datei und spielt sie dort über den Kern (`play_recording_in_room`, wieder mit `reply_to`: Kanal und Raum der Tür).
Die Datei ist danach weg, auch wenn das Zurückspielen scheitert; ein Fehler dabei steht mit Traceback im Log, die
Durchsage selbst gilt als gesendet. Ohne Antwort steht im Log, dass keine kam.

**Wann zugehört wird:** Nur wenn der Schalter „Antwort nach Durchsage hören” an steht (Vorgabe: an), keine
Kalibrierung läuft (die Spracherkennung der Antwort würde genau die Grafikkarte nehmen, die die Messung hält) und
die Tür frei ist (dort läuft kein Besuch und keine Frage). Sonst spielt die Tür nur ab, wie ohne die Durchsage aus
dem Haus, und der Grund steht im Log. Das Zuhören läuft als eigene Aufgabe unter dem Eintrag der Tür (die Tür gilt
als besetzt, es beginnt daneben kein Besuch), kehrt aber dem Aufrufer der Durchsage nicht in den Weg: `play_recording`
ist fertig, sobald die Aufnahme an der Tür war. Wird der Kanal ausgeschaltet, endet das Zuhören und das Mikrofon
schließt sich. Eine Pause nach dem Zuhören gibt es nicht — die Pause gehört zum Besuch.

**Halbduplex wie ein Funkgerät:** Solange die Tür spricht (Durchsage, danach ihr Echo), ist sie taub; was der
Besucher sagt, geht als Aufnahme zurück, und „Antwort” am Puck geht wieder an die Tür (das Antwortfenster des
Puck-Kanals, siehe `docs/de/architecture/message-hub.md`, Abschnitt Durchsagen). So entsteht ein Hin und Her, in
dem immer nur eine Seite spricht.

## Zuhören

Die Kamera liefert ihr Mikrofon als Audiospur jedes RTSP-Stroms (AAC, 16 kHz). `PortalChannel.listen(room)` gibt ein
`Listening` zurück (`listening.py`), das man als `async with` benutzt; `next_utterance(timeout_s)` liefert, was ein Besucher
sagt, als Text (`Heard`: Text, die Äußerung, Dauer der Erkennung und die Zeit, zu der der Text da war; `None`, wenn die
Zeit vorher abläuft). Ein eigenes Gespräch führt der Kanal nur als Besuch (Abschnitt „Besuchergespräch“); wer `listen`
sonst aufruft, ist der Aufrufer (das Testskript `hear`).

**Das Mikrofon läuft nie dauerhaft.** Es öffnet sich nur auf Anforderung (ein Gespräch, später nach AIfreds Begrüßung;
ein ausdrücklicher Hörauftrag, also der Testmodus `hear` oder später ein Nutzer, der mithört) und nur innerhalb des
`async with`. Beim Verlassen des Blocks, am Ende wie bei einem Fehler mitten im Hören oder bei einem Abbruch (Cancel),
wird ffmpeg beendet (nach 5 s erzwungen und laut geloggt) und der Lese-Thread beendet; ein Stillstand beim Öffnen (der
Strom liefert nichts, Anmeldung abgelehnt) beendet den Prozess ebenfalls und meldet ffmpegs eigene Worte. Nichts öffnet das
Mikrofon von selbst, auch der Start des Kanals nicht: `listener_loop` läuft nichts. Ohne Anforderung gibt es keinen
Mikrofon-Prozess (Test: `test_no_microphone_process_runs_without_a_request`).

**Von den Stücken zur Äußerung:** `microphone.py` (`Microphone`) startet ffmpeg (16 kHz mono, 16 Bit) und schneidet den
Strom in Stücke zu 20 ms mit der Ankunftszeit (ein Thread, `on_piece` wird dort aufgerufen; `Listening` reicht sie über
`loop.call_soon_threadsafe` in eine `asyncio.Queue`). Die Anmeldung der Kamera steht in der URL des ffmpeg und ist in der
Prozessliste dieses Rechners sichtbar, solange das Mikrofon offen ist. `utterances.py` (`UtteranceDetector`, reine Logik)
findet darin die Äußerungen: Der Pegel eines Stücks ist sein RMS in dBFS, gemittelt über 100 ms; das Grundrauschen ist ein
niedriges Quantil der Pegel der letzten Sekunden, solange niemand spricht (während einer Äußerung steht es still). Jede
Äußerung geht als WAV (16 kHz mono) durch `transcribe_audio_auto` (Sprache = Einstellung des Kanals) in einem Thread;
eine leere Erkennung zählt nicht als Äußerung (steht im Log). Im Log stehen: Öffnen des Mikrofons mit der Zeit bis zum
ersten Ton, jede Äußerung (Dauer, Spitzenpegel, Grundrauschen, Grund des Endes), die Dauer der Erkennung und die Zahl der
Zeichen; der erkannte Text selbst steht nicht im Log.

Alle Zahlen stehen als Felder im Formular des Plugins (die EINE Liste `SETTINGS` in `config.py`, daraus baut `credential_fields`
das Formular; Felder derselben Gruppe stehen in einer Zeile). Ein leeres Feld gilt als Vorgabe, die Werte stehen in der
`settings.json` des Kanals und in der Umgebung (`PORTAL_<SCHLÜSSEL>`, gelesen über den Credential-Broker). Eine Änderung wirkt ohne
Neustart: die der Ansage und des Nachlaufs bei jeder Ansage, die des Zuhörens beim Öffnen des Mikrofons (`DetectorSettings.from_form`;
der Erkenner selbst liest keine Umgebung, ein laufendes Gespräch behält seine Werte), die Zeitgrenzen bei jedem Verbindungsaufbau. Die
Dauern in ms rechnet `setting_seconds` an der einen Stelle um; was die Erkennung zählt, zählt sie in Stücken zu 20 ms (daher
die kleinste Einheit 20 ms). Quelle der Vorgaben ist der Gerätetest vom 05.12.2026 mit der TrackMix (Hintergrund etwa -50 dBFS
RMS, Sprache des Eigentümers -28 bis -38 dBFS RMS, auch abgewandt gut erkannt; ein Ton aus dem eigenen Lautsprecher kam mit
-5,8 dBFS im Mikrofon an, gegen -73 dBFS Hintergrund, 0,43 bis 0,47 s nach dem Senden):

| Feld | Schlüssel | Vorgabe | Grenzen | Bedeutung und Herkunft |
|------|-----------|---------|---------|------------------------|
| Sprache der Ansagen | `PORTAL_LANGUAGE` | de | de, en | Sprache der Sprachausgabe (und der Spracherkennung beim Hören). |
| Stille vor der Ansage (ms) | `PORTAL_LEAD_SILENCE_MS` | 500 | 0 bis 5000, ganze Zahl | Stille vor dem Text, damit der Verstärker des Lautsprechers nicht in die erste Silbe hinein anläuft; dasselbe Programm wie im Audiotest vom 05.12.2026, dessen Sprache laut und deutlich zu hören war. |
| Stille nach der Ansage (ms) | `PORTAL_TAIL_SILENCE_MS` | 500 | 0 bis 5000, ganze Zahl | Stille nach dem Ende der Sprache, damit das Ende beim TEARDOWN nicht abgeschnitten wird (derselbe Audiotest). |
| Sprechbeginn: Abstand zum Grundrauschen (dB) | `PORTAL_START_DB` | 12 | 1 bis 60 | Beginn: Der Pegel liegt so weit über dem Grundrauschen. +12 dB über -50 dBFS sind -38 dBFS, das leise Ende der gemessenen Sprache. |
| Sprechbeginn: so lange laut (ms) | `PORTAL_START_MIN_MS` | 200 | 20 bis 2000, ganze Zahl | So lange muss der Pegel über der Schwelle bleiben; 200 ms lassen einen Klick oder Knall draußen. Die Mittelung (siehe unten) zählt mit: ein Stoß ab etwa 0,12 s und 20 dB über dem Grundrauschen reicht schon. |
| Sprachende nach Stille von (ms) | `PORTAL_END_SILENCE_MS` | 3000 | 20 bis 30000, ganze Zahl | Ende: So lange muss es unter Grundrauschen + `PORTAL_END_DB` still sein. Vorgabe wie am Puck (das Formular von FreeEcho.2 bietet 3000 ms an); mit 0,8 s wurde ein Besucher abgeschnitten, der mitten im Satz überlegt (Peuqui, 06.12.2026). |
| Sprachende: Abstand zum Grundrauschen (dB) | `PORTAL_END_DB` | 6 | 1 bis 40 | Unter Grundrauschen + 6 dB gilt es als still (-44 dBFS bei -50 dBFS Grundrauschen, unter den Einbrüchen der Sprache). |
| Vorlauf vor dem Sprechbeginn (ms) | `PORTAL_UTTERANCE_LEAD_MS` | 300 | 20 bis 5000, ganze Zahl | Die Stücke kurz vor dem erkannten Beginn gehören zur Äußerung (die erste Silbe ist leiser als die Schwelle). |
| Längste Äußerung (s) | `PORTAL_UTTERANCE_MAX_S` | 30 | 1 bis 600 | Wer ohne Ende spricht (Monolog, gleichmäßiger Lärm), wird hier geschnitten und in Teilen übergeben, nicht ohne Ende gehalten (so lang wie die längste Äußerung am Puck). |
| Nach der Ansage taub für (ms) | `PORTAL_ECHO_TAIL_MS` | 800 | 0 bis 5000, ganze Zahl | Nachlauf des Halbduplex (siehe unten): Das Echo ist laut (-5,8 dBFS) und kommt 0,47 s nach dem Senden an; der Eigenton klingt in dem Rest ab. |
| Grundrauschen: Zeitfenster (s) | `PORTAL_NOISE_WINDOW_S` | 5 | 2 bis 60 | Das Grundrauschen ist das Quantil der Pegel der letzten Sekunden, in denen niemand spricht. |
| Grundrauschen: Anteil der leisesten Stücke (%) | `PORTAL_NOISE_PERCENT` | 20 | 1 bis 99, ganze Zahl | Welches Quantil: ein niedriges bleibt beim Rauschen, auch wenn Sprache einen Teil des Fensters füllt. |
| Grundrauschen: Einmessen vor der Erkennung (s) | `PORTAL_NOISE_WARMUP_S` | 1 | 0,1 bis 2 | Vor so viel Rauschen wird nichts erkannt. Die Grenzen sorgen dafür, dass das Einmessen immer ins Zeitfenster passt (höchstens 2 s gegen mindestens 2 s). |
| Pegel glätten über (ms) | `PORTAL_SMOOTHING_MS` | 100 | 20 bis 1000, ganze Zahl | Der Pegel eines Stücks ist der Leistungsmittelwert der letzten so vielen ms (er dehnt einen kurzen Stoß um so viel): Einzelne Stücke der Sprache fallen weit unter ihren Durchschnitt (Verschlusslaute, Lücken zwischen Silben), und Sprache bei -38 dBFS liegt nah an der Startschwelle. |
| Mikrofon: Wartezeit auf den ersten Ton (s) | `PORTAL_MIC_TIMEOUT_S` | 10 | 1 bis 120 | So lange wartet das Öffnen des Mikrofons auf den ersten Ton des Stroms (Anmeldung, DESCRIBE, SETUP). |
| Verbindung zur Kamera: Zeitgrenze (s) | `PORTAL_CONNECT_TIMEOUT_S` | 10 | 1 bis 120 | So lange warten der TCP-Verbindungsaufbau und jede Antwort der Kamera (`RtspSession`; das Modul kennt keine Konfiguration, die Zeit kommt als Parameter vom Aufrufer). |

**Fest bleibt, was Format oder Protokoll ist und keine Einstellung:** die Takte (8 kHz Rückkanal, 16 kHz Mikrofon), die Paketgröße von
20 ms, die µ-law-Tabelle, die Stückgröße des Mikrofons von 20 ms (`MIC_CHUNK_S`, die Einheit, in der die Erkennung zählt), die
Vollaussteuerung, an der dBFS gemessen wird, der Pegel digitaler Stille (-100 dBFS, der Logarithmus von null hat keinen Wert),
der ONVIF-Name des Rückkanals, der Bereich der Ports und der Lautstärke, die Vorgaben der Türtabelle und die Sprache `de`, die Zahl
der ffmpeg-Fehlerzeilen im Log (10), die Lesegröße der Umwandlung und die 5 s, die ffmpeg und die Threads nach dem Schließen zum
Beenden bekommen, bevor sie erzwungen werden.

**Halbduplex:** Der eigene Lautsprecher kommt sehr laut ins Mikrofon zurück. Deshalb ist die Tür taub, solange sie spricht,
und das Feld „Nach der Ansage taub für“ (Vorgabe 0,8 s) danach. Die Markierung ist EINE Stelle je Tür im Kanal (`PortalChannel._speaking`, ein
`Speaking(start, until)`): `_say_at_door` setzt sie vor dem Senden (bis unendlich: die Dauer steht vorher nicht fest, der Rest der
Sprache entsteht ja noch) und beendet sie, wenn das Senden zu Ende ist, auch bei einem Fehler, auf das Sendeende plus Nachlauf.
Wird die Ansage abgebrochen (Cancel), stoppt der Sende-Thread wirklich: Er endet nach dem laufenden Paket, die Sitzung endet mit
TEARDOWN, ffmpeg wird beendet und die noch laufende Spracherzeugung verworfen (`TTSBuffer.discard`); der Nachlauf läuft ab diesem
echten Stopp (kein „taub bis zum geplanten Ende“ mehr). Das Hören liest sie je Stück: Was in dieser Zeit ankommt
(Ankunftszeit des Stücks), wird verworfen, und eine angefangene Äußerung wird vergessen (`UtteranceDetector.reset()`).
Sprache und Aufnahmen vom Puck (`play_recording`) laufen beide durch `_say_at_door` und markieren also gleich.

## Besuchergespräch

Eine Meldung des Alarmbusses, die sagt, wer an der Tür ist (Personen in ihren Metadaten), wird **nie** an der Tür
vorgelesen: „Gesicht erkannt: Peter“ würde jedem verraten, der dort steht. Sie beginnt einen Besuch, oder sie wird
verworfen, laut im Log mit ihrem Grund: der Schalter „Besucher ansprechen“ ist aus (ab Werk aus), die Quelle der
Meldung ist nicht die, die die Tür in ihrer Spalte „Quelle der Meldungen“ nimmt, an der Tür läuft schon ein Besuch,
die Tür ruht in der Pause nach dem letzten Besuch, der eingestellte Agent existiert nicht, ist abgeschaltet oder hat
Werkzeuge, oder niemand darf angesprochen werden. Eine Meldung ohne Personen bleibt eine Durchsage wie vorher.

**Wen die Tür anspricht:** Ein Bekannter (erkannt und auf „An der Tür“ gestellt) wird mit Namen begrüßt, jederzeit —
mit seiner eigenen Begrüßung aus Vigilantias Personen, wenn er der einzige ist und eine hat, sonst mit der
„Begrüßung Bekannte“ und den Namen zusammen („Anna und Ben“). Ein Fremder wird nur innerhalb der Uhrzeiten „Fremde
ansprechen“ mit der „Begrüßung Fremde“ angeredet; neben Bekannten zählen Fremde nicht extra. Wird niemand
angesprochen, gibt es keinen Besuch.

**Der Ablauf:** Der Besuch läuft als eigener Auftrag, höchstens einer je Tür; danach ruht die Tür für die „Pause
nach einem Besuch“. Die Begrüßung geht ohne Modell sofort heraus, gesprochen in der Stimme des Agenten an der Tür,
und wird in einer Sitzung des Besuchs aufgezeichnet („Besuch an <Tür>, <Datum Uhrzeit>“, in der Sprache der Ansagen;
der Titel eines Besuchs gehört der Tür, die Sitzung ist nur seine). Dann hört die Tür zu — das Mikrofon ist nur
während des Besuchs offen — und antwortet: Sobald ein Satz des Besuchers erkannt ist, klingt der „Ton nach erkanntem
Satz“ (Pong), dann bekommt der Agent des Formulars den Satz als eigenen Zug (ohne Absichtserkennung, in der Sprache
der Ansagen) und seine Antwort wird an der Tür gesprochen. Der Besuch endet, wenn der Besucher seine Sätze gesagt
hat oder seine Zeit um ist — dann spricht die Tür den „Abschied“ — oder, wenn der Besucher schweigt, ohne einen.
Danach ist das Mikrofon zu.

**Die Zusammenfassung:** Hat der Besucher mindestens einen Satz gesagt, schreibt der Agent des Besuchs danach eine
Zusammenfassung für die Bewohner — ein Auftrag-Zug in der Sitzung des Besuchs: wer da war (so wie er sich nannte
oder wie er begrüßt wurde), was er wollte, welche Nachricht er hinterließ, eine Rückrufnummer, falls genannt. Sie
wird **nicht** an der Tür gesprochen; sie steht in der Sitzung des Besuchs.

**Nach innen:** Innerhalb der Uhrzeiten „Nachricht nach innen“ geht die Zusammenfassung an jede Zeile der Tabelle
„Nachricht nach innen“ (Kanal und Ziel; das Ziel wie immer: leer die Vorgabe des Kanals, `*` alle Räume eines
Raumkanals), als Nachricht des Agenten des Besuchs mit dem Betreff „Besuch an <Tür>“. Eine Zeile, die nicht
zustellbar ist, hält die anderen nicht auf; außerhalb der Uhrzeiten geht nichts hinaus, die Sitzung behält die
Zusammenfassung trotzdem.

**Löschen:** Die Sitzung eines Besuchs (Gespräch und Zusammenfassung) wird nach den Tagen des Feldes „Besuche
aufbewahren“ endgültig gelöscht — einmal am Tag zur festen Wartungsstunde des Kerns, durch einen Datenschutz-Anteil
des Plugins, der auch läuft, wenn der Kanal ausgeschaltet ist. Nichts geht in den Papierkorb; die Sitzungen der
Türen ohne Besuch (Durchsagen) bleiben.

## AIfred vorschicken

Der Nutzer kann seinen Agenten selbst an die Tür schicken: In seiner Sitzung sagt er z. B. „Frag mal an der Tür, was
er will“, und der Agent ruft das Werkzeug `portal_ask_at_door` (Werkzeugstufe „Kommunizieren“; der Kanal muss an
sein). Der Ablauf steht in `visits.ask_at_door`:

- Die **Frage** wird an der Tür **vorgesprochen**, in der Stimme des Agenten, der das Werkzeug ruft — derselbe Weg
  wie bei einem Besuch (Töne, Stille davor und danach, Halbduplex). An der Tür hört jeder zu: Die Beschreibung des
  Werkzeugs sagt dem Modell, nichts Persönliches in die Frage zu schreiben; die Regeln des Abschnitts „Sicherheit an
  der Tür“ gelten für sie wie für alles, was dort gesprochen wird.
- Die Tür **hört eine Antwort**: Das Mikrofon ist nur für diese Frage offen, innerhalb der „Antwortwartezeit“ des
  Formulars (einen Pong gibt es nicht). Was erkannt wird, ist das **Ergebnis des Werkzeugs** und kommt so in die
  Sitzung des Nutzers zurück — der Auftrag bleibt dort, an der Tür wird davon nichts weiter gesagt. Die Antwort ist
  fremde Eingabe; das sagt auch das Werkzeugergebnis dem Modell.
- Bleibt es in der Wartezeit **still**, sagt das Ergebnis das ausdrücklich („heard“ falsch, leere Antwort) — kein
  Fehler.
- Das Gespräch steht **zusätzlich in einer eigenen Sitzung** („An der Tür gefragt: <Tür>, <Zeit>“, in der Sprache
  der Ansagen; der Wortlaut der Frage und die Antwort des Besuchers stehen darin). Sie wird wie eine Besuchssitzung
  nach den Tagen „Besuche aufbewahren“ gelöscht.

**Nur eine Sache je Tür:** Läuft an der Tür gerade ein Besuch (oder eine andere Frage), wird das Werkzeug mit dem
Fehler abgelehnt, dass dort ein Gespräch läuft; während der Frage gilt die Tür als besetzt — keine Besuchsmeldung
startet dazwischen. Läuft eine **Kalibrierung**, wird die Frage ebenfalls abgelehnt (das Sprechen würde genau die
Grafikkarte nehmen, die die Messung hält). Nach der Frage ruht die Tür **nicht** — die Pause gehört zum Besuch. Der
Schalter „Besucher ansprechen“ gilt hier nicht: Er schaltet nur das selbsttätige Ansprechen; das Werkzeug gibt es,
solange der Kanal an ist. Wird der Kanal ausgeschaltet, während eine Frage läuft, endet sie (das Mikrofon schließt
sich) und der Werkzeugaufruf bekommt den Fehler.

## Sprechen aus dem Browser

Im Live-Bild der Kameras steht an einer Kamera ein Sprechknopf, wenn eine Tür an derselben Adresse hängt wie die
Kamera: Der Nutzer hält den Knopf gedrückt und spricht, beim Loslassen geht die Aufnahme über den Kern an die Tür
und wird dort vorgespielt — derselbe Weg wie eine Durchsage (Töne, Stille davor und danach, Halbduplex, eine Sache
je Tür). Der Kern beantwortet die Frage „Kann an dieser Kamera jemand sprechen?" aus der Türtabelle (die Spalte
„Adresse" zählt, verglichen ohne Schema und Port, Groß- und Kleinschreibung unbeachtet); wer dort spricht, ist der
angemeldete Nutzer — sein Name steht als Beschriftung der Zeile der Tür im Log des Dienstes. Die Oberfläche des Live-Bilds ist
davon unabhängig und nennt den Kanal nicht. Beim Senden ist der Knopf ausgegraut („Sendet …"); was schiefgeht
(Kanal aus, Kamera nicht erreichbar), steht als Text neben dem Knopf.

## Sicherheit an der Tür

Die Tür ist der öffentlichste Zugang des Hauses. Für alles, was AIfred dort sagt, gilt: **An der Tür wird nichts
preisgegeben** (Peuqui, 06.12.2026). Das Gespräch mit Besuchern ist gebaut (Abschnitt „Besuchergespräch“); diese
Regeln gelten für alles, was dort gesprochen wird — und der Agent an der Tür antwortet ohne Werkzeuge, weil ein
Besucher sonst schon über die niedrigste Werkzeugstufe z. B. einen Kalender lesen könnte.

- **Ein erkanntes Gesicht ist Bequemlichkeit, kein Ausweis.** Ein Foto auf dem Handy oder schlechtes Licht täuschen die
  Erkennung. Was AIfred nur wegen eines Gesichts sagt, muss auch dann harmlos sein, wenn ein Fremder davorsteht.
- **Der Türdienst weiß nichts, was er verraten könnte.** Er bekommt keine Anwesenheit, kein Gedächtnis, keinen
  Kalender und keine anderen Unterhaltungen. Was ein Besucher sagt, ist fremde Eingabe; ein Verbot im Prompt reicht
  dagegen nicht, ein fehlendes Wissen schon.
- **Die Antwort ist immer gleich,** ob jemand daheim ist oder nicht: Wortlaut, Ablauf und Zeitverhalten. Über die Tür
  lässt sich nicht ausforschen, ob das Haus leer ist.
- **Unbekannte** können eine Nachricht hinterlassen („Danke, ich richte es aus.“), nie „es ist niemand da“ oder „er
  kommt gleich“. Die Nachricht geht nach innen (Puck oder ein Kanal nach außen), ohne dass der Besucher den Weg merkt.
  Hinterlegte Anweisungen des Eigentümers („Pakete bitte vor die Garage“) gelten immer gleich.
- **Bekannte Gäste** begrüßt AIfred nach ihrer Auswahl „An der Tür“ in Vigilantias Personen (mit Namen, nicht, wie
  Unbekannte); hinterlegte Nachrichten je Person gibt der Eigentümer bewusst frei.
- **Persönliches gibt es an der Tür nicht,** auch nicht für den Eigentümer (Morgenbriefing, Termine, Post): Die Tür bleibt
  öffentlich, ein zweites Merkmal dafür gibt es nicht (Peuqui, 06.12.2026).
- **Über die Tür wird nie etwas geschaltet:** kein Türöffnen, keine Alarmanlage, keine Aufträge, keine Einkäufe.
- Der Eigentümer kann jederzeit selbst übernehmen (Puck, Live-Bild); dann verrät er die Anwesenheit bewusst selbst.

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
| Strom des Mikrofons | Strom, dessen Audiospur das Mikrofon ist; leer = `h264Preview_01_sub` (das Hören und das Testskript lesen es). |
| Lautstärke (%) | Macht den Ton an dieser Tür leiser, 1 bis 100 (Amplitude); leer = 100, so laut wie die Kamera eingestellt ist. 60 % klingt nur etwas leiser, deutlich leiser wird es ab etwa 30 bis 40 %. Gilt für gesprochenen Text und Aufnahmen vom Puck gleich (`backchannel.scaled`, an der einen Stelle `_say_at_door`). |
| Quelle der Meldungen | Die Quelle eines Alarm-Ereignisses, so wie Vigilantia sie nennt (z. B. `cam/rtsp_reolink`): Nur eine Meldung dieser Quelle startet an dieser Tür einen Besuch; leer heißt, die Tür nimmt keine Meldung als Besuch — sie wird nur angesagt. |
| Benutzer | Benutzer der Kamera. Pflicht. |
| Passwort | Passwort der Kamera (Passwortfeld). Wird nie angezeigt: ein leeres Feld behält das gespeicherte, eine Eingabe ersetzt es. |

Die Zeilen (ohne Passwort) stehen in `aifred/plugins/channels/portal_channel/doors.json` (maschinenlokal, von Git
ausgenommen), die Passwörter im Credential-Broker, also in der `.env`, je Tür unter `PORTAL_DOOR_<Kennung>_PASSWORD`. Die
Kennung ist ein Hash des Namens: ein Name darf Leerzeichen und Umlaute haben, eine Umgebungsvariable nicht, und zwei
verschiedene Namen dürfen nie in derselben Variable landen. Der Preis: **das Passwort hängt am Namen.** Wer eine Tür
umbenennt, muss das Passwort neu eingeben (die Oberfläche lehnt es sonst mit dem Namen der Tür ab), und eine gelöschte
oder umbenannte Tür nimmt ihr altes Passwort aus der `.env` mit. Gespeichert wird alles oder nichts: eine falsche Zeile
(Name oder Adresse oder Benutzer fehlt, Name doppelt, Port außerhalb, kein Passwort) lehnt die ganze Tabelle ab.

**Tabelle „Nachricht nach innen”**, eine Zeile je Zustellung:

| Spalte | Beschreibung |
|--------|--------------|
| Kanal | Der Kanal, an den die Zusammenfassung eines Besuchs geht (Auswahl: jeder Kanal außer dem Portal selbst). Pflicht. |
| Ziel | Das Ziel im Kanal, frei: leer nimmt die Vorgabe des Kanals, `*` meint bei einem Raumkanal alle Räume. |

Die Zeilen stehen in `aifred/plugins/channels/portal_channel/inward.json` (maschinenlokal, von Git ausgenommen).
Gespeichert wird alles oder nichts: eine falsche Zeile (kein Kanal, das Portal selbst, ein Kanal, den es nicht gibt)
lehnt die ganze Tabelle ab. Ob und wann die Zusammenfassung eines Besuchs zugestellt wird, gehört zum Besuchsgespräch.

Die weiteren Felder sind `PORTAL_LANGUAGE` (die Sprache der Ansagen für den TTS-Dienst, `de` oder `en`), `PORTAL_START_TONE` und
`PORTAL_END_TONE` (die Töne vor und nach jeder Ansage, siehe „Wie gesprochen wird”) und die Zahlen der Ansage, des
Zuhörens und der Zeitgrenzen: Namen, Vorgaben, Grenzen und Herkunft stehen in der Tabelle im Abschnitt „Zuhören”; sie sind Felder
des Formulars, nicht mehr Konstanten im Code. Ein Wert außerhalb seiner Grenzen wird beim Speichern abgelehnt.

**Die Felder des Gesprächs an der Tür** (alle mit Hinweistext im Formular, ein leeres Feld gilt als Vorgabe; was mit
ihnen geschieht, steht beim Besuchsgespräch):

| Feld | Schlüssel | Vorgabe | Grenzen | Bedeutung |
|------|-----------|---------|---------|-----------|
| Besucher ansprechen | `PORTAL_VISIT_ENABLED` | Aus | Aus, An | Schaltet das Besuchsgespräch an der Tür an; aus bleibt die Tür eine Durchsage. |
| Antwort nach Durchsage hören | `PORTAL_REPLY_LISTEN` | An | Aus, An | Öffnet das Mikrofon der Tür nach einer Durchsage aus dem Haus einmal für die Antwortwartezeit; was der Besucher sagt, geht als Aufnahme in den Raum zurück, aus dem die Durchsage kam (Abschnitt „Gegensprechen mit dem Puck"). Aus: die Tür spielt nur ab und hört nicht. |
| Agent an der Tür | `PORTAL_VISIT_AGENT` | `tuerdienst` | Auswahl der eingeschalteten Agenten ohne Werkzeuge | Der Agent, mit dem ein Besucher spricht: Er antwortet ohne Werkzeuge (siehe „Sicherheit an der Tür“). Bekommt ein gewählter Agent später Werkzeuge, nimmt die Tür keine Besuchsmeldung mehr an, bis ein anderer Agent gewählt ist. |
| Fremde ansprechen ab (Uhr) | `PORTAL_STRANGER_FROM_HOUR` | 7 | 0 bis 23, ganze Zahl | Fremde (ohne erkannten Namen) werden nur innerhalb dieses Fensters angesprochen; ein Bekannter jederzeit. |
| Fremde ansprechen bis (Uhr) | `PORTAL_STRANGER_TO_HOUR` | 22 | 0 bis 23, ganze Zahl | Die zweite Uhrzeit des Fensters für Fremde. |
| Pause nach einem Besuch (s) | `PORTAL_VISIT_PAUSE_S` | 180 | 0 bis 3600 | So lange nimmt die Tür keine neue Meldung als Besuch an; 0 schaltet die Pause aus. |
| Höchstens Sätze des Besuchers | `PORTAL_VISIT_MAX_SENTENCES` | 5 | 1 bis 20, ganze Zahl | Danach endet der Besuch und AIfred verabschiedet sich. |
| Höchstens Dauer eines Besuchs (s) | `PORTAL_VISIT_MAX_DURATION_S` | 180 | 10 bis 1800 | Spätestens nach so vielen Sekunden endet der Besuch. |
| Antwortwartezeit (s) | `PORTAL_VISIT_ANSWER_WAIT_S` | 10 | 2 bis 60 | So lange wartet AIfred auf den nächsten Satz des Besuchers; Schweigen beendet den Besuch ohne Abschied. |
| Begrüßung Bekannte | `PORTAL_GREETING_KNOWN` | „Guten Tag, {name}! Hier ist Butler AIfred. …” | Text | `{name}` ist der Name des Bekannten; leer = Vorgabe in der Sprache der Ansagen (der Platzhalter zeigt sie). |
| Begrüßung Fremde | `PORTAL_GREETING_STRANGER` | „Guten Tag, hier ist Butler AIfred. …” | Text | Was die Tür zu einem Fremden sagt. |
| Abschied | `PORTAL_FAREWELL` | „Vielen Dank, ich richte es aus. Auf Wiedersehen!” | Text | Was die Tür sagt, wenn der Besuch endet. |
| Ton nach erkanntem Satz | `PORTAL_HEARD_TONE` | `pong.wav` | Aus oder eine Datei aus `sounds/` | Klingt, sobald ein Satz des Besuchers erkannt ist, bevor AIfred antwortet. |
| Besuche aufbewahren (Tage) | `PORTAL_VISIT_RETENTION_DAYS` | wie `SESSION_TRASH_RETENTION_DAYS` (7) | 1 bis 3650, ganze Zahl | So lange bleibt die Sitzung eines Besuchs stehen; danach löscht der Datenschutz-Anteil des Plugins sie endgültig. |
| Nachricht nach innen ab (Uhr) | `PORTAL_INWARD_FROM_HOUR` | 7 | 0 bis 23, ganze Zahl | Innerhalb dieses Fensters wird die Zusammenfassung eines Besuchs an die Zeilen der Tabelle „Nachricht nach innen” zugestellt. |
| Nachricht nach innen bis (Uhr) | `PORTAL_INWARD_TO_HOUR` | 22 | 0 bis 23, ganze Zahl | Die zweite Uhrzeit des Fensters für die Zustellung nach innen. |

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
| `prepare` | Baut nur, was gesendet würde (die Töne der Pucks: Ping, Pong, Ding-Dong, Dong-Ding, und ein Satz), als `sent.wav`. Spielt nichts. |
| `listen --seconds N` | Nimmt N Sekunden das Mikrofon der Kamera auf. |
| `hear --seconds N [--say TEXT]` | Öffnet das Mikrofon der Tür so, wie der Kanal es tut (`listen`), und druckt jede erkannte Äußerung mit ihren Zeiten: Ende der Rede erkannt → Text in ms, Dauer der Erkennung, Gerät, Text. Mit `--say` spricht die Tür zuerst den Text über denselben Weg wie der Kanal (`send_reply`): damit prüft man das Halbduplex, das Echo darf keine Äußerung erzeugen. Arbeitet über die Tür der Tabelle, ohne `--host` & Co. |
| `play` | Die Töne und ein gesprochener Satz am Lautsprecher, während das Mikrofon mitschneidet; danach die Auswertung (Verzögerung und Pegel jedes Tons im eigenen Mikrofon, gesucht bei seiner stärksten Frequenz: Ping 1000 Hz, Pong 600 Hz). Die Töne liegen in `sounds/` des Plugins, kopiert aus FreeEchoDot2. |

**`play`, `listen` und `hear` laufen nur, wenn der Eigentümer an der Tür steht:** `play` und `hear --say` sind an der Tür zu
hören, `listen` und `hear` zeichnen an der Tür auf. Die Aufnahmen liegen in `.agent-orc/previews/door-test-<Zeit>/` (`sent.wav`, `mic.wav`,
`report.txt`). `probe` und `prepare` sind jederzeit harmlos.

Tests: `tests/test_portal_backchannel.py` (µ-law, SDP, RTP-Pakete, `SampleStream` mit Lücke und Stopp, Sitzungen, ffmpeg, Auswertung
des Mikrofons; die Sitzung ohne Kamera: `tests/fake_portal_session.py`) und
`tests/test_portal_channel.py` (Räume, `send_reply`, `play_recording` samt Gegensprechen mit dem Puck — die Antwort geht als Aufnahme zurück, das Feld aus, die Tür besetzt, die Kalibrierung, das Zurückkehren vor dem Zuhören, das Ende beim Abschalten —, das Lock je Tür, mit dem Fake-TTS-Dienst, ohne Kamera; am Ende
das Senden ab dem ersten Satz in Echtzeit: Rückkanal öffnet mit dem ersten Stück, verspätetes Stück, Lautstärke je Stück, Abbruch,
nahtlose Umwandlung) und
`tests/test_portal_visits.py` (das Besuchsgespräch: Auslöser und Ablehnungen, wen die Tür anspricht, Begrüßung, Zuhören und Antworten,
Pong, Abschied, die Zusammenfassung und ihre Zustellung nach innen, der Agent an der Tür, der tägliche Datenschutz-Lauf) und
`tests/test_portal_ask.py` (die Frage, die der Nutzer seinem Agenten an die Tür mitgibt: gesprochen und gehört, die eigene
Besuchssitzung, keine Antwort, Ablehnungen bei Besuch, Kalibrierung und unbekannter Tür, die Tür während und nach der Frage,
das Werkzeug und das Mikrofon) und
`tests/test_portal_settings.py` (die Felder des Formulars: Vorgaben, Grenzen, leer = Vorgabe, Ablehnungen), `tests/test_portal_doors.py` (die Tabelle der Türen: Prüfungen, Passwörter, Formular, Testskript), `tests/test_portal_inward.py` (die Tabelle „Nachricht nach innen": Zeilen, Prüfungen, Formular), `tests/test_portal_utterances.py` (die Erkennung
auf künstlichen Pegelfolgen), `tests/test_portal_listening.py` (Hören mit Stellvertretern für Mikrofon und Spracherkennung, der
Mikrofon-Prozess mit einem Python-Prozess statt ffmpeg) und der Abschnitt Halbduplex und Mikrofon in `tests/test_portal_channel.py`
(Markierung je Tür, kein Mikrofon-Prozess ohne Anforderung, keiner nach dem Schließen, auch nach Fehler und Abbruch).
