"""Vigilantia's configuration (plugin-local): its name and the places of its data, the defaults of watching,
detecting, recognising, alerting and filming. Moved out of the core's config.py with the plugin's code (Paket 5c-4,
01.12.2026); the image model and its description (VLM context, frames per description, repetition guard) stay the
core's."""

from pathlib import Path

from ....lib.config import DATA_DIR

# The plugin's folder: its i18n.json holds its texts, also those of its refusals (UserError ``catalog``).
PLUGIN_DIR = Path(__file__).resolve().parent

# The chat its alerts land in (``side_channels``): their producer, the plugin's name, is the channel of their sessions;
# the session list and the bubbles show it with this emoji and the text ``channel_label`` of its i18n.json.
ALERTS_CHAT_EMOJI = "📷"

# ============================================================
# FACE-DETECTION PROVIDER (InsightFace / onnxruntime)
# ============================================================
# InsightFace buffalo_l läuft bei 640×480 auf CPU schnell genug
# (~30–80 ms je Detection) und belegt keine GPU dauerhaft. Erst bei
# höherer Auflösung oder vielen parallelen Cams lohnt sich CUDA.
#
# - False (Default): nur CPUExecutionProvider — GPU bleibt frei für
#   andere Modelle (VLM, TTS, LLMs)
# - True: bevorzugt CUDAExecutionProvider, fällt nur auf CPU zurück
#   wenn cuDNN/CUDA nicht vorgeladen werden konnten
FACE_DETECT_USE_GPU = False
# Wenn ``FACE_DETECT_USE_GPU=True`` (und die Vigilantia-Einstellungen keine
# Provider nennen): die Karte als nvidia-smi-Index. Der Arbeitsprozess der
# Gesichtserkennung sieht nur diese Karte (CUDA_VISIBLE_DEVICES = ihre UUID).
FACE_DETECT_GPU_ID = 4
# Wie lange der Arbeitsprozess der Gesichtserkennung nach SIGKILL Zeit hat,
# zu enden, und nvidia-smi, ihn nicht mehr auf der Karte zu führen. Danach
# gilt die Freigabe als nicht nachgewiesen (``failed`` an GPU-Orc).
FACE_WORKER_END_TIMEOUT_S = 10.0
# Abstand der nvidia-smi-Abfragen beim Nachweis der Freigabe.
FACE_WORKER_PROOF_POLL_S = 0.5
# Qualitäts-Filter gegen Phantom-Gesichter: InsightFace' interner
# RetinaFace-Cutoff liegt bei 0.5 — knapp darüber (0.5–0.6) halluziniert
# er Gesichter in Texturen (Blattwerk, Astgabeln). Echte Gesichter
# scoren 0.8–0.95. Detections unter MIN_SCORE werden verworfen.
FACE_DETECT_MIN_SCORE = 0.65
# Mindest-Kantenlänge der Gesichts-Box in Pixeln. Unterhalb ~40 px kann
# ArcFace kein verlässliches Embedding extrahieren — das Match wäre
# Rauschen, der Alert wertlos.
FACE_DETECT_MIN_SIZE_PX = 40
# Zweiter Detektions-Durchgang auf den Personenboxen: Überlappen zwei
# Boxen (zwei Leute nebeneinander), findet der Durchgang dasselbe Gesicht
# in beiden. Ab dieser Überdeckung gilt der zweite Fund als derselbe und
# wird verworfen — sonst bekäme eine Person zwei Events und zwei Crops.
FACE_DETECT_ROI_DEDUPE_IOU = 0.3

# ============================================================
# VIGILANTIA: the plugin's name and its data
# ============================================================
# The name of the camera plugin (its folder under plugins/tools/): its switch, its settings, the producer of its
# alerts and the channel of their sessions. Everything it stores lies under data/vigilantia/ (since Paket 5c-3,
# 01.12.2026; scripts/migrate_vision_to_vigilantia.py moved it there from the places of the old name).
VIGILANTIA_PLUGIN = "vigilantia"
VIGILANTIA_DIR = DATA_DIR / VIGILANTIA_PLUGIN
VIGILANTIA_DB_PATH = VIGILANTIA_DIR / "vigilantia.db"           # cameras, events, persons and their face embeddings
VIGILANTIA_FACES_DIR = VIGILANTIA_DIR / "faces"                 # face crops: enroll/ for good, <camera>/<date>/ aged
VIGILANTIA_PREVIEW_FILE = VIGILANTIA_DIR / "preview.json"       # the live view's settings

# ============================================================
# PERSON DETECTION (YOLO body detection)
# ============================================================
# Die Modell-Gewichte (YOLO etc.) liegen im Vigilantia-Datenbaum, Seite an Seite mit Motion-Frames und der
# Datenbank. data/* ist gitignored — binäre Gewichte gehören nicht in die Versionierung.
VISION_MODELS_DIR = VIGILANTIA_DIR / "models"
# YOLO-Person-Detektor: erkennt GANZE Personen (Körper), ergänzend zur
# InsightFace-Gesichtserkennung. Läuft motion-gated über onnxruntime.
PERSON_DETECT_MODEL = "yolo11n.onnx"
# COCO-Klassen-Index für "person". Standard-COCO: 0.
PERSON_DETECT_CLASS_ID = 0
# Eingangsgröße (quadratisch, letterbox). 320 = schnell (~10-25 ms CPU,
# reicht für "Person ja/nein"), 640 = genauer bei kleinen/fernen Objekten.
# 640 (statt früher 480): der Detektor bestätigt jetzt auch das Edge-AI-Gate
# (Person/Fahrzeug/Tier), da zählt Trefferquote bei kleinen/fernen Objekten.
# Läuft weiter auf CPU, nur motion-/trigger-gated → der Mehraufwand
# (~480²→640² ≈ 1,8×, grob 20-45 ms statt 10-25 ms) fällt nicht ins Gewicht.
PERSON_DETECT_INPUT_SIZE = 640
# Mindest-Konfidenz, damit eine Box als Person zählt.
# 0,45 statt 0,35: Die IR-beleuchtete Wandlampe am Hauseingang kam nachts
# mit 0,38 als "Person" durch (22.08.2026, "2 Personen erkannt"); echte
# Personen liegen auch nachts >0,8. Nicht höher drehen — ferne/kleine
# Personen im Burst-Zoom-Fallback brauchen die Luft nach unten.
PERSON_DETECT_CONFIDENCE = 0.45
# IoU-Schwelle für Non-Maximum-Suppression überlappender Boxen.
PERSON_DETECT_NMS_IOU = 0.45
# GPU analog zu FACE_DETECT — Default CPU, GPU bleibt frei für LLM/VLM/TTS.
PERSON_DETECT_USE_GPU = False

# ── Edge-AI-Reaktion ──────────────────────────────────────────────────
# Pro Kamera-Klasse: reagiert AIfred überhaupt auf die Meldung der Kamera?
#   True  = ja    — Snap, YOLO-Prüfung (siehe EDGE_AI_CONFIRM), Ereignis, Alarm.
#   False = nein  — die Meldung wird verworfen, ohne Snap, YOLO, Ereignis oder Alarm.
# vehicle=False: YOLO bestätigt Fahrzeuge der Kamera-Meldung kaum noch (ferne/kleine Autos);
# der Beschreiber beschreibt Fahrzeuge weiterhin, wenn er welche auf einem Bild findet.
EDGE_AI_REACT = {
    "person": True,
    "vehicle": False,
    "animal": True,
}

# ── Edge-AI-Confirmation-Policy ───────────────────────────────────────
# Pro Edge-AI-Klasse: prüft UNSER YOLO den Kamera-Trigger? Eine Kamera-Meldung wird nie
# verworfen: Die On-Device-KI der Reolink feuert im IR-Nachtbild falsch-positive Personen,
# YOLO übersieht dunkle/verwackelte/ferne. Der Befund geht mit der Meldung zur Auswertung
# (Event ``detector: edge_ai_unconfirmed``, Hinweis im Alarmtext).
#   True  = prüfen    — YOLO zählt die Klasse (Weitwinkel + Zoom, das bessere Ergebnis);
#                       ohne Treffer läuft die Meldung als "unbestätigt" weiter.
#   False = vertrauen — keine Prüfung, kein Zusatz.
# animal=False, weil das Nano-Modell kleine/ferne Tiere oft übersieht.
# Umschaltbar: bei größerem YOLO-Modell kann animal auf True gesetzt werden.
EDGE_AI_CONFIRM = {
    "person": True,
    "vehicle": True,
    "animal": False,
}
# Welche COCO-Klassen-Indizes zählen als unsere Kategorie (volles COCO-80
# Modell liefert alle aus derselben Inferenz). vehicle: car/motorcycle/bus/
# truck; animal: bird/cat/dog/horse/sheep/cow/elephant/bear/zebra/giraffe.
EDGE_AI_COCO_MAP = {
    "person": [0],
    "vehicle": [2, 3, 5, 7],
    "animal": [14, 15, 16, 17, 18, 19, 20, 21, 22, 23],
}

# ============================================================
# VIGILANTIA BULK-DESCRIBE CLUSTERING
# ============================================================
# Clustering gruppiert Motion-/Face-/Person-Events zu Vorkommnissen —
# ein Vorkommnis = ein Cluster = ein VLM-Call + ein Alert. LÜCKENBASIERT:
# solange Bewegung mit höchstens GAP_SECONDS Abstand weiterläuft, bleibt
# es dasselbe Vorkommnis; eine größere Lücke (Szene leer) öffnet ein neues.
#
# * GAP_SECONDS — Maximale Bewegungs-Lücke innerhalb EINES Vorkommnisses.
#   Eine Person an der Türkamera steht mal kurz still — unter dieser Lücke
#   gilt das noch als derselbe Besuch. Geht jemand weg und kommt wieder
#   (Lücke größer), ist es ein neues Vorkommnis = neuer Alert. 10 s trennt
#   getrennte Besucher zuverlässig, ohne einen Besuch zu zerstückeln.
# * MAX_SECONDS — Harte Obergrenze für die Cluster-Dauer als Sicherheitsnetz
#   gegen Dauerbewegung (wehender Baum, belebte Straße): auch bei
#   lückenloser Bewegung wird spätestens danach ein neuer Cluster
#   aufgemacht, sonst entstünde ein ewiger Cluster. 300 = 5 Min.
VISION_CLUSTER_GAP_SECONDS = 10
VISION_CLUSTER_MAX_SECONDS = 300

# Watch-Standardwerte (Vigilantia) — SSOT für ``WatchConfig`` und alle Stellen,
# die eine Watch-Konfiguration bauen (Autostart, Live-Vorschau, Tool-Pfad).
# Pro Installation in ``plugins/tools/vigilantia/settings.json`` (``watch``) bzw.
# pro Kamera überschreibbar.
# * MOTION_* — MOG2-Bewegungsdetektor (nur Kameras ohne Edge-AI).
# * MIN_EVENT_INTERVAL_SEC — Mindestabstand zwischen Detektions-Events.
# * WATCH_FPS — Abtastrate eines ad-hoc gestarteten Watchers (Tool-Pfad);
#   BACKGROUND_WATCH_FPS — Hintergrund-Watcher (niedrig, GPU-schonend).
# * EDGE_AI_POLL_INTERVAL_SEC — Abstand der ``GetAiState``-Abfragen (HTTP-GET
#   auf persistenter Session; der frühere Session-Storm kam vom Re-Login).
# * EDGE_AI_SETTLE_SEC — Wartezeit nach der steigenden Flanke, bevor das Frame
#   gezogen wird: gibt dem schwenkenden PTZ-Kopf Zeit, das Subjekt zu zentrieren.
VISION_MOTION_MIN_AREA_RATIO = 0.02
VISION_MOTION_MIN_AREA_RANGE = (0.001, 0.5)   # what a camera's trigger threshold may be (share of the picture)
VISION_MOTION_HISTORY_FRAMES = 500
VISION_MOTION_VAR_THRESHOLD = 16.0
VISION_MOTION_WARMUP_FRAMES = 10
VISION_MOTION_EGO_SHIFT_PX = 3.0
VISION_MIN_EVENT_INTERVAL_SEC = 1.0
VISION_MIN_EVENT_INTERVAL_RANGE = (0.1, 60.0)   # what a camera's "min. event interval" may be (seconds)
VISION_EVENT_INTERVAL_CHOICES = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
# The event types a camera can alert on (all of them unless the camera's alert_types says otherwise).
VISION_ALERT_TYPES = ("person", "vehicle", "animal", "face")
# How many events (or occurrences) one page of the Casus lists.
VISION_CASUS_PAGE_SIZE = 50
# Vorschaubilder der Casus-Liste: Breite (px; die Liste zeigt 40 px, also doppelt für hochauflösende Bildschirme)
# und JPEG-Qualität. Burst-Ereignisse behalten nur diese Vorschau, wenn ihre Einzelbilder gelöscht werden;
# dieselbe Qualität nutzt der Endpunkt /vigilantia/frame beim Verkleinern.
VISION_THUMB_WIDTH = 160
VISION_THUMB_JPEG_QUALITY = 80
# Vigilantia's badge in the chat: events of the last minutes it counts, and how many of the newest it lists.
VISION_BADGE_WINDOW_MIN = 10
VISION_BADGE_EVENTS = 10
VISION_BADGE_REFRESH_SEC = 60    # the count asked again so older events leave the window
# Learning a person from several poses: how long the live picture waits after one arrived before asking again (ms).
VISION_ENROLL_PREVIEW_MS = 800
# A camera's quiet hours (no alerts) and its active window (watched only then), both "HH:MM", while none was set.
VISION_QUIET_HOURS_DEFAULT = ("22:00", "06:00")
VISION_SCHEDULE_DEFAULT = ("18:00", "08:00")
VISION_WATCH_FPS = 1.0
VISION_BACKGROUND_WATCH_FPS = 2.0
VISION_EDGE_AI_POLL_INTERVAL_SEC = 0.5
VISION_EDGE_AI_SETTLE_SEC = 1.0
# Wiederholte Abfrage-Fehler: Wartezeit = Intervall · 2^Fehler (Exponent gedeckelt),
# höchstens aber ``VISION_EDGE_AI_BACKOFF_MAX_SEC`` — die Kamera wird nicht zugehämmert.
VISION_EDGE_AI_BACKOFF_MAX_DOUBLINGS = 5
VISION_EDGE_AI_BACKOFF_MAX_SEC = 60.0

# PTZ-Steuerung der Live-Ansicht (ONVIF ContinuousMove): Mindestdauer einer Bewegung (ein Tipp auf dem Touchscreen ist nur ein
# Sekundenbruchteil lang) und Sicherheitsabschaltung, falls das Loslassen den
# Server nie erreicht (Verbindungsabbruch, Fenster zu): spätestens nach
# ``VISION_PTZ_DEADMAN_SEC`` fährt der Kopf von selbst nicht mehr weiter. Eine
# Sekunde, weil der Kopf in drei Sekunden eine Komplettdrehung schaffen kann;
# für mehr Weg die Taste erneut drücken. Solange die Taste gehalten wird,
# meldet die Seite im Abstand ``VISION_PTZ_HEARTBEAT_SEC`` „noch gedrückt" und
# verlängert die Frist; bricht die Verbindung ab, bleibt der Herzschlag aus und
# die Abschaltung greift nach ``VISION_PTZ_DEADMAN_SEC``.
# Geschwindigkeitsstufen (Anteil der Höchstgeschwindigkeit) und Mindestdauer: ein
# Tipp muss ein kleines Stück fahren, nicht drei grobe Sprünge.
VISION_PTZ_SPEEDS = {"fine": 0.05, "medium": 0.3, "fast": 0.6}
VISION_PTZ_DEFAULT_SPEED = "fast"

# A held key of the live view sends a sign of life this often; it must stay well below VISION_PTZ_DEADMAN_SEC.
VISION_PTZ_HEARTBEAT_SEC = 0.4

# The live view (Vigilantia page): what its settings may be (data/vigilantia/preview.json) and the choices it offers.
VISION_PREVIEW_FPS_RANGE = (0.0, 30.0)              # 0 = a still image, renewed by hand
VISION_LIVE_ANALYSIS_MIN_FPS = 2.0                  # a live analysis needs frames even while the view shows a still image
VISION_PREVIEW_VLM_COOLDOWN_RANGE = (0.5, 300.0)    # seconds between two image analyses
VISION_PREVIEW_FACE_THROTTLE_RANGE = (0.1, 60.0)    # seconds between two face events of a camera
VISION_PREVIEW_FPS_CHOICES = [0.0, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 30.0]
VISION_PREVIEW_VLM_COOLDOWN_CHOICES = [1.0, 2.0, 3.0, 5.0, 10.0, 30.0, 60.0]   # live analysis: seconds between two descriptions
VISION_PREVIEW_FACE_THROTTLE_CHOICES = [0.1, 0.2, 0.5, 1.0, 2.0, 3.0]          # live analysis: seconds between two face events
VISION_PTZ_MIN_MOVE_SEC = 0.15
VISION_PTZ_DEADMAN_SEC = 1.0

# Ereignisquelle des Edge-AI-Triggers: ``onvif`` (Abonnement, keine Dauerlast auf
# der Kamera) oder ``poll`` (``GetAiState``-Abfrage im Takt). Pro Installation in
# ``plugins/tools/vigilantia/settings.json`` (``watch.edge_ai_event_source``).
VISION_EDGE_AI_EVENT_SOURCE = "onvif"
VISION_EDGE_AI_EVENT_SOURCES = ("onvif", "poll")
VISION_ONVIF_DEFAULT_PORT = 8000
# ONVIF-PullPoint-Abonnement der Kamera-Erkennungen: Laufzeit des Abonnements,
# Erneuerung nach der Hälfte, Wartezeit eines einzelnen Pull-Aufrufs.
VISION_ONVIF_LEASE_SEC = 300
VISION_ONVIF_RENEW_SEC = 120
VISION_ONVIF_PULL_TIMEOUT_SEC = 5

# Edge-AI-Burst und Vorlauf (Vigilantia): Standardwerte, pro Installation in
# ``plugins/tools/vigilantia/settings.json`` unter ``watch`` überschreibbar.
# * BURST_INTERVAL_SEC — Abstand der Dual-Snaps im Burst.
# * BURST_LINGER_SEC — Nachlauf nach der letzten Personenmeldung. Die Kamera
#   beendet die Meldung, wenn jemand ~10 s stillsteht, und meldet bei der
#   nächsten Bewegung neu; 20 s halten so einen Vorbeigang in EINEM Burst.
# * PREROLL_SEC — Länge des Vorlauf-Ringpuffers (RTSP-Substream-Frames).
VISION_BURST_INTERVAL_SEC = 0.5
VISION_BURST_LINGER_SEC = 20.0
VISION_PREROLL_SEC = 4.0
VISION_BURST_REPORT_DEADLINE_SEC = 15.0
# Untergrenzen: Burst-Takt (schneller belastet die Kamera-API) und Bilanz-Intervall.
# Zwei Bilder gelten als dieselbe Szene, wenn ihr pHash-Abstand höchstens so groß
# ist. Gemessen an 1386 Weitwinkel/Tele-Paaren: gleiche Sicht 0–8, echtes Tele
# 22–42, dazwischen fast nichts. Genutzt für das Tele-Duplikat des Weitwinkels und
# für unbestätigte Kamera-Alarme mit unverändertem Bild.
VISION_SAME_SCENE_MAX_HAMMING = 8
VISION_BURST_MIN_INTERVAL_SEC = 0.2
VISION_BURST_MIN_DEADLINE_SEC = 1.0
# Ein Hinweis bei Neuigkeiten (neuer Name, Band-Upgrade, mehr Personen) wartet so lange, bis
# sich der Stand beruhigt hat — Erkennungen kommen oft im Sekundentakt nacheinander
# („Unbekannte Person", gleich darauf „Lord Helmchen") und sollen EINE Nachricht ergeben.
VISION_BURST_NEWS_SETTLE_SEC = 5.0

# Burst-Film: am Burst-Ende entsteht je Linse (Weitwinkel, Zoom) ein kurzes Video aus allen
# gespeicherten Burst-Bildern in Zeitfolge — der Verlauf des Vorkommnisses von der ersten
# bis zur letzten Detektion. Wenige Bilder, deshalb langsam (FPS) und ohne Längenlimit.
# * FILM_FPS — Bilder pro Sekunde im Film (2 = jedes Bild eine halbe Sekunde).
# * Auflösung — keine Konstante: jede Linse behält ihre Auflösung 1:1, die Leinwand eines Films ist das
#   größte seiner Bilder; kleinere (der Vorlauf aus dem Substream) werden mit Rändern hochskaliert.
# * FILM_CRF — x264-Qualität (kleiner = besser/größer; 23 ist der x264-Standard). Gemessen an einem
#   4K-Nachtbild-Burst: 31 Bilder ≈ 15 MB, rund ein Drittel der JPEG-Einzelbilder.
# * FILM_KEYFRAME_SEC — festes Schlüsselbild-Intervall: damit sich ein Film ohne Neukodieren an
#   Schlüsselbildern teilen lässt, z. B. für die 50-MB-Grenze von Telegram. Gemessen kostet 10 s gegenüber
#   dem x264-Standard keine messbare Größe.
VISION_FILM_FPS = 2
VISION_FILM_CRF = 23
VISION_FILM_KEYFRAME_SEC = 10

# Kennung (``classification.analyzed_by``) für Beschreibungen, die der Alarmweg erzeugt und an die Ereignisse
# schreibt (Burst-Abschluss, Kapitel, Cluster); sie unterscheidet sie von Casus-Beschreibungen und vom Nachbeschreiben.
VISION_ALERT_ANALYZED_BY = "alert-vlm"

# Aufnahme auf Zuruf (Werkzeug ``vigilantia_capture`` mit ``duration_s``): ein Agent nimmt eine Bilderfolge auf, die in Echtzeit
# (Bildabstand = Abstand der Aufnahme) zu einem Film wird, ohne Beschleunigung (Peuqui 12.11.2026).
# * RECORD_MAX_DURATION_S — Obergrenze der Aufnahmedauer; damit höchstens MAX_DURATION / MIN_INTERVAL Bilder
#   (120 s / 0,2 s = 600), die zwischengespeichert auf der Platte liegen, nicht im Arbeitsspeicher.
# * RECORD_MIN_INTERVAL_S — kleinster Bildabstand; schneller schafft die Kamera-Snap-API ohnehin nicht, und
#   ein kleinerer Abstand erzeugt nur Dubletten.
VISION_RECORD_MAX_DURATION_S = 120.0
VISION_RECORD_MIN_INTERVAL_S = 0.2

# Schwellen der Gesichtserkennung (Cosine-Similarity): ab ``known`` ein
# sicheres Match, zwischen ``unsure`` und ``known`` das unsichere Band.
# In ``plugins/tools/vigilantia/settings.json`` (``face_recognition``) überschreibbar.
VISION_FACE_THRESHOLD_KNOWN = 0.6
VISION_FACE_THRESHOLD_UNSURE = 0.5

# Overlay-Zusätze hinter dem Quell-Label im gestempelten Bild (unterscheiden die beiden Linsen einer Dual-Lens-
# Kamera und den Vorlauf vor dem Trigger) stehen in den i18n-Dateien (vision_overlay_zoom, vision_overlay_preroll):
# das Bild trägt die Sprache, die beim Aufnehmen eingestellt war.

# Cosine-Schwelle, ab der zwei Embeddings unbenannter Gesichter als
# DIESELBE unbekannte Person gelten (Cluster im Face-Crop-Store). Zu hoch
# angesetzt reißt der Cluster bei jeder Kopfdrehung und dieselbe Person
# belegt die halbe Galerie mit Duplikaten (live gesehen 25.08.2026: 5 von
# 6 Crops einer Meldung zeigten eine einzige Frau).
#
# An genau diesen Crops nachgemessen: dieselbe Frau über mehrere Ticks
# 0,456–0,536; sie gegen eine andere Person 0,00 (−0,053 bis 0,061). Die
# beiden Wolken liegen also weit auseinander, die Schwelle darf mittig
# dazwischen — 0,35 hat nach unten wie oben rund 0,1 Reserve. Bewusst
# unterhalb von ``threshold_unsure`` (0,5) des Recognizers: dort wird ein
# Live-Gesicht gegen ein sauberes Enrollment-Portrait geprüft, hier zwei
# gleich unsaubere Live-Ansichten gegeneinander.
VISION_UNKNOWN_CLUSTER_SIM = 0.35
# Beim Lernen aus dem Personarium: ist ein Embedding der Person dem neuen so ähnlich
# (Cosinus), gilt die Aufnahme als „schon gelernt" — kein weiteres Embedding. Gemessen:
# aufeinanderfolgende Aufnahmen einer Sichtung 0,5–0,8 (Spitze 0,87), bereits gelernte
# Embeddings untereinander höchstens 0,6.
VISION_EMBEDDING_DUPLICATE_SIM = 0.8

# Kopf-/Schulterausschnitt aus einer YOLO-Personenbox: Anteil der Boxhöhe
# ab Oberkante. Personen ohne erkanntes Gesicht (abgewandt, Rollstuhl, zu
# weit weg) bekommen darüber trotzdem einen Galerie-Ausschnitt, der neben
# den Gesichts-Crops nicht aus dem Rahmen fällt.
VISION_PERSON_CROP_TOP_RATIO = 0.35

# Identitäts-Kontext für den Live-Teleprompter: so viele Sekunden nach
# einer sicheren face_known-Erkennung wird der Name dem Continuous-VLM
# als Fakt mitgegeben. Kurz halten — ist die Person aus dem Bild, soll
# der Name nicht mehr suggeriert werden (Halluzinationsgefahr).
VISION_IDENTITY_CONTEXT_WINDOW_SEC = 15.0
