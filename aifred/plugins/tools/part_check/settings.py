"""The plugin's settings: the printer's build volume and what the model must know to design for it.

Stored as strings in ``settings.json`` next to this module (``load_plugin_settings``), edited in the plugin form
(``credential_fields``). An empty value is the default. The build volume and the overhang angle are what the code
measures against; nozzle, minimum wall and clearance are inserted into the instruction (``placeholders``): the model
designs with them, nothing measures them.
"""
from __future__ import annotations

from dataclasses import dataclass

from ....lib.plugin_base import CredentialField, NumberRange, load_plugin_settings
from .numbers import plain_number

BUILD_X_KEY = "PART_CHECK_BUILD_X_MM"
BUILD_Y_KEY = "PART_CHECK_BUILD_Y_MM"
BUILD_Z_KEY = "PART_CHECK_BUILD_Z_MM"
NOZZLE_KEY = "PART_CHECK_NOZZLE_MM"
MIN_WALL_KEY = "PART_CHECK_MIN_WALL_MM"
CLEARANCE_KEY = "PART_CHECK_CLEARANCE_MM"
OVERHANG_ANGLE_KEY = "PART_CHECK_OVERHANG_ANGLE_DEG"

# The defaults of the form and of an empty value: one place.
DEFAULTS = {
    BUILD_X_KEY: "350",
    BUILD_Y_KEY: "350",
    BUILD_Z_KEY: "400",
    NOZZLE_KEY: "0.4",
    MIN_WALL_KEY: "1.2",
    CLEARANCE_KEY: "0.2",
    OVERHANG_ANGLE_KEY: "45",
}

# Each field: key, label key in i18n.json, bounds. Width and group put the three build volume axes in one row.
_BUILD_VOLUME_RANGE = NumberRange(1)
_FIELDS: list[tuple[str, str, NumberRange, str]] = [
    (BUILD_X_KEY, "part_check_cred_build_x", _BUILD_VOLUME_RANGE, "build_volume"),
    (BUILD_Y_KEY, "part_check_cred_build_y", _BUILD_VOLUME_RANGE, "build_volume"),
    (BUILD_Z_KEY, "part_check_cred_build_z", _BUILD_VOLUME_RANGE, "build_volume"),
    (NOZZLE_KEY, "part_check_cred_nozzle", NumberRange(0.05, 5), ""),
    (MIN_WALL_KEY, "part_check_cred_min_wall", NumberRange(0.1, 20), ""),
    (CLEARANCE_KEY, "part_check_cred_clearance", NumberRange(0, 5), ""),
    (OVERHANG_ANGLE_KEY, "part_check_cred_overhang_angle", NumberRange(1, 89), ""),
]


def credential_fields() -> list[CredentialField]:
    return [CredentialField(env_key=key, label_key=label, default=DEFAULTS[key], number=number, group=group)
            for key, label, number, group in _FIELDS]


@dataclass(frozen=True)
class PartCheckSettings:
    build_x_mm: float
    build_y_mm: float
    build_z_mm: float
    nozzle_mm: float
    min_wall_mm: float
    clearance_mm: float
    overhang_angle_deg: float

    @classmethod
    def load(cls, plugin_file: str) -> PartCheckSettings:
        stored = load_plugin_settings(plugin_file)

        def value(key: str) -> float:
            return float(stored.get(key) or DEFAULTS[key])

        return cls(value(BUILD_X_KEY), value(BUILD_Y_KEY), value(BUILD_Z_KEY), value(NOZZLE_KEY),
                   value(MIN_WALL_KEY), value(CLEARANCE_KEY), value(OVERHANG_ANGLE_KEY))

    def placeholders(self) -> dict[str, str]:
        """``{name}`` → text for the instruction (prompts/<lang>/measure_part.txt)."""
        return {
            "build_x": plain_number(self.build_x_mm, 2),
            "build_y": plain_number(self.build_y_mm, 2),
            "build_z": plain_number(self.build_z_mm, 2),
            "nozzle": plain_number(self.nozzle_mm, 2),
            "double_nozzle": plain_number(2 * self.nozzle_mm, 2),
            "min_wall": plain_number(self.min_wall_mm, 2),
            "clearance": plain_number(self.clearance_mm, 2),
            "overhang_angle": plain_number(self.overhang_angle_deg, 1),
        }
