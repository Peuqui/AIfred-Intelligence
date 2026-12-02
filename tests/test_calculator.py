"""The calculator plugin: ``calculate`` (exact numbers, allow-listed functions, protection of the service) and
``calculate_date`` (calendar arithmetic)."""

from __future__ import annotations

import asyncio
import json
import math
from datetime import date
from fractions import Fraction

import pytest

from aifred.lib.plugin_base import PluginContext
from aifred.lib.security import TIER_ADMIN
from aifred.plugins.tools.calculator import plugin
from aifred.plugins.tools.calculator.config import MAX_RESULT_BITS
from aifred.plugins.tools.calculator.functions import CONSTANTS, FUNCTIONS

CTX = PluginContext(agent_id="aifred", lang="de", session_id="a" * 32, max_tier=TIER_ADMIN, source="browser", trust="owner")
TOOLS = {tool.name: tool for tool in plugin.get_tools(CTX)}


def calculate(expression: str) -> str:
    answer: str = asyncio.run(TOOLS["calculate"].executor(expression=expression))
    return answer


def result_of(expression: str) -> str:
    """The text right of ``expression = `` (the answer is exactly that or an error)."""
    answer = calculate(expression)
    prefix = f"{expression} = "
    assert answer.startswith(prefix), answer
    return answer[len(prefix):]


def error_of(expression: str) -> str:
    answer = calculate(expression)
    assert list(json.loads(answer)) == ["error"], answer
    return str(json.loads(answer)["error"])


def calculate_date(**arguments: object) -> dict[str, object]:
    answer: dict[str, object] = json.loads(asyncio.run(TOOLS["calculate_date"].executor(**arguments)))
    return answer


# --- exact numbers (the old code turned every constant into a float) ---

def test_a_whole_number_is_not_rounded_through_a_float() -> None:
    """The old evaluator answered 18446744073709551616 (float(2**64) + 1 is 2**64 again)."""
    assert result_of("2**64 + 1") == "18446744073709551617"
    assert result_of("12345678901234567890 * 98765432109876543210") == str(12345678901234567890 * 98765432109876543210)


def test_decimals_are_exact_and_a_decimal_result_is_shown_as_the_decimal() -> None:
    """0.1 + 0.2 is 3/10: the answer is "0.3" (an exact decimal needs no fraction next to it; the old code: 0.3 only by
    the grace of its 10 digit format, 0.30000000000000004 as a float)."""
    assert result_of("0.1 + 0.2") == "0.3"
    assert result_of("4832 * 0.17") == "821.44"
    assert result_of("1.1 * 1.1") == "1.21"
    assert result_of("0.1 * 3") == "0.3"
    assert result_of("0.1 + 0.2 - 0.3") == "0"  # the old code: 5.55111512312578e-17


def test_a_division_that_is_no_finite_decimal_is_the_fraction_and_its_approximation() -> None:
    assert result_of("1/3") == "1/3 ≈ 0.333333333333333"
    assert result_of("(100 - 15) / 3") == "85/3 ≈ 28.3333333333333"
    assert result_of("-1/3") == "-1/3 ≈ -0.333333333333333"
    assert result_of("1/3 + 1/6") == "0.5"
    assert result_of("1/3 * 3") == "1"


def test_a_float_has_15_significant_digits_and_a_whole_float_no_decimal_point() -> None:
    assert result_of("sqrt(2)") == "1.4142135623731"
    assert result_of("pi * 2") == "6.28318530717959"
    assert result_of("sin(pi)") == "1.22464679914735e-16"
    assert result_of("sqrt(16) * pi / pi") == "4"
    assert result_of("exp(0)") == "1"


def test_powers_are_exact_for_whole_exponents_and_float_otherwise() -> None:
    assert result_of("2**100") == str(2**100)
    assert result_of("2**-3") == "0.125"
    assert result_of("(2/3)**3") == "8/27 ≈ 0.296296296296296"
    assert result_of("(-2)**3") == "-8"
    assert result_of("4**0.5") == "2"
    assert result_of("2**0.5") == "1.4142135623731"
    assert result_of("100 * 1.19**5") == "238.63536599"


def test_division_floor_division_and_modulo() -> None:
    assert result_of("7 // 2") == "3"
    assert result_of("-7 // 2") == "-4"
    assert result_of("7.5 // 2") == "3"
    assert result_of("-7 % 3") == "2"
    assert result_of("5.5 % 2") == "1.5"
    assert result_of("(1/4) % (1/8)") == "0"
    assert result_of("1/4 % 1/8") == "0.03125"  # ((1/4) % 1) / 8, as in Python


def test_the_number_notations_of_python_are_read_by_their_text() -> None:
    assert result_of("1e3") == "1000"
    assert result_of("1.5e-3") == "0.0015"
    assert result_of("1_000.5") == "1000.5"
    assert result_of("5. + .5") == "5.5"
    assert result_of("0x10") == "16"
    assert result_of("1e500 / 1e499") == "10"


# --- functions and constants ---

# The allow-list, each entry once with a result worked out by hand.
EVERY_FUNCTION = {
    "sqrt(9/4)": "1.5", "sqrt(2)": "1.4142135623731", "isqrt(17)": "4", "cbrt(27)": "3", "exp(1)": "2.71828182845905",
    "log(e)": "1", "log(8, 2)": "3", "log10(1000)": "3", "log2(1024)": "10",
    "sin(radians(30))": "0.5", "cos(0)": "1", "tan(0)": "0", "asin(1)": "1.5707963267949", "acos(1)": "0",
    "atan(1)": "0.785398163397448", "atan2(1, 1)": "0.785398163397448", "sinh(0)": "0", "cosh(0)": "1", "tanh(0)": "0",
    "degrees(pi)": "180", "radians(180)": "3.14159265358979", "hypot(3, 4)": "5", "floor(-7/2)": "-4", "ceil(7/2)": "4",
    "factorial(10)": "3628800", "comb(5, 2)": "10", "perm(5, 2)": "20", "perm(5)": "120", "gcd(12, 18)": "6",
    "lcm(4, 6)": "12", "abs(-5/2)": "2.5", "round(2.5)": "2", "round(1234.5678, 2)": "1234.57", "round(1234.5678, -2)": "1200",
    "min(3, 1.5, 2)": "1.5", "max(3, 1.5, 2)": "3", "sum(1, 2, 3)": "6",
    "mean([2, 4, 4, 4, 5, 5, 7, 9])": "5", "median([1, 3, 2, 4])": "2.5", "mode([1, 2, 2, 3])": "2",
    "pstdev([2, 4, 4, 4, 5, 5, 7, 9])": "2", "stdev([1, 2, 3, 4])": "1.29099444873581",
    "pvariance([2, 4, 4, 4, 5, 5, 7, 9])": "4", "variance([1, 2, 3, 4])": "5/3 ≈ 1.66666666666667",
    "pi": "3.14159265358979", "e": "2.71828182845905", "tau": "6.28318530717959",
}


@pytest.mark.parametrize(("expression", "expected"), EVERY_FUNCTION.items())
def test_every_allowed_function_and_constant(expression: str, expected: str) -> None:
    assert result_of(expression) == expected


def test_the_examples_above_cover_every_function_and_constant_of_the_allow_list() -> None:
    called = {name for name in FUNCTIONS if any(f"{name}(" in expression for expression in EVERY_FUNCTION)}
    named = {name for name in CONSTANTS if name in EVERY_FUNCTION}
    assert called == set(FUNCTIONS)
    assert named == set(CONSTANTS)


def test_statistics_take_a_list_or_values_and_stay_exact() -> None:
    assert result_of("mean([1, 2])") == "1.5"
    assert result_of("mean(1, 2, 4)") == "7/3 ≈ 2.33333333333333"
    assert result_of("mean([1/3, 2/3])") == "0.5"
    assert result_of("mean([0.1, 0.2, 0.3])") == "0.2"
    assert result_of("sum([0.1, 0.2])") == "0.3"
    assert result_of("max([1, 5, 3]) - min([1, 5, 3])") == "4"
    assert float(result_of("mean([1, 2.5, pi])")) == pytest.approx((1 + 2.5 + math.pi) / 3)


def test_sqrt_is_exact_only_for_squares() -> None:
    assert result_of("sqrt(1/4)") == "0.5"
    assert result_of("sqrt(10**20)") == "10000000000"
    assert float(result_of("sqrt(8)")) == pytest.approx(math.sqrt(8))
    assert result_of("sqrt(2)**2") == "2"  # float 2.0000000000000004, shown with 15 digits


def test_logarithm_of_a_number_beyond_the_float_range() -> None:
    assert result_of("log10(2**5000)") == "1505.14997831991"


# --- what is refused ---

@pytest.mark.parametrize("expression", [
    "__import__('os')", "__import__('os').system('true')", "open('x')", "eval('1')", "exec('1')",
    "math.pi", "().__class__", "(1).real", "pi.real", "sqrt.__call__(4)",
    "foo + 1", "x", "__builtins__",
    "max(1, key=2)", "round(1.5, ndigits=0)", "sqrt(x=4)",
    "(lambda: 1)()", "(lambda x: x)(1)",
    "[x for x in [1]]", "{x for x in [1]}", "sum(x for x in [1])",
    "[1, 2]", "1 + [1]", "[1, 2][0]", "sum([[1], [2]])", "max([1, 2], [3])", "sqrt([4])", "(1, 2)", "{1: 2}",
    "True + 1", "None", "'a'", "'a' * 3", "b'a'", "1j", "...",
    "1 < 2", "1 and 2", "not 1", "1 if 1 else 2", "1 << 3", "~1", "1 & 1", "2 @ 3",
    "sqrt(*[4])", "f'{1}'", "x := 1", "1; 2", "import os", "",
    "sqrt()", "sqrt(1, 2)", "log(1, 2, 3)", "atan2(1)", "factorial(1.5)", "gcd(1.5, 2)", "round(1, 0.5)", "mean()",
    "mean([])", "stdev([1])", "mode([])", "max([])", "min()",
    "sqrt(-1)", "log(0)", "acos(2)", "factorial(-1)", "comb(5, -1)", "isqrt(-4)",
    "1/0", "1 // 0", "1 % 0", "0**-1", "0.5/0", "1/(1-1)", "(-8)**(1/3)",
    "exp(1000)", "pi**1000", "pi * 10**308 * 10**5", "tan(10**400)",
])
def test_what_is_not_on_the_allow_list_or_cannot_be_computed_is_a_json_error(expression: str) -> None:
    assert error_of(expression)


def test_an_error_names_the_reason() -> None:
    assert "Unknown function: __import__" in error_of("__import__('os')")
    assert "Unknown name: foo" in error_of("foo + 1")
    assert "keyword" in error_of("max(1, key=2)")
    assert "list is only allowed" in error_of("[1, 2]")
    assert "Unsupported constant: True" in error_of("True + 1")
    assert "division by zero" in error_of("1/0")
    assert "1 arguments" in error_of("sqrt(1, 2)") or "got 2 arguments" in error_of("sqrt(1, 2)")
    assert "too large" in error_of("2**14000")


@pytest.mark.parametrize("expression", [
    "9**9**9", "2**14000", "10**5000", "7**100000", "(1/3)**100000", "2**-14000", "(1/2)**(10**300)", "1.0000001**100000",
    "99999**99999", "2**(10**400)", "10**10**10",
    "factorial(1600)", "factorial(10**9)", "factorial(10**400)", "perm(1600)", "perm(10**9, 10**8)", "perm(10**400, 10**399)",
    "comb(10**9, 5*10**8)", "comb(30000, 15000)", "comb(10**400, 10**399)",
    "(2**13999) * (2**13999)", "10**4000 * 10**4000", "lcm(2**6000, 2**6000 - 1, 2**6000 - 3)", "10**4200 * 10**20",
    "1e999 ** 5", "1e999 * 1e999 * 1e999 * 1e999 * 1e999",
    "1e-999999999", "1e999999999", "round(1/3, 10**9)", "round(1, 10**9)",
    "9" * 5000, "(" * 500 + "1" + ")" * 500, "1+" * 5000 + "1",
])
def test_a_calculation_that_would_stall_the_service_is_refused_at_once(expression: str) -> None:
    """No clock needed: a power of 10**10**10 would not return; it is rejected from its operands before any computing."""
    assert error_of(expression)


def test_what_is_big_but_legitimate_goes_through() -> None:
    assert result_of("2**4096") == str(2**4096)
    assert result_of("2**13999") == str(2**13999)
    assert result_of("10**4000") == str(10**4000)
    assert result_of("factorial(1000)") == str(math.factorial(1000))
    assert result_of("factorial(1500)") == str(math.factorial(1500))
    assert result_of("comb(14000, 7000)") == str(math.comb(14000, 7000))
    assert result_of("comb(10**300, 2)") == str(math.comb(10**300, 2))
    assert result_of("perm(1000, 1000)") == str(math.factorial(1000))
    assert result_of("(1/3)**100").startswith(f"{Fraction(1, 3)**100} ≈ ")
    assert result_of("1.5**1000").startswith(f"{Fraction(3, 2)**1000} ≈ ")


def test_the_limit_is_the_size_python_can_still_write_out() -> None:
    """MAX_RESULT_BITS is chosen below sys.get_int_max_str_digits() (4300 digits): every accepted result is printable."""
    assert math.ceil(MAX_RESULT_BITS * math.log10(2)) <= 4300


# --- the plugin ---

def test_the_plugin_offers_its_tools_as_read_only_and_checking_work() -> None:
    assert list(TOOLS) == ["calculate", "calculate_date", "convert_units"]
    for tool in TOOLS.values():
        assert tool.tier == 0
        assert tool.checks_work
    operation = TOOLS["calculate_date"].parameters["properties"]["operation"]
    assert operation["enum"] == ["info", "difference", "add"]
    assert TOOLS["calculate_date"].parameters["required"] == ["operation", "date"]


def test_the_status_line_of_each_tool() -> None:
    assert plugin.get_ui_status("calculate", {"expression": "1+1"}, "de") == "🔢 1+1"
    assert plugin.get_ui_status("calculate_date", {"operation": "difference", "date": "today", "other_date": "2027-01-01"}, "de") \
        == "📅 difference today 2027-01-01"
    assert plugin.get_ui_status("calculate_date", {"operation": "info", "date": "2026-12-24"}, "de") == "📅 info 2026-12-24"
    assert plugin.get_ui_status("other", {}, "de") == ""


# --- calculate_date ---

def test_info_of_a_date() -> None:
    assert calculate_date(operation="info", date="2026-12-24") == {
        "date": "2026-12-24", "weekday": "Thursday", "iso_weekday": 4, "iso_week": 52, "iso_year": 2026,
        "day_of_year": 358, "days_in_month": 31, "is_leap_year": False,
    }


def test_info_at_the_turn_of_the_year_and_in_a_leap_year() -> None:
    new_year = calculate_date(operation="info", date="2027-01-01")
    assert (new_year["weekday"], new_year["iso_week"], new_year["iso_year"]) == ("Friday", 53, 2026)
    leap = calculate_date(operation="info", date="2028-02-10")
    assert (leap["is_leap_year"], leap["days_in_month"]) == (True, 29)
    assert calculate_date(operation="info", date="2100-02-10")["is_leap_year"] is False
    assert calculate_date(operation="info", date="2000-02-10")["is_leap_year"] is True


def test_today_is_the_local_date_of_the_server() -> None:
    before = date.today().isoformat()
    result = calculate_date(operation="info", date="today")
    after = date.today().isoformat()
    assert result["date"] in {before, after}
    assert calculate_date(operation="info", date=" TODAY ")["date"] in {before, after, date.today().isoformat()}


def test_difference_is_signed_in_days_and_a_calendar_distance_in_years_months_days() -> None:
    forward = calculate_date(operation="difference", date="2026-12-24", other_date="2027-03-01")
    assert forward == {
        "date": "2026-12-24", "other_date": "2027-03-01", "days": 67, "weeks": 9, "remaining_days": 4,
        "calendar_distance": {"years": 0, "months": 2, "days": 5},
    }
    backward = calculate_date(operation="difference", date="2027-03-01", other_date="2026-12-24")
    assert (backward["days"], backward["weeks"], backward["remaining_days"]) == (-67, -9, -4)
    assert backward["calendar_distance"] == forward["calendar_distance"]  # the distance has no sign, `days` has
    same = calculate_date(operation="difference", date="2026-12-24", other_date="2026-12-24")
    assert (same["days"], same["calendar_distance"]) == (0, {"years": 0, "months": 0, "days": 0})


def test_calendar_distance_over_years_and_short_months() -> None:
    long = calculate_date(operation="difference", date="1990-05-17", other_date="2026-12-02")
    assert long["calendar_distance"] == {"years": 36, "months": 6, "days": 15}
    assert long["days"] == (date(2026, 12, 2) - date(1990, 5, 17)).days
    # 31 January to 1 March: one month to the 28th (the end of February), then one day
    short = calculate_date(operation="difference", date="2026-01-31", other_date="2026-03-01")
    assert short["calendar_distance"] == {"years": 0, "months": 1, "days": 1}
    assert calculate_date(operation="difference", date="2026-01-31", other_date="2026-02-28")["calendar_distance"] == {
        "years": 0, "months": 0, "days": 28}


def test_difference_across_a_leap_day() -> None:
    assert calculate_date(operation="difference", date="2028-02-28", other_date="2028-03-01")["days"] == 2
    assert calculate_date(operation="difference", date="2027-02-28", other_date="2027-03-01")["days"] == 1
    assert calculate_date(operation="difference", date="2026-12-24", other_date="2027-12-24")["days"] == 365
    assert calculate_date(operation="difference", date="2027-12-24", other_date="2028-12-24")["days"] == 366


def test_add_days_and_weeks() -> None:
    result = calculate_date(operation="add", date="2026-12-24", days=10, weeks=1)
    assert result["start_date"] == "2026-12-24"
    assert result["result_date"] == "2027-01-10"
    assert (result["weekday"], result["clamped"]) == ("Sunday", False)
    assert calculate_date(operation="add", date="2026-03-01", days=-1)["result_date"] == "2026-02-28"


def test_add_a_month_to_the_end_of_a_month_cuts_to_its_last_day_and_says_so() -> None:
    result = calculate_date(operation="add", date="2026-01-31", months=1)
    assert result["result_date"] == "2026-02-28"
    assert result["clamped"] is True
    assert (result["weekday"], result["days_in_month"], result["day_of_year"]) == ("Saturday", 28, 59)
    assert calculate_date(operation="add", date="2026-01-30", months=1)["clamped"] is True
    assert calculate_date(operation="add", date="2026-01-28", months=1)["clamped"] is False


def test_add_in_a_leap_year() -> None:
    assert calculate_date(operation="add", date="2028-01-31", months=1)["result_date"] == "2028-02-29"
    leap_day = calculate_date(operation="add", date="2028-02-29", years=1)
    assert (leap_day["result_date"], leap_day["clamped"]) == ("2029-02-28", True)
    assert calculate_date(operation="add", date="2028-02-29", years=4)["result_date"] == "2032-02-29"
    assert calculate_date(operation="add", date="2026-12-24", days=366)["result_date"] == "2027-12-25"


def test_add_months_and_years_first_then_days_and_negative_values_go_back() -> None:
    mixed = calculate_date(operation="add", date="2026-01-31", months=1, days=1)
    assert mixed["result_date"] == "2026-03-01"  # 28 February, then one day (not 1 March + 1 month)
    assert calculate_date(operation="add", date="2026-03-15", months=-3)["result_date"] == "2025-12-15"
    assert calculate_date(operation="add", date="2026-03-15", months=14, years=-1)["result_date"] == "2026-05-15"
    assert calculate_date(operation="add", date="2026-03-15", months=-15)["result_date"] == "2024-12-15"


@pytest.mark.parametrize("arguments", [
    {"operation": "info", "date": "2026-02-30"},
    {"operation": "info", "date": "tomorrow"},
    {"operation": "info", "date": "24.12.2026"},
    {"operation": "info", "date": ""},
    {"operation": "difference", "date": "2026-12-24"},
    {"operation": "difference", "date": "2026-12-24", "other_date": "2026-13-01"},
    {"operation": "weekday", "date": "2026-12-24"},
    {"operation": "add", "date": "9999-12-31", "days": 1},
    {"operation": "add", "date": "0001-01-01", "days": -1},
    {"operation": "add", "date": "2026-12-24", "years": 10000},
    {"operation": "add", "date": "2026-12-24", "years": -3000},
    {"operation": "add", "date": "2026-12-24", "days": 10**12},
    {"operation": "add", "date": "2026-12-24", "days": 10**30},
])
def test_an_invalid_date_or_operation_or_range_is_a_json_error(arguments: dict[str, object]) -> None:
    result = calculate_date(**arguments)
    assert list(result) == ["error"]
