"""The help bulb (``button.icon.help``) has one look everywhere, the one of ``frontend/src/assets/controls.css``: amber,
no box. Its rule there has no specificity (``:where``, so a component may draw a button otherwise on purpose), and a
component's own rule for all its ``.icon`` buttons (meant for its close cross) won over it: the bulbs of the plugin form
and of the zone editor were white (06.12.2026). A component with a help bulb therefore sets no colour on a selector that
also takes the bulb: ``button``, ``.icon``, ``.help`` and their combinations, alone.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = (ROOT / "frontend" / "src", ROOT / "aifred" / "plugins")
BULB = re.compile(r"""class="[^"]*\bicon help\b""")
STYLE = re.compile(r"<style[^>]*>(.*?)</style>", re.DOTALL)
RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
# A selector that matches every help bulb of the component (no class or state that tells the bulb apart).
TAKES_THE_BULB = re.compile(r"^(button)?(\.icon|\.help|\.icon\.help|\.help\.icon)?$")
SETS_COLOUR = re.compile(r"(^|;)\s*color\s*:")


def _components_with_a_bulb() -> list[Path]:
    found = []
    for folder in FOLDERS:
        for path in sorted(folder.rglob("*.vue")):
            if "node_modules" not in path.parts and BULB.search(path.read_text(encoding="utf-8")):
                found.append(path)
    return found


def _colouring_the_bulb(path: Path) -> list[str]:
    wrong = []
    for style in STYLE.findall(path.read_text(encoding="utf-8")):
        for selectors, declarations in RULE.findall(style):
            for selector in selectors.split(","):
                plain = selector.strip()
                if plain and TAKES_THE_BULB.match(plain) and SETS_COLOUR.search(declarations.strip()):
                    wrong.append(f"{plain} {{{declarations.strip()}}}")
    return wrong


def test_the_components_with_a_help_bulb_are_found() -> None:
    names = {path.name for path in _components_with_a_bulb()}
    assert {"PluginForm.vue", "PluginSettings.vue", "ZoneEditor.vue"} <= names


def test_no_component_colours_its_help_bulb_over_the_one_look() -> None:
    wrong = {path.relative_to(ROOT).as_posix(): rules for path in _components_with_a_bulb() if (rules := _colouring_the_bulb(path))}
    assert wrong == {}
