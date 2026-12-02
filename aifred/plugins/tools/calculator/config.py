"""Calculator configuration (plugin-local)."""

# Largest result (in bits) a calculation may produce: for each single result and, estimated from the operands
# BEFORE computing, for powers, factorial, comb and perm. It protects the service (a typed 9**9**9 would otherwise
# keep a worker busy for minutes and eat the memory), it is not a caution for the user. The value follows from
# Python's own limit of 4300 digits for turning an integer into text (sys.get_int_max_str_digits, default): 14000
# bits are at most 4214 digits, so every result that passes can still be written out in full. 2**4096, 1000! and
# comb(14000, 7000) lie below it and take microseconds.
MAX_RESULT_BITS = 14_000

# Decimal places a number may be written with (the exponent of 1.5e-300) or rounded to (round(x, n)). Both build
# a power of ten exactly; the float range ends at 308, so a model that types more means a typo, and an exponent
# of 10**9 would hang the worker.
MAX_DECIMAL_DIGITS = 1000

# Significant digits of a float result and of the approximation shown next to an exact fraction. 15 are what a
# double carries reliably.
SIGNIFICANT_DIGITS = 15

# English weekday names of calculate_date, Monday first (datetime.weekday()). Not strftime("%A"): that follows the
# locale of the process.
WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# Longest unit expression convert_units takes. Real ones are a few characters ("kg*m/s**2"); pint needs about half a
# second to reject a 5000-character one, which is no use to anyone.
MAX_UNIT_TEXT_CHARS = 200
