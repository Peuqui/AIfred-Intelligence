"""``convert_units``: unit conversion with pint.

pint parses a unit expression with its own tokenizer and evaluator (``pint/pint_eval.py``: ``build_eval_tree`` and
``EvalTreeNode.evaluate`` call only the operators of ``_BINARY_OPERATOR_MAP``; ``pint/util.py``
``ParserHelper.eval_token`` turns a number into ``int``/``float`` and a name into a registry lookup). There is no
``eval``, ``exec`` or ``compile`` on that path, so a unit expression cannot run code. It can stall the service though:
the numbers in it are computed as Python integers, and ``10**10**10 m`` never returns. ``check_expression`` runs the
same tree once with bounded arithmetic before pint sees the text.
"""

from __future__ import annotations

import math
import operator
import tokenize
from collections.abc import Callable, Iterable
from fractions import Fraction
from functools import cache
from typing import Any

from pint import DimensionalityError, PintError, Quantity, UnitRegistry
from pint.pint_eval import build_eval_tree, tokenizer
from pint.util import UnitsContainer, string_preprocessor

from .config import MAX_UNIT_TEXT_CHARS, SIGNIFICANT_DIGITS
from .functions import Value, power

# What a conversion can raise: pint's own errors (PintError: undefined unit, offset-unit misuse, DefinitionSyntaxError
# is a ValueError too), ValueError (a bad number or text) and ArithmeticError (division by zero, overflow).
UNIT_ERRORS = (PintError, ValueError, ArithmeticError)

# In the dry run a unit name stands for this number. Anything above 1 makes a power of a unit (``(m*10)**n``) as
# expensive as pint's own scale arithmetic would be; 1 would hide it.
_UNIT_STAND_IN = 2

_DRY_RUN_BINARY: dict[str, Callable[[Value, Value], Value]] = {
    "**": power,  # bounded like the calculator's: a huge power is refused from its operands
    "*": operator.mul,
    "": operator.mul,  # implicit multiplication: "kg m"
    "/": operator.truediv,
    "+": operator.add,
    "-": operator.sub,
    "%": operator.mod,
    "//": operator.floordiv,
}


def _dry_run_token(token: tokenize.TokenInfo) -> Value:
    if token.type == tokenize.NUMBER:
        try:
            return int(token.string)
        except ValueError:
            return float(token.string)
    if token.type == tokenize.NAME:
        return _UNIT_STAND_IN
    raise ValueError(f"unexpected '{token.string}' in a unit expression")


def check_expression(text: str) -> None:
    """Refuse a unit expression that is empty, that pint cannot parse, or whose numbers pint would compute for ever.

    Raises:
        ValueError: empty, a syntax error, or a power too large (the calculator's limit, ``config.MAX_RESULT_BITS``).
        ArithmeticError: division by zero.
    """
    if not text.strip():
        raise ValueError("a unit is missing")
    if len(text) > MAX_UNIT_TEXT_CHARS:
        raise ValueError(f"a unit expression has at most {MAX_UNIT_TEXT_CHARS} characters")
    try:
        tree = build_eval_tree(tokenizer(string_preprocessor(text)))
        tree.evaluate(_dry_run_token, _DRY_RUN_BINARY)
    # pint reports some syntax errors with assert (pint_eval.py, EvalTreeNode.evaluate) and the tokenizer's own
    # TokenError (an unclosed parenthesis); neither is one of its PintErrors.
    except (AssertionError, tokenize.TokenError) as e:
        raise ValueError(f"'{text}' is not a unit expression") from e


@cache
def registry() -> UnitRegistry:
    """The one registry of the process: building it takes about 0.13 s. ``cache_folder=None``: pint's disk cache
    (flexcache) stays off, nothing is written to ~/.cache.

    ``non_int_type=Fraction``: pint then converts exactly. With floats the factors leave noise (0 degC is
    31.999999999999993 degF, 1 in**3 is 16.387063999999995 ml), which a rounding to 15 digits cannot always remove.
    The price: pint cannot print a unit with an exponent (its format fails on a Fraction), so ``unit_name`` and
    ``_dimension`` write the names themselves.
    """
    return UnitRegistry(cache_folder=None, non_int_type=Fraction)


# The exponents come from pint typed as any number (``Any``): they are Fractions, since the registry computes with them.
def _term(name: str, exponent: Any) -> str:
    if exponent == 1:
        return name
    return f"{name} ** {int(exponent) if exponent == int(exponent) else float(exponent)}"


def _product(items: Iterable[tuple[str, Any]]) -> str:
    """``a ** 2 * b / c`` the way pint writes a unit: the positive exponents, then the negative ones after a slash."""
    positive = [_term(name, exponent) for name, exponent in items if exponent > 0]
    negative = [_term(name, -exponent) for name, exponent in items if exponent < 0]
    text = " * ".join(positive) or "1"
    return f"{text} / {' / '.join(negative)}" if negative else text


def unit_name(quantity: Quantity) -> str:
    """The unit of a quantity by its full pint names: ``inch ** 3``, ``kilometer / hour``, ``degree_Fahrenheit``."""
    return _product(list(quantity.unit_items()))


def _dimension(dimensionality: UnitsContainer | str) -> str:
    """``length ** 3 / time`` (pint's ``[length] ** 3 / [time]`` without brackets); a plain number has none."""
    if isinstance(dimensionality, str):
        return dimensionality
    if not dimensionality:
        return "dimensionless"
    return _product([(name.strip("[]"), exponent) for name, exponent in dimensionality.items()])


def _quantity(unit_registry: UnitRegistry, value: float, unit: str) -> Quantity:
    # Quantity(value, unit), not value * unit: only that keeps an offset unit (degF) an absolute temperature.
    check_expression(unit)
    # The shortest text of the float (repr), as the model wrote it: 0.1 is 1/10, not the double nearest to it.
    return unit_registry.Quantity(Fraction(repr(value)), unit)


def _significant(number: Fraction | float) -> int | float:
    """The number with ``SIGNIFICANT_DIGITS`` digits; a whole one as ``int``."""
    try:
        as_float = float(number)
    except OverflowError as e:  # a Fraction too large for a float: "integer division result too large for a float"
        raise ArithmeticError("result too large") from e
    if not math.isfinite(as_float):
        raise ArithmeticError("result is not a finite number")
    rounded = float(f"{as_float:.{SIGNIFICANT_DIGITS}g}")
    return int(rounded) if rounded.is_integer() else rounded


def convert(value: float, from_unit: str, to_unit: str) -> dict[str, Any]:
    """``value`` of ``from_unit`` in ``to_unit``, with the unit names as pint understood them.

    Raises:
        ValueError: not a finite number, an empty or malformed unit, a power too large, ``DefinitionSyntaxError``.
        pint.PintError: an unknown unit, incompatible dimensions (turned into a ValueError naming both), misuse of a
            temperature (``degC / s``).
        ArithmeticError: division by zero, overflow.
    """
    # A bool, a string or a missing number is the model's input, not a wrong argument type.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("value must be a number")  # noqa: TRY004
    if not math.isfinite(value):
        raise ValueError("value must be a finite number")
    source = _quantity(registry(), value, from_unit)
    check_expression(to_unit)
    try:
        target = source.to(to_unit)
    except DimensionalityError as e:
        raise ValueError(
            f"incompatible dimensions {_dimension(e.dim1)} → {_dimension(e.dim2)} ('{from_unit}' → '{to_unit}')"
        ) from e
    return {
        "value": value,
        "from_unit": unit_name(source),
        "to_unit": unit_name(target),
        "result": _significant(target.magnitude),
    }
