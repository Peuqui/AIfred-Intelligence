"""Calculator plugin — exact mathematical expressions (``calculate``) and calendar arithmetic (``calculate_date``)."""

import json
from dataclasses import dataclass
from typing import Any

from ....lib.function_calling import Tool
from ....lib.security import TIER_READONLY
from ....lib.plugin_base import PluginContext, load_tool_description, load_tool_parameters
from . import dates
from .expression import evaluate, format_value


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
        return ""


plugin = CalculatorPlugin()
