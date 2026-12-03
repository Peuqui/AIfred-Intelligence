"""Numbers in the text the model reads: a dot, no thousands separator, trailing zeros dropped (like ``calculate``).
Not ``format_number``: that one writes for the user's locale, this text goes to the model, which writes for the user."""


def plain_number(value: float, decimals: int) -> str:
    """``12.50`` → ``12.5``, ``3.0`` → ``3``, ``-0.001`` at 2 decimals → ``0`` (never ``-0``)."""
    rounded = round(value, decimals)
    if rounded == 0:
        return "0"
    return f"{rounded:.{decimals}f}".rstrip("0").rstrip(".")
