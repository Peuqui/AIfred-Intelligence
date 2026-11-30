"""FreeEcho.2-Konfiguration (plugin-lokal): nicht-geheime Tuning-Werte, die das Plugin selbst verwaltet."""

import os

# Vor einer Ansage/einem Alarm hält der Server einen laufenden Strom per _pause am Puck an
# und wartet so lange auf dessen Bestätigung; danach wird die Ansage verworfen (laut geloggt).
FREEECHO2_PAUSE_ACK_TIMEOUT_SEC = float(os.environ.get("FREEECHO2_PAUSE_ACK_TIMEOUT_SEC", "3"))
# POST /api/audio/announce mit mehreren Absätzen (texts): Standardpause dazwischen in ms.
ANNOUNCE_PAUSE_MS = int(os.environ.get("ANNOUNCE_PAUSE_MS", "1000"))
# Der Dienst im Credential-Broker, dessen Token die Ansage-Endpunkte schützt (ANNOUNCE_API_TOKEN in .env).
ANNOUNCE_SERVICE = "announce"
# Durchsage zwischen Pucks (Wake-Agent "intercom"): so lange nach einer Durchsage gilt „Antwort“ als Antwort an den
# Absender (Minuten), und so ähnlich muss ein gesprochener Raumname dem Raum mindestens klingen (0 bis 1).
# Plugin-Einstellungen des FreeEcho.2-Kanals; leer = diese Werte.
FREEECHO2_INTERCOM_REPLY_MINUTES = 10.0
FREEECHO2_INTERCOM_ROOM_SIMILARITY = 0.75
# Wie eine Durchsage im Zielraum läuft (Plugin-Einstellung FREEECHO2_INTERCOM_PLAYBACK): "recording" = die
# zugeschnittene Aufnahme des Sprechers, "voice" = der erkannte Text mit der Stimme „Ansagen“. Leer = Standard.
FREEECHO2_INTERCOM_PLAYBACK_MODES = ("recording", "voice")
FREEECHO2_INTERCOM_PLAYBACK_DEFAULT = "recording"
# Zuschnitt der Aufnahme einer Durchsage auf die Sprache (Sekunden vor dem ersten und nach dem letzten erkannten
# Wort): Das Ende der Spracherkennung ist bei Parakeet der Beginn des letzten Wortstücks, also zu früh, deshalb
# der größere Nachlauf; der Vorlauf ist klein, damit das eigene „Ping“ des Pucks davor wegfällt.
FREEECHO2_INTERCOM_SPEECH_LEAD_S = 0.1
FREEECHO2_INTERCOM_SPEECH_TRAIL_S = 0.4
# Tote Pucks: Der Puck pingt den Server in jedem Zustand alle 10 s und trennt selbst nach drei unbeantworteten.
# Kommt 30 s lang gar kein Frame, sind drei Pings ausgeblieben: die Verbindung ist tot (Strom weg, Socket halb offen)
# und der Raum wird abgemeldet.
FREEECHO2_SILENT_DISCONNECT_S = 30.0
# Nach so langer Stille fragt der Server selbst mit einem PING nach: Der Puck pingt nur im Leerlauf; wartet er auf eine
# Antwort (das Modell lädt, die Antwort dauert), schickt er nichts, beantwortet ein PING aber in jedem Zustand sofort.
# Ohne das trennte der Server jede Runde, die länger als FREEECHO2_SILENT_DISCONNECT_S dauerte (30.11.2026).
FREEECHO2_QUIET_PING_S = 10.0
# Erreichbarkeitsprobe vor einer Durchsage: so lange wartet der Server auf das PONG des Pucks (er antwortet in seiner
# Hauptschleife sofort).
FREEECHO2_PROBE_TIMEOUT_S = 2.0
