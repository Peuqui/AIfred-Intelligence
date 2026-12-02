"""``calculate_date``: calendar arithmetic the model gets wrong when it counts in its head."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any

from .config import WEEKDAY_NAMES

TODAY = "today"


def parse_date(text: str) -> date:
    """An ISO date (YYYY-MM-DD) or ``today``, the server's local date (as the core's ``datetime.now()``).

    Raises:
        ValueError: neither.
    """
    text = text.strip()
    if text.lower() == TODAY:
        return date.today()
    try:
        return date.fromisoformat(text)
    except ValueError as e:
        raise ValueError(f"'{text}' is not a date: use YYYY-MM-DD or '{TODAY}'") from e


def info(day: date) -> dict[str, Any]:
    """The facts about one day."""
    iso = day.isocalendar()
    return {
        "date": day.isoformat(),
        "weekday": WEEKDAY_NAMES[day.weekday()],
        "iso_weekday": iso.weekday,
        "iso_week": iso.week,
        "iso_year": iso.year,  # differs from the year around New Year (2026-12-31 is in week 53 of 2026, 2027-01-01 too)
        "day_of_year": day.timetuple().tm_yday,
        "days_in_month": calendar.monthrange(day.year, day.month)[1],
        "is_leap_year": calendar.isleap(day.year),
    }


def _add_months(day: date, months: int) -> tuple[date, bool]:
    """``day`` moved by whole months; a day that the target month does not have becomes its last (and is reported)."""
    year, month_index = divmod(day.year * 12 + day.month - 1 + months, 12)
    if not 1 <= year <= 9999:
        raise ValueError(f"the year {year} is out of range")
    month = month_index + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day)), day.day > last_day


def difference(start: date, end: date) -> dict[str, Any]:
    """``end - start`` in days (signed), in weeks and days, and as calendar distance from the earlier to the later day:
    whole months counted from the earlier day (a month that is too short counts to its last day), then the days left."""
    days = (end - start).days
    weeks, remaining_days = divmod(abs(days), 7)
    sign = -1 if days < 0 else 1
    earlier, later = sorted((start, end))
    months = (later.year - earlier.year) * 12 + later.month - earlier.month - (later.day < earlier.day)
    anchor, _ = _add_months(earlier, months)
    years, months = divmod(months, 12)
    return {
        "date": start.isoformat(),
        "other_date": end.isoformat(),
        "days": days,
        "weeks": sign * weeks,
        "remaining_days": sign * remaining_days,
        "calendar_distance": {"years": years, "months": months, "days": (later - anchor).days},
    }


def add(start: date, years: int, months: int, weeks: int, days: int) -> dict[str, Any]:
    """Years and months first (the day is cut to the month's last where it is too short), then weeks and days.

    Raises:
        ValueError: the result lies outside the years 1 to 9999.
        OverflowError: likewise, when a number of days is too large.
    """
    moved, clamped = _add_months(start, years * 12 + months)
    result = moved + timedelta(days=weeks * 7 + days)
    facts = info(result)
    return {"start_date": start.isoformat(), "result_date": facts.pop("date"), **facts, "clamped": clamped}


OPERATIONS = ("info", "difference", "add")


def calculate(operation: str, date_text: str, other_date_text: str, years: int, months: int, weeks: int, days: int) -> dict[str, Any]:
    """The one entry of ``calculate_date``: the operation by name.

    Raises:
        ValueError: unknown operation, a missing or invalid date, a result out of range.
        OverflowError: a number of days too large.
    """
    if operation not in OPERATIONS:
        raise ValueError(f"operation must be one of: {', '.join(OPERATIONS)}")
    start = parse_date(date_text)
    if operation == "info":
        return info(start)
    if operation == "difference":
        if not other_date_text:
            raise ValueError("difference needs other_date")
        return difference(start, parse_date(other_date_text))
    return add(start, years, months, weeks, days)
