# Calculator Plugin

> **English version:** [calculator.md](../../../en/guides/plugins/calculator.md)

**Datei:** `aifred/plugins/tools/calculator/`

Exaktes Rechnen und Datumsrechnung für Agenten ohne Python-Sandbox; Sprachmodelle verrechnen sich bei langen Zahlen
und Datumsangaben. Der Ausdruck wird über das `ast`-Modul von Python geparst und Knoten für Knoten gegen eine
Freigabeliste ausgewertet — kein `eval()`, kein `sympy.sympify`, kein Attributzugriff, keine Keyword-Argumente,
keine Lambdas, keine Comprehensions. Aufrufbar ist nur, was in `functions.py` (`FUNCTIONS`, `CONSTANTS`) steht.

## Tools

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `calculate` | Mathematischen Ausdruck exakt auswerten | READONLY |
| `calculate_date` | Datumsrechnung: Wochentag und Kalenderdaten, Abstand zweier Daten, Tage/Wochen/Monate/Jahre addieren | READONLY |

Beide tragen `checks_work`: Der Prüfer der Rezension (Censor) behält sie.

### Parameter (`calculate`)

| Parameter | Typ | Pflicht | Beschreibung |
|-----------|-----|---------|--------------|
| `expression` | string | ja | Mathematischer Ausdruck, z. B. `4832 * 0.17` oder `mean([2, 4, 4, 4, 5, 5, 7, 9])` |

### Parameter (`calculate_date`)

| Parameter | Typ | Pflicht | Beschreibung |
|-----------|-----|---------|--------------|
| `operation` | string | ja | `info`, `difference` oder `add` |
| `date` | string | ja | `YYYY-MM-DD` oder `today` (lokales Datum des Servers) |
| `other_date` | string | nur `difference` | zweites Datum |
| `days`, `weeks`, `months`, `years` | integer | nein | nur `add`; ganze Zahlen, auch negativ |

## `calculate`

**Operatoren:** `+ - * / // % **`, unäres `+`/`-`, Klammern.

**Funktionen:** `sqrt`, `isqrt`, `cbrt`, `exp`, `log` (ein oder zwei Argumente), `log10`, `log2`, `sin`, `cos`,
`tan`, `asin`, `acos`, `atan`, `atan2`, `sinh`, `cosh`, `tanh`, `degrees`, `radians`, `hypot`, `floor`, `ceil`,
`factorial`, `comb`, `perm`, `gcd`, `lcm`, `abs`, `round` (ein oder zwei Argumente), `min`, `max`, `sum` sowie
Statistik `mean`, `median`, `mode`, `stdev`, `pstdev`, `variance`, `pvariance`. **Konstanten:** `pi`, `e`, `tau`.
Winkelfunktionen rechnen im Bogenmaß (`sin(radians(30))`). Eine Liste `[1, 2, 3]` ist nur als Argument von `min`,
`max`, `sum` und den Statistikfunktionen erlaubt (diese nehmen auch mehrere Werte: `mean(1, 2, 4)`).

**Exakt rechnen:**

- Ganze Zahlen bleiben `int`: `2**64 + 1` ist `18446744073709551617`.
- Ein Dezimal-Literal ist der Bruch, den sein Quelltext sagt (`Fraction("0.1")`), nicht der nächste Double:
  `0.1 + 0.2 - 0.3` ist `0`. Den Text liefert `ast.get_source_segment`, denn der von Python geparste Wert ist schon
  gerundet.
- `/` zwischen exakten Zahlen ergibt einen Bruch; `**` mit ganzzahligem Exponenten bleibt exakt (auch negativ).
- `sqrt` einer exakten Quadratzahl (auch eines Bruchs, `sqrt(9/4)`) bleibt exakt. Gleitkomma entsteht erst durch
  eine irrationale Funktion (`sin`, `log`, `sqrt` einer Nicht-Quadratzahl …), eine Konstante (`pi`) oder einen
  nicht ganzzahligen Exponenten.
- Statistik rechnet über Brüchen: `mean([1, 2])` ist `1.5`, `variance([1, 2, 3, 4])` ist `5/3`.

**Ausgabe** (für das Modell: Punkt als Dezimaltrennzeichen, kein `format_number`): `<Ausdruck> = <Ergebnis>`.

| Ergebnis | Ausgabe | Beispiel |
|----------|---------|----------|
| ganze Zahl | alle Ziffern | `2**64 + 1 = 18446744073709551617` |
| Bruch mit endlicher Dezimaldarstellung (höchstens 15 signifikante Stellen) | die Dezimalzahl | `0.1 + 0.2 = 0.3`, `4832 * 0.17 = 821.44` |
| anderer Bruch | Bruch und Näherung mit 15 Stellen | `1/3 = 1/3 ≈ 0.333333333333333` |
| Gleitkomma | 15 signifikante Stellen (`.15g`), ganze ohne `.0` | `sqrt(2) = 1.4142135623731` |

Der Bruch `3/10` erscheint also nicht als `3/10 ≈ 0.3`: Ein „≈“ neben einem exakten Dezimalwert wäre falsch und
würde das häufigste Ergebnis (`4832 * 0.17`) unnötig verlängern.

**Schutz des Dienstes** (`config.py`, keine Vorsichtsgrenze, sondern damit eine Eingabe wie `9**9**9` keinen
Arbeiter blockiert): Ein Ergebnis darf höchstens `MAX_RESULT_BITS` (14 000 Bit, etwa 4 200 Dezimalstellen) groß sein.
Das gilt für jedes Zwischenergebnis; bei Potenzen, `factorial`, `comb` und `perm` wird die Größe vorab aus den
Operanden geschätzt und die Rechnung nicht erst begonnen. 14 000 Bit liegen unter Pythons Grenze von 4 300 Ziffern
für die Umwandlung in Text, jedes angenommene Ergebnis lässt sich also vollständig ausgeben. `2**4096`, `1000!`,
`1500!` und `comb(14000, 7000)` gehen durch (Gemessen: unter 5 ms), `10**4300` und `9**9**9` nicht. Eine Zahl darf
höchstens `MAX_DECIMAL_DIGITS` (1000) Dezimalstellen im Exponenten haben (`1.5e-300`), `round` höchstens so viele
Stellen.

Fehler (nicht erlaubter Ausdruck, Division durch null, Bereichsfehler, zu großes Ergebnis) kommen als
JSON-Fehlerobjekt `{"error": "Cannot evaluate '...': ..."}` zurück, statt eine Exception zu werfen.

## `calculate_date`

Nur Standardbibliothek (`datetime`, `calendar`), proleptischer gregorianischer Kalender, Jahre 1 bis 9999; keine
Uhrzeit, keine Zeitzonen, keine Feiertage. Ergebnis als JSON:

- `info`: `date`, `weekday` (englischer Name), `iso_weekday`, `iso_week`, `iso_year`, `day_of_year`,
  `days_in_month`, `is_leap_year`.
- `difference`: `days` (`other_date − date`, mit Vorzeichen), `weeks` und `remaining_days` (mit demselben
  Vorzeichen) und `calendar_distance` mit `years`, `months`, `days` (ohne Vorzeichen, von der früheren zur späteren
  Zeit gezählt: ganze Monate ab dem früheren Datum, ein zu kurzer Monat zählt bis zu seinem letzten Tag, dann die
  übrigen Tage).
- `add`: `start_date`, `result_date` und die Felder von `info` für das Ergebnis, dazu `clamped`. Jahre und Monate
  werden zuerst addiert; hat der Zielmonat den Tag nicht, wird auf den Monatsletzten gekürzt und `clamped` ist
  `true` (`2026-01-31` + 1 Monat = `2026-02-28`); danach kommen Wochen und Tage.

`today` ist das lokale Datum des Servers (`date.today()`). Ungültige Eingaben (unmögliches Datum, unbekannte
Operation, fehlendes `other_date`, Ergebnis außerhalb der Jahre 1 bis 9999) kommen als JSON-Fehlerobjekt zurück.

## Beschreibungen

Die Beschreibungen und Parameter für das Modell stehen in `prompts/tools/` (`calculate.txt`,
`calculate.params.json`, `calculate_date.txt`, `calculate_date.params.json`), nicht im Code. Anleitungs-Fragmente
unter `prompts/<de|en>/` hat das Plugin nicht.

## Konfiguration

Keine Einstellungen, keine Abhängigkeiten, keine API-Keys — das Plugin ist immer verfügbar. Die Konstanten in
`config.py` (Größengrenze, Dezimalstellen, signifikante Stellen, Wochentagsnamen) sind Code, keine Einstellungen.
