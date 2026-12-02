# EPIM Plugin

> **English version:** [epim.md](../../../en/guides/plugins/epim.md)

**Datei:** `aifred/plugins/tools/epim/`

Zugriff auf eine EssentialPIM-Datenbank (Firebird 2.5, eingebettet): Termine, Kontakte, Notizen, Aufgaben und die Titel der Passworteinträge. Jedes Modul ist in den Plugin-Einstellungen einzeln **Aus**, **Lesen** oder **Lesen und Schreiben**; standardmäßig sind Kalender, Kontakte, Notizen und Aufgaben lesbar und Passwörter aus.

## Tools

| Tool | Beschreibung | Tier | Angeboten |
|------|-------------|------|-----------|
| `epim_search` | Termine, Kontakte, Notizen, Aufgaben, Passwort-Titel; Listen der Kategorien, Kalender, Aufgabenlisten, Notizbäume | READONLY | für lesbare Module |
| `epim_get` | Ein Termin, Kontakt oder eine Notiz mit allen Tabs | READONLY | für lesbare Module |
| `epim_create` | Termin, Kontakt, Notiz, Aufgabe anlegen | WRITE_DATA | für beschreibbare Module |
| `epim_update` | Termin, Kontakt, Notiz, Notiz-Tab, Aufgabe ändern | WRITE_DATA | für beschreibbare Module |
| `epim_delete` | In den EPIM-Papierkorb verschieben | WRITE_SYSTEM | für beschreibbare Module |

Die Aufzählung der Entitätstypen jedes Tools enthält nur die freigegebenen Module; ein Tool ohne freigegebenes Modul wird nicht angeboten. Die Anleitung besteht aus Tool-Fragmenten (`prompts/<lang>/epim_*.txt`) und Modul-Fragmenten (`prompts/<lang>/modules/<modul>.txt`, Schreibregeln in `<modul>.write.txt`) — das Modell sieht nur die Regeln der freigegebenen Module.

## Schutz der Datenbank

Für jedes Modul, das nicht auf Schreiben steht, greifen voneinander unabhängige Sperren:

1. Tool und Entitätstyp werden nicht angeboten.
2. Die Datenbankschicht prüft bei jedem Aufruf das Modul (`EpimModuleDisabled`, `EpimWriteDisabled`).
3. Jeder Lesezugriff läuft in einer nur-lesenden Transaktion, die sofort wieder endet.
4. Steht kein Modul auf Schreiben, ist die Datei im Firebird-Modus `read_only` — die Engine lehnt jede Änderung ab. Das Speichern der Einstellungen setzt diesen Modus um.

Weitere Regeln, auch für beschreibbare Module:

- Jede Transaktion endet mit dem Aufruf (Commit oder Rollback als Einheit), mit 10 s Sperr-Zeitlimit statt unbegrenztem Warten. Die Datenbankaufrufe laufen in einem Worker-Thread und blockieren den Event-Loop nicht.
- AIfred verbindet sich ohne EPIMs Datenbank-Trigger (`DB_CONNECT0` trägt sonst jede Sitzung in `CONNECTIONS` ein). Die Trigger auf den Tabellen laufen normal.
- Wird die Datei ersetzt (neuer Spiegel), verbindet sich der nächste Aufruf neu.
- Eingaben werden streng geprüft: Datum nur als `YYYY-MM-DD` bzw. `YYYY-MM-DD HH:MM`, unbekannte Felder führen zu einer Fehlermeldung statt still zu verschwinden, ein Ende vor dem Start wird abgelehnt.
- Serientermine (EPIM erzeugt jedes Vorkommen als eigene Zeile) und Einträge mit Untereinträgen werden nicht geändert oder gelöscht — das bleibt EPIM vorbehalten.
- Kontaktfelder: Der Codec schreibt nur, wenn er die gespeicherten Felder vollständig versteht und bytegenau zurückschreiben kann; sonst lehnt er ab. Lesen meldet unvollständig gespeicherte Felder (`field_data_error`).
- Löschen ist ein Verschieben in den EPIM-Papierkorb (`STATUS=1`, `DELETED`), wie EPIM selbst es macht.

**Noch nicht freigeschaltet**, bis EPIMs eigenes Schreibformat per Referenzprotokoll belegt ist: Notizen und Aufgaben anlegen, Notiztext ändern, Aufgaben abhaken, Passworteinträge anlegen oder ändern. Das Tool meldet das ausdrücklich.

## EPIM-Eigenheiten

- „Kein Datum“ speichert EPIM als 30.12.1899 (Delphi-Nullwert); AIfred gibt dafür `null` aus.
- Ganztägige Termine: Ende in EPIM = Mitternacht nach dem letzten Tag; AIfred nimmt und liefert den letzten Tag einschließlich.
- Notiztext zeigt EPIM aus `FORMATEDTEXT` (zlib-komprimiertes RTF); `TEXT` ist die Klartextkopie.
- Standard-Kontaktfelder tragen in der Datenbank keinen Namen; die Namen stehen in `contact_fields.py` (nur belegte Felder). Datumsfelder enthalten Delphi-Tageszahlen.

## Spiegel von Aragon

Die Arbeits-DB liegt auf Aragon (Windows). Das Skript `aragon/push-epim-to-mini.ps1` kopiert sie zum Mini, sobald EssentialPIM geschlossen ist (exklusives Öffnen schlägt sonst fehl). Auf dem Mini baut `install-mirror` die Kopie per Firebird-Sicherung und -Wiederherstellung neu auf, vergleicht die Datensatzzahl jeder Tabelle, setzt sie schreibgeschützt und tauscht sie atomar gegen die konfigurierte Datei; die vorige bleibt als `.previous`. Steht ein Modul auf Schreiben, verweigert `install-mirror`, damit AIfreds Änderungen nicht überschrieben werden.

## Löschungen in die Groupware

EPIMs Option „Gelöschte Einträge automatisch auf Gegenseite löschen“ bleibt beim Abgleich mit dem Server aus: In rund jedem vierten Lauf verliert EPIM beim Lesen Einträge, hält sie für auf dem Server gelöscht und löscht sie mit der Option bei sich. Der Server liefert dabei vollständig.

Ohne die Option erreicht eine Löschung in EPIM den Server nicht. Das übernimmt der Hintergrundteil `epim_deletion_sync` des Plugins (`deletion_sync.py`): Er liest die neueste von EPIM selbst geschriebene Sicherung, nimmt alles, was seit dem letzten Lauf in den Papierkorb gekommen ist, und löscht es auf dem Server, solange EPIM keinen aktiven gleichen Eintrag hat. Termine brauchen genau einen nicht wiederkehrenden Treffer mit gleichem Titel und Beginn, Kontakte genau einen mit gleichem Namen (der Server hat für Kontakte womöglich keinen Papierkorb). Aufgaben stehen auf dem Server oft als Kopie in mehreren Listen: Es fallen alle mit gleichem Titel, aber höchstens eine je Liste. Serien und mehrdeutige Treffer werden nur gemeldet. Nicht abgedeckt sind Löschungen auf dem Server, die bleiben in EPIM stehen.

Den Server erreicht er nur über den Kern: Ein anderes Plugin bietet ihn als Groupware an (Hook `groupware`, `lib/groupware.py`; heute die Termine, Kontakte und Aufgaben von Nextcloud), kein Plugin importiert das andere. Der Teil läuft, solange das Plugin an ist, sofort beim Start und danach alle `EPIM_DELETION_SYNC_INTERVAL_MINUTES` Minuten (Standard 60, wie der stündliche systemd-Timer bis Paket 8b). Ein geändertes Intervall gilt ab der nächsten Pause; die laufende Pause endet mit dem alten Wert. Ist das Plugin aus, läuft er nicht. Es läuft immer nur ein Lauf: Wird das Plugin während eines Laufs aus- und wieder eingeschaltet, läuft der alte in seinem Thread zu Ende, und der erste Lauf des neuen Teils wird übersprungen. Ein Lauf tut nichts und sagt, warum, wenn die Einstellung „Löschungen in die Groupware übertragen“ aus ist, `data/epim/deletion_sync.json` fehlt oder kein Plugin eine Groupware anbietet (das Plugin der Cloud aus oder nicht da); erst danach fragt er nach der Groupware, und melden zwei Plugins eine, scheitert er mit Fehler. Lässt sich das Intervall nicht lesen (kaputte `settings.json` des Plugins), endet der Teil mit Fehler im Log und läuft erst nach Aus- und Einschalten des Plugins oder einem Neustart wieder.

Im Einstellungsfenster des Plugins steht unter „Abgleich der Löschungen“ sichtbar, was der Abgleich gerade tut (Plugin aus, beendet, Lauf im Gang, wartet), wann sein letzter Lauf seit dem Start von AIfred endete und mit welchem Ergebnis (gelöscht, nichts zu löschen, nichts Neues, Stopp durch die Bremse, nicht erreichbar, nicht eingerichtet, Einstellung aus, keine Groupware, übersprungen, Fehler). Einzelheiten je Lauf stehen im Log (`logs/aifred_debug.log`).

Einstellungen des Abgleichs stehen in `data/epim/deletion_sync.json` (`ssh_host`, `ssh_port`, `ssh_user`, `backup_dir`, `backup_glob`, `work_dir`, `max_deletions`, `notify_channel`, `notify_recipient`, `stop_subject`, `stop_text`), die Zeitmarke in `data/epim/deletion_sync_state.json`. Über `max_deletions` löscht ein Lauf nichts und benachrichtigt den Benutzer je Sicherung einmal. Ist der EPIM-Rechner aus, endet der Lauf sofort ohne Fehler, ist die Sicherung schon verarbeitet, passiert nichts. Eine Löschung erreicht den Server also mit der nächsten Sicherung, die EPIM schreibt. Den Plan eines Laufs zeigt, ohne etwas zu löschen, die Marke zu setzen oder jemanden zu benachrichtigen:

```
AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.tools.epim.deletion_sync
```

## Konfiguration

In den Plugin-Einstellungen (gespeichert in `aifred/plugins/tools/epim/settings.json`):

| Feld | Bedeutung |
|------|-----------|
| `EPIM_DB_PATH` | Pfad zur `.epim`-Datei |
| `EPIM_MODULE_CALENDAR`, `_CONTACTS`, `_NOTES`, `_TODOS` | `off`, `read` (Standard) oder `write` |
| `EPIM_MODULE_PASSWORDS` | `off` (Standard), `read` (nur Titel) oder `write` |
| `EPIM_DELETION_SYNC` | `on` (Standard) oder `off`: Löschungen in die Groupware übertragen |
| `EPIM_DELETION_SYNC_INTERVAL_MINUTES` | Minuten zwischen zwei Läufen des Abgleichs (Standard 60) |

Die eingebettete Firebird-Bibliothek liegt in `lib/firebird25/` (nicht versioniert).

## Wartung

```
python -m aifred.plugins.tools.epim.maintenance validate FILE
python -m aifred.plugins.tools.epim.maintenance rebuild SOURCE DEST
python -m aifred.plugins.tools.epim.maintenance set-mode FILE read-only|read-write
python -m aifred.plugins.tools.epim.maintenance snapshot FILE OUT.json
python -m aifred.plugins.tools.epim.maintenance diff BEFORE.json AFTER.json
python -m aifred.plugins.tools.epim.maintenance install-mirror INCOMING
python -m aifred.plugins.tools.epim.maintenance make-fixture SOURCE DEST
```

`make-fixture` erzeugt die Test-Datenbank für die Integrationstests (`data/epim/test-fixture.epim`): das komplette EPIM-Schema mit Triggern und Views, aber nur die Grundtabellen, keine Einträge.
