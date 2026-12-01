"""One format for the times of day of a camera: "HH:MM" for the quiet hours and the active window alike
(plugins/tools/vigilantia/vision_autostart.clock_minutes / in_clock_window). A whole hour is refused, a window over midnight works to the
minute."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from aifred.plugins.tools.vigilantia import vision_alerts, vision_autostart

def _at(hour: int, minute: int) -> datetime:
    return datetime(2026, 11, 18, hour, minute)


@pytest.mark.parametrize("value", [22, "22", "7", "24:00", "22:60", "7:00", "22:0", "", None, "22:30:00"])
def test_anything_but_hh_mm_is_refused(value: Any) -> None:
    with pytest.raises(ValueError):
        vision_autostart.clock_minutes(value)


def test_the_window_22_30_to_06_15_holds_across_midnight_to_the_minute() -> None:
    inside = [(22, 30), (23, 59), (0, 0), (3, 10), (6, 14)]
    outside = [(22, 29), (6, 15), (12, 0), (21, 0)]
    assert all(vision_autostart.in_clock_window("22:30", "06:15", _at(*time)) for time in inside)
    assert not any(vision_autostart.in_clock_window("22:30", "06:15", _at(*time)) for time in outside)


def test_a_window_within_one_day_and_an_empty_one() -> None:
    assert vision_autostart.in_clock_window("08:00", "17:30", _at(17, 29))
    assert not vision_autostart.in_clock_window("08:00", "17:30", _at(17, 30))
    assert vision_autostart.in_clock_window("08:00", "08:00", _at(3, 0))      # start == end: the whole day


def test_the_alert_filter_uses_the_quiet_window_to_the_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    class Store:
        def get_source(self, _source_id: str) -> dict[str, Any]:
            return {"settings": {"quiet_enabled": True, "quiet_start": "22:30", "quiet_end": "06:15"}}

    class Clock:
        current = _at(23, 0)

        @classmethod
        def now(cls) -> datetime:
            return cls.current

    monkeypatch.setattr(vision_alerts, "datetime", Clock)
    assert not vision_alerts._alert_passes_filters("cam/x", Store(), "face")      # 23:00 is quiet
    Clock.current = _at(6, 14)
    assert not vision_alerts._alert_passes_filters("cam/x", Store(), "face")      # after midnight, still quiet
    Clock.current = _at(6, 15)
    assert vision_alerts._alert_passes_filters("cam/x", Store(), "face")


def test_an_old_whole_hour_in_a_camera_is_an_error_not_a_guess() -> None:
    with pytest.raises(ValueError):
        vision_autostart._schedule_active_now({"schedule_enabled": True, "schedule_start": 22, "schedule_end": "05:30"})
