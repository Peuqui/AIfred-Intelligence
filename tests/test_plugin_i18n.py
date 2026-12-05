"""Every plugin package carries its own name and description in DE and EN.

The plugin list, tool pills, credential modal, Message Hub and the sub-agent
schema read them only through lib.plugin_base, which fails loud on a gap —
this test finds the gap before the UI does.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from aifred.lib.plugin_base import (
    PLUGIN_DESCRIPTION_KEY,
    PLUGIN_DISPLAY_NAME_KEY,
    plugin_description,
    plugin_display_name,
    plugin_i18n_text,
    plugin_i18n_texts,
)
from aifred.lib.plugin_registry import all_channels, discover_tools

_PLUGINS_ROOT = Path(__file__).resolve().parent.parent / "aifred" / "plugins"


def _plugin_packages() -> list[Path]:
    return sorted(
        d
        for sub in ("tools", "channels", "disabled")
        if (_PLUGINS_ROOT / sub).is_dir()
        for d in (_PLUGINS_ROOT / sub).iterdir()
        if d.is_dir() and (d / "__init__.py").exists() and not d.name.startswith("_")
    )


@pytest.mark.parametrize("package", _plugin_packages(), ids=lambda p: p.name)
def test_package_has_valid_i18n_with_name_and_description(package: Path) -> None:
    data = json.loads((package / "i18n.json").read_text(encoding="utf-8"))
    for key in (PLUGIN_DISPLAY_NAME_KEY, PLUGIN_DESCRIPTION_KEY):
        for lang in ("de", "en"):
            assert data[key][lang].strip(), f"{package.name}: {key}[{lang}] empty"


@pytest.mark.parametrize("package", _plugin_packages(), ids=lambda p: p.name)
def test_every_text_of_a_package_is_there_in_de_and_en(package: Path) -> None:
    """Every key, not only name and description: the interface reads a tool plugin's texts whole
    (plugin_registry.plugin_ui_texts) and leaves out a plugin with a gap; this finds the gap first."""
    for lang in ("de", "en"):
        plugin_i18n_texts(package, lang)


def test_loaded_plugins_resolve_through_the_accessors() -> None:
    plugins: list[object] = [*discover_tools(), *all_channels().values()]
    assert plugins
    for plugin in plugins:
        for lang in ("de", "en"):
            assert plugin_display_name(plugin, lang)
            assert plugin_description(plugin, lang)


def test_missing_text_fails_loud(tmp_path: Path) -> None:
    (tmp_path / "i18n.json").write_text(
        json.dumps({PLUGIN_DISPLAY_NAME_KEY: {"de": "Nur Deutsch"}}), encoding="utf-8"
    )
    assert plugin_i18n_text(tmp_path, PLUGIN_DISPLAY_NAME_KEY, "de") == "Nur Deutsch"
    with pytest.raises(RuntimeError, match=r"plugin_display_name\[en\]"):
        plugin_i18n_text(tmp_path, PLUGIN_DISPLAY_NAME_KEY, "en")
    with pytest.raises(RuntimeError, match="plugin_description"):
        plugin_i18n_text(tmp_path, PLUGIN_DESCRIPTION_KEY, "de")


def test_credential_texts_come_from_every_plugins_own_i18n() -> None:
    """Tool plugins too: the dialog read only channel i18n, so tool plugins'
    field labels lived in the central i18n (or showed raw keys)."""
    from aifred.lib.plugin_base import load_plugin_i18n, plugin_dir_of
    from aifred.lib.plugin_registry import all_channels, discover_tools
    from aifred.lib.plugin_admin import translated_key

    for plugin in [*discover_tools(), *all_channels().values()]:
        i18n = load_plugin_i18n(plugin_dir_of(plugin))
        for field in getattr(plugin, "credential_fields", []) or []:
            for lang in ("de", "en"):
                assert translated_key(field.label_key, plugin, lang), (plugin, field.label_key, lang)
            for _, label in field.options or []:
                if label in i18n or "_opt_" in label:
                    assert translated_key(label, plugin, "de"), (plugin, label)


def test_a_form_field_is_explained_by_its_hint_only_and_the_hint_is_in_de_and_en() -> None:
    """The form's light bulb shows ``<label_key>_hint`` under the field; ``<label_key>_tooltip`` is not read any more
    (a text left under that key would be dead): no plugin has one for a field of its form, and every hint of a field
    is there in both languages."""
    from aifred.lib.plugin_base import load_plugin_i18n, plugin_dir_of

    plugins: list[object] = [*discover_tools(), *all_channels().values()]
    hints = 0
    for plugin in plugins:
        i18n = load_plugin_i18n(plugin_dir_of(plugin))
        for field in getattr(plugin, "credential_fields", []) or []:
            assert f"{field.label_key}_tooltip" not in i18n, f"{type(plugin).__name__}: {field.label_key}_tooltip (rename it to _hint)"
            if f"{field.label_key}_hint" in i18n:
                hints += 1
                for lang in ("de", "en"):
                    assert i18n[f"{field.label_key}_hint"].get(lang, "").strip(), f"{type(plugin).__name__}: {field.label_key}_hint[{lang}]"
    assert hints          # the plugins do explain their fields (a loader that finds none would pass the rest)


# A plugin's frontend parts (aifred/plugins/tools/<p>/frontend) read their texts as "<p>.<key>" (the server hands them
# out so, plugin_registry.plugin_ui_texts): each key is in the plugin's own i18n.json, in de and en, under its own name.
# A text the core's pages share (e.g. "delete_all") a plugin reads by the core's key (Plugin → Kern is allowed); the core
# must have it in de and en. Another plugin's text it never reads (Plugin → Plugin is not).
_TEXT_CALL = re.compile(r"""\b(t|tCount)\(\s*["'`]([^"'`]+)["'`]""")
_MENU_LABEL = re.compile(r"""\blabel:\s*["'`]([^"'`]+)["'`]""")
_CORE_TEXTS = _PLUGINS_ROOT.parent / "lib" / "i18n"


def _own_keys(plugin: str) -> re.Pattern[str]:
    """Any string of the plugin's frontend that is one of its text keys, wherever it stands (a table of tabs, a tooltip
    chosen at run time); a key built at run time (`<p>.<prefix>${…}`) as its prefix, ending in ``${``. Not a Vue
    attribute's expression (``:value="narrator.voice"``: right after ``=``), which reads a variable."""
    return re.compile(r"""(?<!=)["'`](""" + re.escape(plugin) + r"""\.[a-z0-9_]+(?:\$\{)?)""")


def _as_built(key: str) -> str:
    """A key built at run time (``a.badge_${kind}``) as its prefix with ``${``, as _own_keys gives it."""
    return key.split("${")[0] + "${" if "${" in key else key


def _frontend_parts() -> list[Path]:
    return sorted(path.parent for path in (_PLUGINS_ROOT / "tools").glob("*/frontend/plugin.ts"))


def _text_keys(frontend: Path) -> set[str]:
    """Every key the plugin's frontend reads; for tCount the key and its plural (frontend/src/i18n.ts)."""
    keys: set[str] = set()
    own = _own_keys(frontend.parent.name)
    for path in sorted([*frontend.rglob("*.ts"), *frontend.rglob("*.vue")]):
        if path.name.endswith(".test.ts"):
            continue
        source = path.read_text(encoding="utf-8")
        for function, called in _TEXT_CALL.findall(source):
            key = _as_built(called)
            keys |= {key, f"{key}_plural"} if function == "tCount" and not key.endswith("${") else {key}
        keys |= set(_MENU_LABEL.findall(source)) | set(own.findall(source))
    return keys


def test_the_text_check_sees_calls_menu_labels_and_keys_in_tables() -> None:
    assert _TEXT_CALL.findall('{{ t("a.b") }} {{ tCount(\'a.c\', n) }} expect(x)') == [("t", "a.b"), ("tCount", "a.c")]
    assert _MENU_LABEL.findall('menu: { icon: X, label: "a.nav" }') == ["a.nav"]
    source = '{ id: "live", tip: "a.tab_live" } t(`a.badge_${kind}`) api("a/stored") "ab.x" <i :value="a.voice" />'
    assert _own_keys("a").findall(source) == ["a.tab_live", "a.badge_${"]
    assert _as_built("a.badge_${kind}") == "a.badge_${" and _as_built("a.nav") == "a.nav"


@pytest.mark.parametrize("frontend", _frontend_parts(), ids=lambda p: p.parent.name)
def test_every_text_a_plugins_frontend_reads_is_its_own_or_the_cores_in_de_and_en(frontend: Path) -> None:
    plugin = frontend.parent
    keys = _text_keys(frontend)
    assert keys, f"{plugin.name}: no text found"
    own = {key.removeprefix(f"{plugin.name}.") for key in keys if key.startswith(f"{plugin.name}.")}
    foreign = sorted(key for key in keys - {f"{plugin.name}.{key}" for key in own} if "." in key or "${" in key)
    assert foreign == [], f"{plugin.name}: texts of another plugin {foreign}"
    texts = {lang: plugin_i18n_texts(plugin, lang) for lang in ("de", "en")}
    built = {key.removesuffix("${") for key in own if key.endswith("${")}
    missing = sorted(key for key in own - {f"{prefix}${{" for prefix in built} for lang in ("de", "en") if key not in texts[lang])
    missing += sorted(prefix for prefix in built for lang in ("de", "en") if not any(key.startswith(prefix) for key in texts[lang]))
    assert missing == [], f"{plugin.name}: not in its i18n.json {missing}"
    core = {lang: json.loads((_CORE_TEXTS / f"{lang}.json").read_text(encoding="utf-8")) for lang in ("de", "en")}
    shared = keys - {f"{plugin.name}.{key}" for key in own}
    not_core = sorted(key for key in shared for lang in ("de", "en") if key not in core[lang])
    assert not_core == [], f"{plugin.name}: neither its own nor a text of the core {not_core}"


def test_plugin_text_fills_values_and_counts_like_the_core_t(tmp_path: Path) -> None:
    """``plugin_base.plugin_text``: a plugin's text with its values; with ``count`` the core's plural rule
    (``i18n.plural_key``: the key for one, ``<key>_plural`` for any other number) and ``{count}`` filled."""
    from aifred.lib.i18n import plural_key
    from aifred.lib.plugin_base import plugin_text

    (tmp_path / "i18n.json").write_text(json.dumps({
        "hello": {"de": "Hallo {name}", "en": "Hello {name}"},
        "files": {"de": "{count} Datei in {where}", "en": "{count} file in {where}"},
        "files_plural": {"de": "{count} Dateien in {where}", "en": "{count} files in {where}"},
    }), encoding="utf-8")
    assert plugin_text(tmp_path, "hello", "en", name="Ada") == "Hello Ada"
    assert plugin_text(tmp_path, "files", "de", count=1, where="X") == "1 Datei in X"
    assert plugin_text(tmp_path, "files", "de", count=0, where="X") == "0 Dateien in X"
    assert plugin_text(tmp_path, "files", "en", count=3, where="X") == "3 files in X"
    assert [plural_key("k", n) for n in (0, 1, 2)] == ["k_plural", "k", "k_plural"]


@pytest.mark.parametrize(("ui_language", "expected"), [("en", "Hello Ada"), ("de", "Hallo Ada"), ("auto", "Hallo Ada")])
def test_plugin_text_without_a_language_speaks_the_ui_language_like_t(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ui_language: str, expected: str,
) -> None:
    """``lang`` None is the UI language, resolved as ``t()`` does it (``TranslationManager.resolve_lang``: "auto"
    reads as German): a plugin needs no language helper of its own (5c-4: the player had one, Vigilantia called
    ``resolve_lang`` at every text)."""
    from aifred.lib import i18n
    from aifred.lib.plugin_base import plugin_text

    (tmp_path / "i18n.json").write_text(json.dumps({"hello": {"de": "Hallo {name}", "en": "Hello {name}"}}),
                                        encoding="utf-8")
    monkeypatch.setattr(i18n, "get_language", lambda: ui_language)
    assert plugin_text(tmp_path, "hello", name="Ada") == expected
    assert plugin_text(tmp_path, "hello", None, name="Ada") == expected
