# Dateiwerkzeuge des Dokumentenordners (Kern)

> **English version:** [document-tools.md](../../en/guides/document-tools.md)

**Datei:** `aifred/lib/document_tools.py`; Beschreibungen und Parameter an das Modell in `prompts/tools/`, die
Anleitung je freigeschaltetem Werkzeug in `prompts/<de|en>/document_tools/` (`_intro.txt`, eine Datei je Werkzeug,
`a+b.txt` für Abläufe aus mehreren; `prompt_loader.load_tool_instructions`, derselbe Lader wie für die Plugins).

Die Dateiwerkzeuge geben dem LLM direkten Dateizugriff auf das Dokumenten-Verzeichnis (`data/documents/`) sowie die zentrale Verwaltung aller ChromaDB-Vektordatenbank-Collections.

**Kern seit 01.12.2026** (Peuqui: Dateien sind Grundfunktion): Bis dahin waren sie das Plugin „Scriptorium“ (`workspace`), das sich abschalten ließ. Der Kern braucht Dateien im Dokumentenordner an vielen Stellen (die Akte der Horarium-Aufträge, `lib/job_notes.py`; die Dateiverwaltung der Oberfläche; die Mitschriften der Teilaufträge, `lib/task_run.py`; Bilder aus Dateien für `describe_image`; der Prüfer der Rezension). Die Werkzeuge sind deshalb immer da, auch wenn alle Plugins aus sind; es gibt keinen Schalter mehr. Welcher Agent welches Werkzeug bekommt, entscheidet weiter seine Werkzeugliste in `data/agents.json`. Im Agenten-Editor stehen sie als eigene Gruppe „Scriptorium“ nach „Bilder“, in der Legende des Sub-Agenten als Gruppe nach den Plugins (Kern-Texte `tool_group_documents`, `tool_group_documents_description`).

**Nur für den Eigentümer** (seit 22.11.2026): Der Dokumentenordner gehört dem Eigentümer. Der Kern bietet diese Werkzeuge nur an, wenn er der Auftraggeber ist (`security.in_owner_context`: Browser, verifizierter Eigentümer auf einem Kanal, eigene Aufträge); ebenso `translate_file`, `narrate_file` und `print_file`. Ein fremder Absender, ein AI-Connect-Peer und ein Webhook bekommen keins davon, auch nicht die lesenden Werkzeuge der Stufe READONLY.

## Tools

### Dateisystem

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `list_files` | Dateien und Ordner im Dokumenten-Verzeichnis auflisten | READONLY |
| `read_file` | Datei lesen (PDFs seitenweise, Text mit Zeilenbereichen) | READONLY |
| `write_file` | Textdatei schreiben (eine vorhandene wird überschrieben) | WRITE_DATA |
| `patch_file` | Eine genaue Textstelle ersetzen (eindeutig, oder alle mit `replace_all`) | WRITE_DATA |
| `search_in_file` | Zeilen mit einem wörtlichen Text in einer Datei finden (mit Zeilennummern für `read_file`) | READONLY |
| `create_folder` | Unterordner anlegen | WRITE_DATA |
| `rename` | Datei oder Ordner umbenennen (hält den ChromaDB-Index synchron) | WRITE_DATA |
| `set_entry_file` | Einstieg der Sitzung setzen: die Datei, mit der man dorthin kommt, wo die Arbeit hinführt (eine je Sitzung) | WRITE_DATA |
| `copy_file` | Datei kopieren (serverseitig, binärsicher — auch MP3/PDF) | WRITE_DATA |
| `move_file` | Datei oder Ordner verschieben (Index folgt verschobenen Dateien) | WRITE_DATA |
| `delete_file` | Datei löschen (entfernt sie auch aus dem Index) | WRITE_DATA |
| `delete_folder` | Ordner löschen (standardmäßig leer, `recursive=true` löscht den ganzen Baum) | WRITE_DATA |

### ChromaDB (Vektordatenbank)

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `index_document` | Datei in ChromaDB einspeisen (Chunking + Embedding) | WRITE_DATA |
| `search_documents` | Indexierte Dokumente semantisch durchsuchen (Ordner-Filter, Pagination, MMR) | READONLY |
| `list_indexed` | Alle indexierten Dokumente anzeigen | READONLY |
| `list_orphaned` | Indexierte Dokumente anzeigen, deren Quelldatei auf der Platte fehlt | READONLY |
| `chromadb_stats` | Alle Collections mit Eintragsanzahl anzeigen | READONLY |
| `chromadb_clear` | Alle Einträge einer Collection löschen | WRITE_SYSTEM |

## Features

### Dateizugriff
- **PDF seitenweise lesen:** `read_file(filename="report.pdf", pages="1-5")` oder `pages="3,7,10-12"`
- **Große Textdateien abschnittweise:** `read_file(filename="log.txt", line_start=100, line_end=200)`; ab `READ_FILE_CHUNK_THRESHOLD_KB` (30 KB) sagt die Beschreibung dem Modell, in Zeilenbereichen zu lesen
- **Einstieg der Sitzung:** `set_entry_file(path="projekt/viewer.html")` nennt die Datei, mit der man in der Sitzung dorthin kommt, wo die Arbeit hinführt (HTML-Viewer, Hauptskript, das alles baut). Der Einstieg ist ein Feld der Sitzung (`entry`), keine Markierung an den Dateien: die Ergebnisleiste über dem Eingabefeld zeigt ihn zuerst, mit dem Wort „Einstieg“. Beim Öffnen liefert die Sitzung ihn mit; eine Änderung geht an die offenen Tabs als Ereignis `session_entry` (Pfad und Datei mit ihrem Stand). Eine je Sitzung: ein neuer Einstieg ersetzt den alten. Die Datei muss im Dokumentenordner liegen, sonst meldet das Werkzeug „File not found“; sie muss nicht im selben Zug geschrieben worden sein. Verschwindet die Datei, gibt es keinen Einstieg mehr. Verschieben und Umbenennen durch `move_file` und `rename` ziehen den Einstieg mit (auch innerhalb eines verschobenen Ordners); das Umbenennen auf der Dokumentenseite zieht ihn bisher nicht mit
- **Pfade gelten ab dem Dokumentenordner:** ein Pfad, der mit `documents/` beginnt, wird von jedem Werkzeug abgelehnt (er landete sonst in `documents/documents/`), nicht stillschweigend gekürzt
- **Path-Traversal-Schutz:** Alle Pfade werden gegen `data/documents/` validiert — kein Ausbruch möglich
- **Antwort beim Schreiben:** `write_file` und `patch_file` melden Zeichenzahl und Größe (`chars` bzw. `old_chars`/`new_chars`, `size_kb`); zurückgelesen wird die Datei nicht. Eine HTML-Datei erscheint eingebettet im Chat
- **Schreibformate:** jede Textdatei, gleich welche Endung (.py, .js, .css, .yaml …); entscheidend ist der Inhalt: `patch_file` ändert nur gültigen UTF-8-Text, `write_file` überschreibt keine Datei, die kein Text ist (Bild, GLB, Office-Datei). Bis 04.12.2026 galt eine feste Endungsliste

### ChromaDB-Verwaltung
- **Index:** Unterstützt PDF, TXT, MD, CSV, DOCX, XLSX, PPTX, ODT, ODS, ODP
- **Chunking:** Automatisch in ~800-Token-Abschnitte mit Overlap
- **Semantische Suche:** Embedding-basiert über alle indexierten Dokumente
- **Ordner-Filter:** `search_documents(folder="bibel")` schränkt die Suche ein und schließt alle verschachtelten Unterordner automatisch mit ein
- **Von selbst:** Was der Benutzer auf der Dokumentenseite in den lokalen Ordner hochlädt, wird nach dem Speichern im Hintergrund indexiert. Scheitert das, bleibt die Datei, und eine Meldung sagt warum. Von Agenten Erzeugtes kommt nur über `index_document` in den Index: Arbeitsdateien und eigene Ausgaben sollen nicht als Quelle wiederkehren.
- **Der Index folgt der Datei:** Löschen entfernt Datei und Index. Klappt das am Index nicht, bleibt die Datei, und die Antwort sagt es, sonst fände die Suche weiter, was es nicht mehr gibt. Umbenennen und Verschieben ziehen die Abschnitte samt Embeddings um, auch alles unter einem Ordner.
- **Weitere Quellen:** Dateien einer Dokumentenquelle (z. B. Nextcloud) indexiert der Benutzer auf der Dokumentenseite (Kontextmenü „Indexieren“, Knopf „Diesen Ordner indexieren“), je Datei oder ganzen Ordner; am Symbol jeder Datei steht, wie viele Abschnitte im Index sind, und „Aus dem Index nehmen“ lässt die Datei, wo sie ist. Die Datei bleibt dort, der Index hält ihren Text unter `<quelle>:/<id>`, z. B. `nextcloud_files:/berichte/x.pdf`. `read_file` erreicht sie nicht; `folder="nextcloud_files:"` deckt die ganze Quelle ab. Ändert sich die Datei, gilt wie bei lokalen Dateien: neu indexieren. Agenten können nur lokale Dateien indexieren
- **Relevanz-Labels:** Jeder Treffer wird mit `high` / `medium` (Ähnlichkeit) oder `context` (Nachbar-Chunks rund um einen Treffer) markiert
- **MMR-Diversifizierung:** Ergebnisse werden über Dateien/Vektor-Regionen verteilt, statt viele fast identische Chunks zurückzugeben
- **Pagination:** Dieselbe Query mit `page=2`, `page=3`, … erneut aufrufen — die Antwort liefert `has_more` plus `next_page_hint` oder `pagination_note`, ob tiefere Seiten lohnen
- **Orphan-Bereinigung:** `list_orphaned` findet Index-Einträge, deren Quelldatei auf der Platte gelöscht wurde. Einträge aus weiteren Quellen zählen nicht dazu, auch wenn die Datei dort gelöscht wurde
- **Zentrale Verwaltung:** `chromadb_stats` zeigt Documents und alle Agent-Memory-Collections auf einen Blick

## Sicherheit

- Alle Dateioperationen sind auf `data/documents/` beschränkt
- Path-Traversal-Versuche (z.B. `../../etc/passwd`) werden blockiert
- Dateien und Ordner löschen erfordert WRITE_DATA, wie Schreiben
- ChromaDB-Clear erfordert WRITE_SYSTEM (höchste Stufe vor ADMIN) und `confirm=true` nach Rückfrage beim Benutzer
- `read_file`, `search_in_file` und `list_files` prüfen Arbeit, ohne etwas zu ändern (`checks_work`): Der Prüfer der Rezension behält sie
- `search_documents` ist READONLY: Was der Benutzer aus einer Quelle indexiert, finden Agenten auf jedem Kanal, auch wenn die Quelle selbst eine höhere Stufe verlangt. Indexieren aus einer Quelle ist deshalb eine bewusste Entscheidung des Benutzers je Datei oder Ordner, auch nach einem Hochladen dorthin, und nur auf der Dokumentenseite möglich
