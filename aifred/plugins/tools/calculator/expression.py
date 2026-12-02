"""``calculate``: evaluate a mathematical expression exactly.

The expression is parsed with ``ast`` and walked node by node against an allow-list: numbers, the operators in
``_BINARY_OPERATIONS``, the names in ``functions.CONSTANTS`` and calls of the names in ``functions.FUNCTIONS`` with
positional arguments. Nothing else is ever executed: no ``eval``, no attribute, no keyword argument, no lambda.

Numbers stay exact: whole numbers are ``int``, a decimal literal is the ``Fraction`` its text says (0.1 is 1/10, not
the double nearest to it), ``/`` of exact numbers is a ``Fraction``. A float enters only through a constant (pi) or
an irrational function (sin, log, sqrt of a non-square) and then carries on as a float.
"""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Callable
from decimal import Decimal, localcontext
from fractions import Fraction

from .config import MAX_DECIMAL_DIGITS, SIGNIFICANT_DIGITS
from .functions import (
    CONSTANTS,
    FUNCTIONS,
    Function,
    Value,
    check_result,
    normalize,
    power,
)

_BINARY_OPERATIONS: dict[type[ast.operator], Callable[[Value, Value], Value]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_EXPONENT_OF_LITERAL = re.compile(r"[eE]([+-]?[\d_]+)")


class _Evaluator:
    def __init__(self, expression: str) -> None:
        self._expression = expression

    def evaluate(self) -> Value:
        return self._eval(ast.parse(self._expression, mode="eval").body)

    def _eval(self, node: ast.AST) -> Value:
        """The value of a node, a number the service can hold (``check_result``)."""
        return check_result(self._eval_node(node))

    def _eval_node(self, node: ast.AST) -> Value:
        if isinstance(node, ast.Constant):
            return self._number(node)
        if isinstance(node, ast.BinOp):
            return self._binary(node)
        if isinstance(node, ast.UnaryOp):
            operand = self._eval(node.operand)
            if isinstance(node.op, ast.USub):
                return normalize(-operand)
            if isinstance(node.op, ast.UAdd):
                return operand
            raise ValueError(f"Unsupported operator: {type(node.op).__name__}")
        if isinstance(node, ast.Name):
            if node.id not in CONSTANTS:
                raise ValueError(f"Unknown name: {node.id}")
            return CONSTANTS[node.id]
        if isinstance(node, ast.Call):
            return self._call(node)
        # The model's input, not a wrong argument type: ValueError like the others (noqa: TRY004).
        if isinstance(node, ast.List):
            raise ValueError(  # noqa: TRY004
                "A list is only allowed as the argument of min, max, sum or a statistics function"
            )
        raise ValueError(f"Unsupported expression: {ast.dump(node)}")

    def _number(self, node: ast.Constant) -> Value:
        # bool is a subclass of int: "True + 1" is no expression.
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError(f"Unsupported constant: {node.value!r}")  # noqa: TRY004
        if isinstance(node.value, int):
            return node.value
        # A float literal is the number its text says. The double Python parsed it to is already rounded
        # (0.1 + 0.2 would be 0.30000000000000004), so the exact value comes from the source text of the node.
        text = ast.get_source_segment(self._expression, node)
        if text is None:
            raise ValueError("Cannot read the number from the expression")
        exponent = _EXPONENT_OF_LITERAL.search(text)
        if exponent is not None and abs(int(exponent.group(1))) > MAX_DECIMAL_DIGITS:
            raise ValueError(f"Exponent of a number too large (max {MAX_DECIMAL_DIGITS})")
        return normalize(Fraction(text))

    def _binary(self, node: ast.BinOp) -> Value:
        left, right = self._eval(node.left), self._eval(node.right)
        if isinstance(node.op, ast.Pow):
            return power(left, right)
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            # Fraction's own message for it is "Fraction(1, 0)".
            raise ZeroDivisionError("division by zero")
        if isinstance(node.op, ast.Div):
            # int / int is a float in Python: exact numbers divide as fractions.
            exact = not isinstance(left, float) and not isinstance(right, float)
            return normalize(Fraction(left) / right if exact else left / right)
        binary = _BINARY_OPERATIONS.get(type(node.op))
        if binary is None:
            raise ValueError(f"Unsupported operator: {type(node.op).__name__}")
        return normalize(binary(left, right))

    def _call(self, node: ast.Call) -> Value:
        if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS:
            raise ValueError(f"Unknown function: {ast.unparse(node.func)}")
        name = node.func.id
        function = FUNCTIONS[name]
        if node.keywords:
            raise ValueError(f"{name}() takes no keyword arguments")
        arguments = self._arguments(node, function)
        self._check_arguments(name, function, arguments)
        return normalize(function.run(*arguments))

    def _arguments(self, node: ast.Call, function: Function) -> list[Value]:
        """The values of the arguments; a function that aggregates takes one list for all its values."""
        if function.aggregate and len(node.args) == 1 and isinstance(node.args[0], ast.List):
            return [self._eval(element) for element in node.args[0].elts]
        return [self._eval(argument) for argument in node.args]

    @staticmethod
    def _check_arguments(name: str, function: Function, arguments: list[Value]) -> None:
        if len(arguments) < function.min_args or (function.max_args is not None and len(arguments) > function.max_args):
            raise ValueError(f"{name}() got {len(arguments)} arguments, it takes {_arity(function)}")
        if function.whole_numbers and not all(isinstance(argument, int) for argument in arguments):
            raise ValueError(f"{name}() takes whole numbers")


def _arity(function: Function) -> str:
    if function.max_args is None:
        return f"at least {function.min_args}"
    if function.min_args == function.max_args:
        return str(function.min_args)
    return f"{function.min_args} to {function.max_args}"


def evaluate(expression: str) -> Value:
    """The value of ``expression``.

    Raises:
        SyntaxError: not an expression.
        ValueError: an element the calculator does not allow, a wrong argument, a result that is too large (the
            ``statistics.StatisticsError`` of an empty data set is one too).
        ArithmeticError: division by zero, overflow.
        RecursionError: nested too deep.
    """
    return _Evaluator(expression).evaluate()


def _decimal_text(value: Fraction) -> tuple[str, bool]:
    """The fraction as a decimal with ``SIGNIFICANT_DIGITS`` digits, and whether that is its exact value."""
    with localcontext() as context:
        context.prec = SIGNIFICANT_DIGITS
        decimal = (Decimal(value.numerator) / Decimal(value.denominator)).normalize()
        return format(decimal, "g"), Fraction(decimal) == value


def format_value(value: Value) -> str:
    """The value as the model reads it: a whole number in full, a float with ``SIGNIFICANT_DIGITS`` digits, a fraction
    as ``1/3 ≈ 0.333333333333333`` (or only the decimal, where it is exactly that: 0.3 not 3/10 ≈ 0.3)."""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, Fraction):
        text, exact = _decimal_text(value)
        return text if exact else f"{value} ≈ {text}"
    return f"{value:.{SIGNIFICANT_DIGITS}g}"
