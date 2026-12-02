# Calculator Plugin

> **English version:** [calculator.md](../../../en/guides/plugins/calculator.md)

**Datei:** `aifred/plugins/tools/calculator/`

Exaktes Rechnen, Datumsrechnung und Einheitenumrechnung für Agenten ohne Python-Sandbox; Sprachmodelle verrechnen sich bei langen Zahlen
und Datumsangaben. Der Ausdruck wird über das `ast`-Modul von Python geparst und Knoten für Knoten gegen eine
Freigabeliste ausgewertet — kein `eval()`, kein `sympy.sympify`, kein Attributzugriff, keine Keyword-Argumente,
keine Lambdas, keine Comprehensions. Aufrufbar ist nur, was in `functions.py` (`FUNCTIONS`, `CONSTANTS`) steht.

## Tools

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `calculate` | Mathematischen Ausdruck exakt auswerten | READONLY |
| `calculate_date` | Datumsrechnung: Wochentag und Kalenderdaten, Abstand zweier Daten, Tage/Wochen/Monate/Jahre addieren | READONLY |
| `convert_units` | Einheiten umrechnen (pint), besonders US/imperial ↔ metrisch | READONLY |

Alle drei tragen `checks_work`: Der Prüfer der Rezension (Censor) behält sie.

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

## `convert_units`

Rechnet Einheiten um, vor allem US/imperial ↔ metrisch (Kubikzoll, Gallonen, Unzen, psi, foot-pound, °F …), mit
[pint](https://pint.readthedocs.io) (`requirements.txt` des Plugins: `pint==0.26.2`). Parameter: `value` (Zahl),
`from_unit`, `to_unit` (pint-Schreibweise: `cubic_inch`, `in**3`, `liter`, `degF`, `km/h`, `kg*m/s**2`).

`value` ist ein JSON-Zahlentyp, kein String: Das liefern Modelle bei einer Größe am zuverlässigsten, und pint rechnet ohnehin
mit Faktoren, ein String brächte keine Genauigkeit. Ein Text, `true`, `null`, `nan` oder `inf` ist ein Fehler. Eine Dezimalzahl
gilt, wie sie geschrieben wurde (`0.1` ist 1/10, nicht der nächste Double).

Ergebnis als JSON: `{"value": 100, "from_unit": "degree_Fahrenheit", "to_unit": "degree_Celsius", "result": 37.7777777777778}`.
Die Einheiten stehen so, wie pint sie verstanden hat (voller Name, Potenzen als `inch ** 3`), `result` hat 15 signifikante
Stellen (`config.SIGNIFICANT_DIGITS`), eine ganze Zahl steht ohne Nachkommastelle.

- **Exakt:** Die UnitRegistry rechnet mit `non_int_type=Fraction`. Mit Floats bliebe Rauschen (`0 degC` → `31.999999999999993`
  degF, `1 in**3` → `16.387063999999995` ml), das die Rundung auf 15 Stellen nicht immer beseitigt. Preis: pint kann eine
  Einheit mit Exponent dann nicht selbst ausgeben (sein Format scheitert an `Fraction`), deshalb schreiben
  `unit_name` und `_dimension` in `units.py` die Namen selbst (`kilogram * meter / second ** 2`).
- **Eine Registry je Prozess** (`units.registry()`, `functools.cache`), nicht je Aufruf: Aufbau rund 0,13 s, `import pint`
  rund 0,15 s; beides erst beim ersten Aufruf (`pint` wird in `__init__.py` nicht beim Laden importiert, `calculate` hängt
  nicht daran). Danach kostet eine Umrechnung rund 0,04 ms. `cache_folder=None`: pints Platten-Cache (flexcache) bleibt
  aus, nichts wird nach `~/.cache` geschrieben.
- **Mehrdeutige Namen** (in `prompts/tools/convert_units.txt` erklärt, das Ergebnis nennt den Namen, der gerechnet wurde):
  `gallon`, `pint`, `quart`, `cup`, `fluid_ounce` sind US; britisch heißen sie `imperial_gallon`, `imperial_pint`,
  `imperial_quart`, `imperial_cup`, `imperial_fluid_ounce`. `ounce` ist die Gewichtsunze, `ton` die kurze US-Tonne (2000 lb);
  `long_ton` die britische, `metric_ton`/`tonne` die metrische. `Gal` ist das Galileo (Beschleunigung), `mil` ein Winkel.
- **Temperaturen:** `degC`, `degF`, `kelvin` sind absolute Temperaturen (`Quantity(value, unit)` statt Multiplikation,
  sonst ginge `100 degF → degC` nicht); eine Differenz heißt `delta_degC`, `delta_degF`.
- **Fehler** als JSON `{"error": …}`: unbekannte Einheit (`UndefinedUnitError`), unverträgliche Dimensionen (die Meldung
  nennt beide: `incompatible dimensions length → mass ('m' → 'kg')`), Syntaxfehler, leere Einheit (pint hielte `""` für
  „dimensionslos“), ein Wert, der keine endliche Zahl ist. Gefangen werden `pint.PintError`, `ValueError` und
  `ArithmeticError` (`units.UNIT_ERRORS`).
- **Sicherheit:** pint parst den Einheitenausdruck mit eigenem Tokenizer und Auswerter (`pint/pint_eval.py`:
  `plain_tokenizer`, `build_eval_tree`, `EvalTreeNode.evaluate` ruft nur die Operatoren aus `_BINARY_OPERATOR_MAP`;
  `pint/util.py`: `ParserHelper.eval_token` macht aus einer Zahl `int`/`float`, aus einem Namen einen Registry-Lookup).
  Auf dem Weg gibt es kein `eval`, `exec` oder `compile`, ein Ausdruck führt also keinen Code aus (Attribute, Aufrufe,
  `__import__`, Lambda werden als Syntaxfehler abgelehnt). Er kann den Dienst aber lahmlegen: pint rechnet die Zahlen darin
  als Python-Ganzzahlen, `10**10**10 m` kehrt nie zurück (gemessen: hängt über 3 s, Abbruch per Alarm), ebenso eine Potenz
  einer Einheit mit Faktor (`(m*10)**999999999`). Deshalb lässt `units.check_expression` denselben Baum zuerst einmal mit
  beschränkter Arithmetik laufen (ein Einheitenname zählt dabei als 2, die Potenz ist die des Rechners, `functions.power`,
  Grenze `MAX_RESULT_BITS`); das lehnt es in Mikrosekunden ab. Ein Einheitenausdruck hat höchstens `MAX_UNIT_TEXT_CHARS`
  (200) Zeichen (pint brauchte für 5000 Zeichen eine halbe Sekunde zum Ablehnen). Daher sind Potenzen einer Einheit ab
  etwa `m**14000` ausgeschlossen. pints Syntaxfehler kommen zum Teil als `AssertionError` oder `tokenize.TokenError`; diese
  fängt nur `check_expression` und macht daraus einen `ValueError`.

## Beschreibungen

Die Beschreibungen und Parameter für das Modell stehen in `prompts/tools/` (`calculate.txt`,
`calculate.params.json`, `calculate_date.txt`, `calculate_date.params.json`, `convert_units.txt`, `convert_units.params.json`), nicht im Code. Anleitungs-Fragmente
unter `prompts/<de|en>/` hat das Plugin nicht.

## Konfiguration

Keine Einstellungen, keine API-Keys — das Plugin ist immer verfügbar. Einzige Abhängigkeit: `pint` (`requirements.txt` im Plugin-Ordner, nur für `convert_units`). Die Konstanten in
`config.py` (Größengrenze, Dezimalstellen, signifikante Stellen, Wochentagsnamen, Länge eines Einheitenausdrucks) sind Code, keine Einstellungen.
