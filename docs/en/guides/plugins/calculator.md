# Calculator Plugin

> **Deutsche Version:** [calculator.md](../../../de/guides/plugins/calculator.md)

**File:** `aifred/plugins/tools/calculator/`

Exact arithmetic and date arithmetic for agents without a Python sandbox; language models get long numbers and
dates wrong. The expression is parsed via Python's `ast` module and walked node by node against an allow-list — no
`eval()`, no `sympy.sympify`, no attribute access, no keyword arguments, no lambdas, no comprehensions. Only what
stands in `functions.py` (`FUNCTIONS`, `CONSTANTS`) can be called.

## Tools

| Tool | Description | Tier |
|------|------------|------|
| `calculate` | Evaluate a mathematical expression exactly | READONLY |
| `calculate_date` | Date arithmetic: weekday and calendar facts, distance between two dates, add days/weeks/months/years | READONLY |

Both carry `checks_work`: the recensio's reviewer (censor) keeps them.

### Parameters (`calculate`)

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `expression` | string | yes | Mathematical expression, e.g. `4832 * 0.17` or `mean([2, 4, 4, 4, 5, 5, 7, 9])` |

### Parameters (`calculate_date`)

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `operation` | string | yes | `info`, `difference` or `add` |
| `date` | string | yes | `YYYY-MM-DD` or `today` (the server's local date) |
| `other_date` | string | `difference` only | second date |
| `days`, `weeks`, `months`, `years` | integer | no | `add` only; whole numbers, negative too |

## `calculate`

**Operators:** `+ - * / // % **`, unary `+`/`-`, parentheses.

**Functions:** `sqrt`, `isqrt`, `cbrt`, `exp`, `log` (one or two arguments), `log10`, `log2`, `sin`, `cos`, `tan`,
`asin`, `acos`, `atan`, `atan2`, `sinh`, `cosh`, `tanh`, `degrees`, `radians`, `hypot`, `floor`, `ceil`,
`factorial`, `comb`, `perm`, `gcd`, `lcm`, `abs`, `round` (one or two arguments), `min`, `max`, `sum` and the
statistics `mean`, `median`, `mode`, `stdev`, `pstdev`, `variance`, `pvariance`. **Constants:** `pi`, `e`, `tau`.
Trigonometry works in radians (`sin(radians(30))`). A list `[1, 2, 3]` is allowed only as the argument of `min`,
`max`, `sum` and the statistics functions (they also take several values: `mean(1, 2, 4)`).

**Exact arithmetic:**

- Whole numbers stay `int`: `2**64 + 1` is `18446744073709551617`.
- A decimal literal is the fraction its source text says (`Fraction("0.1")`), not the nearest double:
  `0.1 + 0.2 - 0.3` is `0`. The text comes from `ast.get_source_segment`, because the value Python parsed is
  already rounded.
- `/` between exact numbers gives a fraction; `**` with a whole exponent stays exact (a negative one too).
- `sqrt` of an exact square (a fraction too, `sqrt(9/4)`) stays exact. Floating point enters only through an
  irrational function (`sin`, `log`, `sqrt` of a non-square …), a constant (`pi`) or a fractional exponent.
- Statistics compute over fractions: `mean([1, 2])` is `1.5`, `variance([1, 2, 3, 4])` is `5/3`.

**Output** (for the model: a point as decimal separator, no `format_number`): `<expression> = <result>`.

| Result | Output | Example |
|--------|--------|---------|
| whole number | all digits | `2**64 + 1 = 18446744073709551617` |
| fraction with a finite decimal expansion (at most 15 significant digits) | the decimal | `0.1 + 0.2 = 0.3`, `4832 * 0.17 = 821.44` |
| other fraction | fraction and approximation with 15 digits | `1/3 = 1/3 ≈ 0.333333333333333` |
| float | 15 significant digits (`.15g`), whole ones without `.0` | `sqrt(2) = 1.4142135623731` |

So `3/10` does not appear as `3/10 ≈ 0.3`: a "≈" next to an exact decimal would be wrong and would lengthen the most
common result (`4832 * 0.17`) for nothing.

**Protecting the service** (`config.py`; not a caution but so that an input like `9**9**9` does not block a
worker): a result may be at most `MAX_RESULT_BITS` (14,000 bits, about 4,200 decimal digits) large. This holds for
every intermediate result; for powers, `factorial`, `comb` and `perm` the size is estimated from the operands
beforehand and the computation is not even started. 14,000 bits are below Python's limit of 4,300 digits for
turning an integer into text, so every accepted result can be written out in full. `2**4096`, `1000!`, `1500!` and
`comb(14000, 7000)` pass (measured: under 5 ms), `10**4300` and `9**9**9` do not. A number may have at most
`MAX_DECIMAL_DIGITS` (1000) decimal places in its exponent (`1.5e-300`), and `round` at most that many places.

Errors (a disallowed expression, division by zero, a domain error, a result too large) come back as a JSON error
object `{"error": "Cannot evaluate '...': ..."}` instead of raising.

## `calculate_date`

Standard library only (`datetime`, `calendar`), proleptic Gregorian calendar, years 1 to 9999; no time of day, no
time zones, no holidays. The result is JSON:

- `info`: `date`, `weekday` (English name), `iso_weekday`, `iso_week`, `iso_year`, `day_of_year`,
  `days_in_month`, `is_leap_year`.
- `difference`: `days` (`other_date − date`, signed), `weeks` and `remaining_days` (same sign) and
  `calendar_distance` with `years`, `months`, `days` (unsigned, counted from the earlier to the later date: whole
  months from the earlier date, a month that is too short counts to its last day, then the remaining days).
- `add`: `start_date`, `result_date` and the fields of `info` for the result, plus `clamped`. Years and months are
  added first; if the target month lacks the day, it is cut to the month's last day and `clamped` is `true`
  (`2026-01-31` + 1 month = `2026-02-28`); then weeks and days follow.

`today` is the server's local date (`date.today()`). Invalid input (an impossible date, an unknown operation, a
missing `other_date`, a result outside the years 1 to 9999) comes back as a JSON error object.

## Descriptions

The descriptions and parameters for the model live in `prompts/tools/` (`calculate.txt`, `calculate.params.json`,
`calculate_date.txt`, `calculate_date.params.json`), not in the code. The plugin has no instruction fragments under
`prompts/<de|en>/`.

## Configuration

No settings, no dependencies, no API keys — the plugin is always available. The constants in `config.py` (size
limit, decimal places, significant digits, weekday names) are code, not settings.
