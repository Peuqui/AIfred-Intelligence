"""Calculator plugin — exact mathematical expressions (``calculate``), calendar arithmetic (``calculate_date``) and
unit conversion (``convert_units``)."""

import asyncio
import json
from dataclasses import dataclass
from typing import Any

from ....lib.function_calling import Tool
from ....lib.security import TIER_READONLY
from ....lib.plugin_base import PluginContext, load_tool_description, load_tool_parameters
from . import dates
from .expression import evaluate, format_value


def _convert_units(value: float, from_unit: str, to_unit: str) -> str:
    """The tool's answer for a unit conversion. pint is imported here, not at the top: calculate must not depend on
    it, and the import runs in the worker thread with the conversion."""
    from ....lib.logging_utils import log_message
    from .units import UNIT_ERRORS, convert

    log_message(f"📏 convert_units: {value} {from_unit} -> {to_unit}")
    try:
        result = convert(value, from_unit, to_unit)
    except UNIT_ERRORS as e:
        log_message(f"❌ convert_units failed: {e}")
        return json.dumps({"error": f"Cannot convert {value} '{from_unit}' to '{to_unit}': {e}"})
    return json.dumps(result, ensure_ascii=False)


@dataclass
class CalculatorPlugin:
    name: str = "calculator"

    def is_available(self) -> bool:
        return True

    def get_tools(self, ctx: PluginContext) -> list[Tool]:

        async def _execute(expression: str) -> str:
            """Evaluate a math expression exactly: the allow-list walk of ``expression.evaluate``."""
            from ....lib.logging_utils import log_message

            log_message(f"🔢 calculate: {expression}")
            try:
                result_str = format_value(evaluate(expression))
            # StatisticsError (an empty data set) is a ValueError.
            except (SyntaxError, ValueError, ArithmeticError, RecursionError) as e:
                log_message(f"❌ calculate failed: {e}")
                return json.dumps({"error": f"Cannot evaluate '{expression}': {e}"})
            log_message(f"✅ calculate: {expression} = {result_str}")
            return f"{expression} = {result_str}"

        async def _execute_date(
            operation: str,
            date: str,
            other_date: str = "",
            days: int = 0,
            weeks: int = 0,
            months: int = 0,
            years: int = 0,
        ) -> str:
            """Calendar arithmetic on ISO dates: info, difference or add."""
            from ....lib.logging_utils import log_message

            log_message(f"📅 calculate_date: {operation} {date} {other_date}")
            try:
                result = dates.calculate(operation, date, other_date, years, months, weeks, days)
            except (ValueError, OverflowError) as e:
                log_message(f"❌ calculate_date failed: {e}")
                return json.dumps({"error": f"Cannot calculate_date '{operation} {date}': {e}"})
            return json.dumps(result, ensure_ascii=False)

        async def _execute_units(value: float, from_unit: str, to_unit: str) -> str:
            """Convert a quantity between units with pint."""
            # In a thread: importing pint costs 0.2 s, the first conversion builds the registry (0.13 s).
            return await asyncio.to_thread(_convert_units, value, from_unit, to_unit)

        return [
            Tool(
                name="calculate",
                checks_work=True,  # a reviewer keeps it (function_calling.Tool.checks_work)
                tier=TIER_READONLY,
                description=load_tool_description(__file__, "calculate"),
                parameters=load_tool_parameters(__file__, "calculate"),
                executor=_execute,
            ),
            Tool(
                name="calculate_date",
                # Like calculate it only computes from its arguments and changes nothing, so a reviewer can check
                # a date in the work it reviews ("today" is the one thing it reads, the server's clock).
                checks_work=True,
                tier=TIER_READONLY,
                description=load_tool_description(__file__, "calculate_date"),
                parameters=load_tool_parameters(
                    __file__, "calculate_date", enums={"operation": list(dates.OPERATIONS)}
                ),
                executor=_execute_date,
            ),
            Tool(
                name="convert_units",
                # Like calculate: a pure conversion of its arguments, nothing changes, a reviewer can check a
                # converted figure.
                checks_work=True,
                tier=TIER_READONLY,
                description=load_tool_description(__file__, "convert_units"),
                parameters=load_tool_parameters(__file__, "convert_units"),
                executor=_execute_units,
            ),
        ]

    def get_prompt_instructions(self, lang: str, granted_tools: set[str]) -> str:
        # Kein Hardcoding — atomare Fragmente in prompts/<de|en>/ beim Plugin.
        from ....lib.plugin_base import load_plugin_instructions
        return load_plugin_instructions(self, lang, granted_tools)

    def get_ui_status(self, tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
        if tool_name == "calculate":
            return f"🔢 {tool_args.get('expression', '')}"
        if tool_name == "calculate_date":
            return f"📅 {tool_args.get('operation', '')} {tool_args.get('date', '')} {tool_args.get('other_date', '')}".strip()
        if tool_name == "convert_units":
            return f"📏 {tool_args.get('value', '')} {tool_args.get('from_unit', '')} → {tool_args.get('to_unit', '')}"
        return ""


plugin = CalculatorPlugin()
