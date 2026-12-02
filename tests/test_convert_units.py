"""``convert_units`` of the calculator plugin: conversions with pint, the names it reports, the errors, and the
protection against unit expressions that run code or never return."""

from __future__ import annotations

import asyncio
import json
from fractions import Fraction
from pathlib import Path

import pytest

from aifred.lib.plugin_base import PluginContext
from aifred.lib.security import TIER_ADMIN
from aifred.plugins.tools.calculator import plugin
from aifred.plugins.tools.calculator.units import check_expression, registry

CTX = PluginContext(agent_id="aifred", lang="de", session_id="a" * 32, max_tier=TIER_ADMIN, source="browser", trust="owner")
TOOL = {tool.name: tool for tool in plugin.get_tools(CTX)}["convert_units"]


def run(value: object, from_unit: str, to_unit: str) -> dict[str, object]:
    answer: str = asyncio.run(TOOL.executor(value=value, from_unit=from_unit, to_unit=to_unit))
    parsed: dict[str, object] = json.loads(answer)
    return parsed


def converted(value: float, from_unit: str, to_unit: str) -> object:
    result = run(value, from_unit, to_unit)
    assert "error" not in result, result
    return result["result"]


def error_of(value: object, from_unit: str, to_unit: str) -> str:
    result = run(value, from_unit, to_unit)
    assert list(result) == ["error"], result
    return str(result["error"])


# --- conversions: the number has 15 significant digits, not pint's float noise ---

@pytest.mark.parametrize(("value", "from_unit", "to_unit", "expected"), [
    (1, "cubic_inch", "milliliter", 16.387064),                 # pint's floats: 16.387063999999995
    (350, "in**3", "liter", 5.7354724),
    (1, "gallon", "liter", 3.785411784),                         # US
    (1, "imperial_gallon", "liter", 4.54609),
    (1, "fluid_ounce", "milliliter", 29.5735295625),             # US, the volume
    (1, "imperial_fluid_ounce", "milliliter", 28.4130625),
    (1, "ounce", "gram", 28.349523125),                          # the weight
    (100, "degF", "degC", 37.7777777777778),
    (0, "degC", "degF", 32),                                     # pint's floats: 31.999999999999993
    (37.5, "degC", "degF", 99.5),
    (0, "degC", "kelvin", 273.15),
    (32, "psi", "bar", 2.20632233381388),
    (1, "foot_pound", "joule", 1.3558179483314),
    (60, "mile/hour", "km/hour", 96.56064),
    (1, "mph", "km/h", 1.609344),
    (1, "ton", "kilogram", 907.18474),                           # the short US ton
    (1, "long_ton", "kilogram", 1016.0469088),
    (1, "tonne", "kilogram", 1000),
    (2, "inches", "cm", 5.08),                                   # plurals
    (1000, "m", "km", 1),
    (0.1, "m", "cm", 10),                                        # 0.1 is 1/10, not the double nearest to it
    (1.5, "kg*m/s**2", "newton", 1.5),
    (1, "m**2", "cm**2", 10000),
    (10, "delta_degC", "delta_degF", 18),                        # a temperature difference
])
def test_conversion(value: float, from_unit: str, to_unit: str, expected: float) -> None:
    assert converted(value, from_unit, to_unit) == expected


def test_the_answer_names_the_units_as_pint_understood_them() -> None:
    """The ambiguous names are the main trap: the model must see what was calculated."""
    assert run(1, "gal", "l") == {"value": 1, "from_unit": "gallon", "to_unit": "liter", "result": 3.785411784}
    assert run(1, "imperial_gallon", "liter")["from_unit"] == "imperial_gallon"
    assert run(1, "oz", "g")["from_unit"] == "ounce"
    assert run(1, "floz", "ml")["from_unit"] == "fluid_ounce"
    assert run(1, "ton", "kg")["from_unit"] == "ton"
    assert run(1, "tonne", "kg")["from_unit"] == "metric_ton"
    assert run(100, "degF", "degC")["from_unit"] == "degree_Fahrenheit"
    assert run(100, "degF", "degC")["to_unit"] == "degree_Celsius"
    assert run(350, "in^3", "l")["from_unit"] == "inch ** 3"
    assert run(60, "mile per hour", "km/hour")["to_unit"] == "kilometer / hour"
    assert run(1, "kg m/s^2", "N")["from_unit"] == "kilogram * meter / second ** 2"
    assert run(1, "1/s", "Hz")["from_unit"] == "1 / second"
    assert run(1, "psi", "bar")["from_unit"] == "pound_force_per_square_inch"


def test_a_fraction_of_a_unit_and_a_big_or_small_number() -> None:
    assert converted(1, "m**0.5", "m**0.5") == 1
    assert converted(1e-9, "m", "nm") == 1
    assert converted(123456789.123456789, "m", "km") == 123456.789123457


# --- errors, each as JSON ---

def test_an_unknown_unit_is_an_error() -> None:
    assert "'foo' is not defined" in error_of(1, "foo", "m")
    assert "'bar2' is not defined" in error_of(1, "m", "bar2")


def test_incompatible_dimensions_name_both() -> None:
    message = error_of(1, "m", "kg")
    assert "length → mass" in message
    assert "length → length / time" in error_of(1, "m", "m/s")
    assert "length ** 3 → length" in error_of(1, "gallon", "m")
    assert "dimensionless" in error_of(1, "m", "percent")
    assert "temperature" in error_of(1, "degC", "m")


@pytest.mark.parametrize("unit", ["", " ", "\t"])
def test_an_empty_unit_is_an_error_not_a_dimensionless_number(unit: str) -> None:
    assert "unit is missing" in error_of(1, unit, "m")
    assert "unit is missing" in error_of(1, "m", unit)


@pytest.mark.parametrize("unit", ["m+", "(m", "m)", "m**", "**m", "m//", "2 m", "[length]", "m m)", "°°", "m / / s"])
def test_a_malformed_unit_expression_is_an_error(unit: str) -> None:
    assert error_of(1, unit, "m")
    assert error_of(1, "m", unit)


@pytest.mark.parametrize("value", ["350", None, True, [1], float("nan"), float("inf"), -float("inf")])
def test_a_value_that_is_no_finite_number_is_an_error(value: object) -> None:
    assert "value must be" in error_of(value, "m", "km")


def test_the_error_of_a_temperature_in_a_compound_unit_and_an_overflow() -> None:
    assert error_of(1e308, "km", "m")
    assert run(1, "degC / s", "K / s")["result"] == 1  # a rate of temperature is a difference (pint: default_as_delta)


# --- protection ---

def test_pints_parser_runs_no_code(tmp_path: Path) -> None:
    """The text of a unit goes through pint's tokenizer and evaluator only (see units.py): it names no attribute and calls
    nothing. A call that would leave a trace is refused and leaves none."""
    marker = tmp_path / "marker"
    for unit in (f"__import__('os').mkdir({str(marker)!r})", f"__import__('pathlib').Path({str(marker)!r}).touch()",
                 "().__class__", "m.__class__", "m.__dict__", "(lambda: 1)()", "m; import os", "__import__", "__builtins__",
                 "open('x')", "eval('1')", "exec('1')", "[x for x in [1]]", "m if 1 else m", "1 if 1 else 2"):
        assert error_of(1, unit, "m"), unit
        assert error_of(1, "m", unit), unit
    assert not marker.exists()


@pytest.mark.parametrize("unit", [
    "10**10**10 m", "10**10**10", "9**9**9 m", "(10)**(10)**(10)", "m**999999999", "m**-999999999", "m**(10**10)", "m**1e999",
    "(m*10)**999999999", "(m*10)**(10**9)", "((m*10)**1000)**1000", "2**100000 m", "m**100000", "m**(9**9**9)",
    "9" * 5000 + " m", "m" * 3000, "(" * 300 + "m" + ")" * 300, "m**" * 200 + "2", "m*" * 500 + "m", "m " * 150,
])
def test_a_unit_expression_that_would_stall_or_overflow_is_refused_at_once(unit: str) -> None:
    """The numbers of a unit expression are computed as Python integers: 10**10**10 never returns. check_expression runs the
    same tree first with the calculator's bounded power. No clock needed: the refusal comes from the operands."""
    assert error_of(1, unit, "m")
    assert error_of(1, "m", unit)


def test_a_power_of_a_unit_that_is_sensible_goes_through() -> None:
    for unit in ("m**2", "m^3", "kg*m**2/s**2", "m**-2", "(m/s)**2", "m**0.5", "cm**3 / (g * s**2)", "in**3", "ft**2", "1/s"):
        check_expression(unit)


def test_the_registry_is_built_once_and_without_a_disk_cache() -> None:
    assert registry() is registry()
    assert registry().cache_folder is None
    assert registry().non_int_type is Fraction


# --- the tool ---

def test_the_tool_is_read_only_checks_work_and_asks_for_a_number() -> None:
    assert TOOL.tier == 0
    assert TOOL.checks_work
    properties = TOOL.parameters["properties"]
    assert properties["value"]["type"] == "number"
    assert TOOL.parameters["required"] == ["value", "from_unit", "to_unit"]


def test_the_status_line() -> None:
    assert plugin.get_ui_status("convert_units", {"value": 350, "from_unit": "in**3", "to_unit": "liter"}, "de") == "📏 350 in**3 → liter"
