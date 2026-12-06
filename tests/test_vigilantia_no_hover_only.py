"""Nothing Vigilantia's interface explains stands only in a tooltip (``title``): on a phone there is no mouse-over
(Peuqui 20.11.2026; decided for the plugin's pages 06.12.2026).

What a ``title`` may still be: the NAME of an icon button whose icon shows its effect (a cross closes), always with the
same text as ``aria-label``. Anything longer is an explanation and belongs on the page: as a label on the button, as a
``.hint`` beside it, or in a help (a light bulb, ``HelpButton``). The tooltip of ``PluginHelp`` (``helps.ts``) is the
core's interface and stays.

``title`` as a prop of a component (``<LifecycleSection :title=…>``, a heading) is no tooltip: only native elements
(lower-case tags) are looked at.
"""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "aifred" / "plugins" / "tools" / "vigilantia"
FRONTEND = PLUGIN / "frontend"
LANGUAGES = ("de", "en")
# The longest name of an icon button that stays a tooltip ("Kamera nach rechts schwenken", 28 characters); a text of
# more than 30 characters is a sentence, an explanation (the shortest one found on 06.12.2026 had 34).
MAX_NAME_LENGTH = 30
# Texts that were explanations in a tooltip on 06.12.2026 and stand on the page now (as the label of a button, beside it,
# in the opened list or in a help). They never come back as a title, however short they are (key without its prefix;
# the old names of the renamed ones stay in the list).
NOW_ON_THE_PAGE = {
    "vigilantia_arm_tooltip", "vigilantia_disarm_tooltip", "vigilantia_arm_hint", "vigilantia_disarm_hint",
    "casus_help_grouped_body", "casus_help_bulk_body", "casus_help_sparkles_body", "casus_expand_hint", "casus_film_tooltip",
    "vision_badge_title", "vision_preview_focus_enlarge", "vision_preview_focus_shrink", "vision_preview_photo",
    "vision_preview_photo_open", "vision_preview_watch_start", "vision_preview_face_button", "vision_preview_teleprompter_clear",
    "vision_model_load", "vision_model_unload", "vision_rtsp_edit_connection", "vision_settings_zone_mask_button",
    "casus_tag_button", "personarium_events_link", "personarium_manage_embeddings", "personarium_multipose_add",
    "personarium_untagged_dismiss",
}

TAG = re.compile(r"""<([a-z][a-z0-9-]*)((?:[^>"']|"[^"]*"|'[^']*')*)>""")
TITLE = re.compile(r"""(?:^|\s)(:?)title\s*=\s*(?:"([^"]*)"|'([^']*)')""")
ARIA_LABEL = re.compile(r"""(?:^|\s):?aria-label\s*=""")
PLUGIN_KEY = re.compile(r"""["'`](vigilantia\.\w+)["'`]""")
KEY_IN_T = re.compile(r"""\bt\(\s*["'`]([\w.]+)["'`]""")
MEMBER_IN_T = re.compile(r"""\bt\(\s*(\w+)\.(\w+)\s*\)""")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def _template(text: str) -> str:
    inside = re.search(r"<template>(.*)</template>", text, re.DOTALL)
    assert inside, "no template"
    return COMMENT.sub("", inside.group(1))


def _titles(text: str) -> list[tuple[str, bool, str, bool]]:
    """Each title of a native element of a component's template: (tag, bound, value, has an aria-label)."""
    found = []
    for tag, attributes in TAG.findall(_template(text)):
        for bound, double, single in (m.groups() for m in TITLE.finditer(attributes)):
            found.append((tag, bound == ":", double or single, bool(ARIA_LABEL.search(attributes))))
    return found


def _plugin_texts() -> dict[str, dict[str, str]]:
    texts: dict[str, dict[str, str]] = json.loads((PLUGIN / "i18n.json").read_text(encoding="utf-8"))
    return texts


def _core_texts(language: str) -> dict[str, str]:
    texts: dict[str, str] = json.loads((ROOT / "aifred" / "lib" / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
    return texts


def _keys(expression: str, script: str) -> list[str]:
    """The text keys a bound title names: literal ones, and the ones a member of a list names (``t(key.tip)``)."""
    keys = [*dict.fromkeys(PLUGIN_KEY.findall(expression) + KEY_IN_T.findall(expression))]
    for _owner, member in MEMBER_IN_T.findall(expression):
        keys += re.findall(rf"""\b{member}\s*:\s*["']([\w.]+)["']""", script)
    return keys


def _text_of(key: str, language: str) -> str:
    if key.startswith("vigilantia."):
        return _plugin_texts()[key.removeprefix("vigilantia.")][language]
    return _core_texts(language)[key]


def _vue_files() -> list[Path]:
    return sorted(FRONTEND.glob("*.vue"))


def _problems(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    problems = []
    for tag, bound, value, labelled in _titles(text):
        where = f"{path.name} <{tag}> title={value!r}"
        keys = _keys(value, text) if bound else []
        if bound and not keys:
            problems.append(f"{where}: no text key found, the guard cannot size it (name it as a literal t('…'))")
            continue
        if not labelled:
            problems.append(f"{where}: a title without an aria-label of the same text")
        for key in keys:
            if key.removeprefix("vigilantia.") in NOW_ON_THE_PAGE:
                problems.append(f"{where}: {key} is an explanation that belongs on the page")
        for language in LANGUAGES:
            # A ternary names one text or the other; each of them is a name.
            for length in [len(_text_of(key, language)) for key in keys] if bound else [len(value)]:
                if length > MAX_NAME_LENGTH:
                    problems.append(f"{where}: {length} characters in {language}, a name has at most {MAX_NAME_LENGTH}")
    return problems


def test_the_guard_finds_the_titles_of_native_elements_and_leaves_components_alone() -> None:
    sample = """<script setup lang="ts">const a = 1;</script>
<template>
  <LifecycleSection :title="t('vigilantia.model_lifecycle_help_base_title')" />
  <!-- <button title="in a comment"> -->
  <button
    class="x"
    :title="t(flag ? 'vigilantia.casus_delete' : 'vigilantia.casus_refresh')"
    :aria-label="t('vigilantia.casus_delete')"
    @click="go(a > b)"
  ><X /></button>
  <img title="plain" alt="" />
</template>"""
    assert _titles(sample) == [
        ("button", True, "t(flag ? 'vigilantia.casus_delete' : 'vigilantia.casus_refresh')", True),
        ("img", False, "plain", False),
    ]


def test_the_titles_of_the_pages_are_found() -> None:
    assert sum(len(_titles(path.read_text(encoding="utf-8"))) for path in _vue_files()) >= 15


@pytest.mark.parametrize("path", _vue_files(), ids=lambda path: path.name)
def test_a_title_of_vigilantia_is_the_name_of_an_icon_button_and_nothing_longer(path: Path) -> None:
    assert _problems(path) == []


def test_only_the_help_interface_keeps_a_text_called_tooltip() -> None:
    """A key ending in ``_tooltip`` is the ``tooltip`` of a ``PluginHelp`` (helps.ts); a text on the page is a label, a hint…"""
    named = {key for key in _plugin_texts() if key.endswith("_tooltip")}
    helps = (FRONTEND / "helps.ts").read_text(encoding="utf-8")
    in_helps = set(re.findall(r"""tooltip:\s*\(\)\s*=>\s*t\(\s*["']vigilantia\.(\w+)["']""", helps))
    assert named == in_helps
    for path in _vue_files():
        assert not re.findall(r"""vigilantia\.\w+_tooltip""", path.read_text(encoding="utf-8")), path.name
