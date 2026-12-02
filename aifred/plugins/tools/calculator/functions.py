"""The functions and constants the calculator allows: the allow-list of ``calculate``.

An expression can call only what stands in ``FUNCTIONS`` and name only what stands in ``CONSTANTS``; nothing else is
reachable from it. Numbers are exact where they can be (``int``, ``Fraction``); a function that is irrational in
general (sin, log, sqrt of a non-square …) and the constants return a ``float``.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction

from .config import MAX_DECIMAL_DIGITS, MAX_RESULT_BITS

Value = int | Fraction | float
Exact = int | Fraction

CONSTANTS: dict[str, float] = {"pi": math.pi, "e": math.e, "tau": math.tau}


def normalize(value: Value) -> Value:
    """A fraction with denominator 1 is a whole number."""
    if isinstance(value, Fraction) and value.denominator == 1:
        return value.numerator
    return value


def bit_length(value: Exact) -> int:
    """Bits of an exact number; a fraction counts its larger part."""
    if isinstance(value, Fraction):
        return max(value.numerator.bit_length(), value.denominator.bit_length())
    return value.bit_length()


def require_size(bits: float) -> None:
    """Refuse a result that would be larger than ``MAX_RESULT_BITS`` (estimated from the operands, before computing)."""
    if bits > MAX_RESULT_BITS:
        raise ValueError(f"result too large (more than {MAX_RESULT_BITS} bits)")


def check_result(value: Value) -> Value:
    """A result that is a number the service can hold and write out: not too large, finite."""
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ArithmeticError("result is not a finite number")
    else:
        require_size(bit_length(value))
    return value


def power(base: Value, exponent: Value) -> Value:
    """``base ** exponent``: exact for exact numbers and a whole exponent (a negative one gives a fraction), else float."""
    if isinstance(exponent, int) and not isinstance(base, float):
        fraction = Fraction(base)
        if fraction == 0 and exponent < 0:
            raise ZeroDivisionError("division by zero")  # Fraction's own message is "Fraction(1, 0)"
        if fraction not in (0, 1, -1):  # these stay as small as they are, whatever the exponent
            # Each factor of at least 2 adds a bit, so a larger exponent is out at once (and the float product
            # below cannot overflow); then the size the power will have.
            require_size(abs(exponent))
            require_size(math.log2(max(abs(fraction.numerator), fraction.denominator)) * abs(exponent))
        return normalize(fraction ** exponent)
    base_float, exponent_float = float(base), float(exponent)
    if base_float < 0 and not exponent_float.is_integer():
        raise ValueError("a negative number to a fractional power is not a real number")
    try:
        result: float = base_float ** exponent_float  # typeshed: Any (a complex result is excluded above)
        return result
    except OverflowError as e:  # its own message is "(34, 'Numerical result out of range')"
        raise OverflowError("result too large") from e


@dataclass(frozen=True)
class Function:
    """One allowed function: its arity and how it takes its arguments.

    ``aggregate``: a single list ``[1, 2, 3]`` stands for all its elements (``mean([1, 2, 3])``, ``max(1, 2, 3)`` too).
    ``whole_numbers``: every argument must be a whole number.
    """

    run: Callable[..., Value]
    min_args: int
    max_args: int | None
    aggregate: bool = False
    whole_numbers: bool = False


def _real(value: Value) -> int | float:
    """The argument of a ``math`` function: it takes ints as they are (log of a 5000-bit number works), not fractions."""
    return float(value) if isinstance(value, Fraction) else value


def _math_function(function: Callable[..., float]) -> Callable[..., Value]:
    return lambda *args: function(*(_real(arg) for arg in args))


def _sqrt(value: Value) -> Value:
    """Exact for a square (also a fraction of squares: 9/4 -> 3/2), else float."""
    if not isinstance(value, float) and value >= 0:
        fraction = Fraction(value)
        numerator, denominator = math.isqrt(fraction.numerator), math.isqrt(fraction.denominator)
        if numerator ** 2 == fraction.numerator and denominator ** 2 == fraction.denominator:
            return normalize(Fraction(numerator, denominator))
    return math.sqrt(_real(value))


def _round(value: Value, digits: Value | None = None) -> Value:
    if digits is None:
        return round(value)
    if not isinstance(digits, int):
        raise ValueError("round() needs a whole number of decimal places")  # noqa: TRY004 — the model's input
    if abs(digits) > MAX_DECIMAL_DIGITS:
        raise ValueError(f"round() takes at most {MAX_DECIMAL_DIGITS} decimal places")
    if isinstance(value, float):
        return round(value, digits)
    return normalize(round(Fraction(value), digits))


def _factorial(n: int) -> int:
    if n >= 0:
        require_size(n)  # n! has more than n bits from n = 4 on
        require_size(math.lgamma(n + 1) / math.log(2))
    return math.factorial(n)


def _perm(n: int, k: int | None = None) -> int:
    """n! for one argument, else n!/(n-k)!: k factors, each at most n."""
    if k is None:
        return _factorial(n)
    if 0 < k <= n:
        require_size(k)  # k factors of at least 2 (from the 4th on) have more than k bits
        require_size(k * math.log2(n))
    return math.perm(n, k)


def _comb(n: int, k: int) -> int:
    """At most 2**n, and for the smaller side ``m`` at most n**m; from m = 4 on it has more than m bits."""
    if 0 <= k <= n:
        m = min(k, n - k)
        if m > 0:
            require_size(m)
            require_size(min(n, m * math.log2(n)))
    return math.comb(n, k)


def _as_data(values: list[Value]) -> list[Fraction] | list[float]:
    """Data for ``statistics``: one float makes all floats, else all stay exact (the mean of 1, 2 is 3/2, not 1.5)."""
    if any(isinstance(value, float) for value in values):
        return [float(value) for value in values]
    return [Fraction(value) for value in values]


def _statistic(function: Callable[..., Value]) -> Callable[..., Value]:
    return lambda *values: normalize(function(_as_data(list(values))))


_MATH_FUNCTIONS_ONE_ARGUMENT = (
    "cbrt", "exp", "log10", "log2", "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh",
    "degrees", "radians",
)

# The allow-list: what an expression may call (a function name never reaches getattr or eval).
FUNCTIONS: dict[str, Function] = {
    **{name: Function(_math_function(getattr(math, name)), 1, 1) for name in _MATH_FUNCTIONS_ONE_ARGUMENT},
    "sqrt": Function(_sqrt, 1, 1),
    "isqrt": Function(math.isqrt, 1, 1, whole_numbers=True),
    "log": Function(_math_function(math.log), 1, 2),
    "atan2": Function(_math_function(math.atan2), 2, 2),
    "hypot": Function(_math_function(math.hypot), 1, None),
    "floor": Function(math.floor, 1, 1),
    "ceil": Function(math.ceil, 1, 1),
    "factorial": Function(_factorial, 1, 1, whole_numbers=True),
    "comb": Function(_comb, 2, 2, whole_numbers=True),
    "perm": Function(_perm, 1, 2, whole_numbers=True),
    "gcd": Function(math.gcd, 1, None, whole_numbers=True),
    "lcm": Function(math.lcm, 1, None, whole_numbers=True),
    "abs": Function(abs, 1, 1),
    "round": Function(_round, 1, 2),
    "min": Function(lambda *values: min(values), 1, None, aggregate=True),
    "max": Function(lambda *values: max(values), 1, None, aggregate=True),
    "sum": Function(lambda *values: sum(values), 1, None, aggregate=True),
    "mean": Function(_statistic(statistics.mean), 1, None, aggregate=True),
    "median": Function(_statistic(statistics.median), 1, None, aggregate=True),
    "mode": Function(_statistic(statistics.mode), 1, None, aggregate=True),
    "stdev": Function(_statistic(statistics.stdev), 1, None, aggregate=True),
    "pstdev": Function(_statistic(statistics.pstdev), 1, None, aggregate=True),
    "variance": Function(_statistic(statistics.variance), 1, None, aggregate=True),
    "pvariance": Function(_statistic(statistics.pvariance), 1, None, aggregate=True),
}
