"""The Vue app shell under /api/app/: colours and UI texts from their single sources, reachable
before the login; everything else stays behind the login cookie."""

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from aifred.lib.api.app import api_app
from aifred.theme import COLORS, fold_mark_css

I18N_DIR = Path(__file__).resolve().parents[1] / "aifred" / "lib" / "i18n"
PLUGINS_DIR = Path(__file__).resolve().parents[1] / "aifred" / "plugins" / "tools"


def test_theme_carries_every_colour_without_login() -> None:
    response = TestClient(api_app).get("/app/theme.css")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")
    for name, value in COLORS.items():
        assert f"--aifred-{name.replace('_', '-')}: {value};" in response.text


def test_theme_carries_the_one_fold_mark() -> None:
    """Every collapsible of the interface folds with the same mark (Peuqui 04.12.2026): it comes with the theme, the
    chat export takes the same file."""
    css = TestClient(api_app).get("/app/theme.css").text
    assert fold_mark_css() in css and "summary::before" in fold_mark_css() and ".fold-chevron" in fold_mark_css()


def test_theme_carries_every_plugins_own_colours_under_its_name() -> None:
    """A plugin's colours come from its theme.json as ``--<plugin>-<name>``, next to the core's (Vigilantia: the zone
    mask's), whether the plugin is on or off."""
    css = TestClient(api_app).get("/app/theme.css").text
    colours = json.loads((PLUGINS_DIR / "vigilantia" / "theme.json").read_text(encoding="utf-8"))
    assert colours and set(colours).isdisjoint(COLORS)
    for name, value in colours.items():
        assert f"--vigilantia-{name.replace('_', '-')}: {value};" in css


def _themed(root: Path, name: str, colours: str | None, *, off: bool = False) -> None:
    folder = root / "tools" / name
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text("")
    if colours is not None:
        (folder / "theme.json").write_text(colours)
    if off:
        (folder / ".disabled").write_text("")


def _theme_with(root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    from aifred.lib import plugin_registry

    monkeypatch.setattr(plugin_registry, "_plugins_root", lambda: root)
    monkeypatch.setattr(plugin_registry, "_theme_css", None)
    return TestClient(api_app).get("/app/theme.css").text


def test_a_plugin_off_or_missing_leaves_the_core_theme_as_it_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Off, its colours still come (like its texts: an open page keeps its stylesheet); missing, none; the core's
    colours stand the same in both."""
    from aifred.theme import css_variables

    _themed(tmp_path, "sleepy", json.dumps({"glow": "#123456"}), off=True)
    off = _theme_with(tmp_path, monkeypatch)
    assert css_variables() in off and "--sleepy-glow: #123456;" in off
    (tmp_path / "empty" / "tools").mkdir(parents=True)
    missing = _theme_with(tmp_path / "empty", monkeypatch)
    assert css_variables() in missing and "--sleepy-" not in missing


@pytest.mark.parametrize("broken", [
    json.dumps({"glow": "red; } body { display: none"}),          # a value that would break out of the block
    json.dumps({"Glow": "#123456"}),                              # a name of no CSS variable form
    "{ not json",
])
def test_a_broken_plugins_colours_are_left_out_and_logged_once(
    broken: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aifred.lib import logging_utils

    _themed(tmp_path, "fine", json.dumps({"glow": "rgba(1, 2, 3, 0.5)"}))
    _themed(tmp_path, "lonely", broken)
    logged: list[str] = []
    monkeypatch.setattr(logging_utils, "log_exception", lambda message, error: logged.append(message))
    css = _theme_with(tmp_path, monkeypatch)
    plugins_part = css.replace(fold_mark_css(), "")      # the core's fold mark has a display: none of its own
    assert "--fine-glow: rgba(1, 2, 3, 0.5);" in css and "--lonely-" not in css and "display: none" not in plugins_part
    assert TestClient(api_app).get("/app/theme.css").text == css     # read once
    assert len(logged) == 1 and "lonely" in logged[0] and "theme.json" in logged[0]


def test_ui_texts_are_the_json_files_and_the_plugins_own_without_login() -> None:
    """The core's texts as they are, every tool plugin's own (its i18n.json) under "<plugin>.<key>", nothing else."""
    client = TestClient(api_app)
    for lang in ("de", "en"):
        response = client.get(f"/app/i18n/{lang}")
        assert response.status_code == 200
        texts = response.json()
        core = json.loads((I18N_DIR / f"{lang}.json").read_text(encoding="utf-8"))
        plugins = {
            f"{folder.name}.{key}": entry[lang]
            for folder in sorted(PLUGINS_DIR.iterdir()) if (folder / "__init__.py").exists() and not folder.name.startswith("_")
            for key, entry in json.loads((folder / "i18n.json").read_text(encoding="utf-8")).items()
        }
        assert texts == {**core, **plugins}
        assert len(texts) == len(core) + len(plugins)
    assert client.get("/app/i18n/de").json()["narrator.voice_row"] == "Vorleser"


def test_no_core_key_has_a_dot_so_no_plugin_text_can_hide_one() -> None:
    """A plugin's texts come as "<plugin>.<key>" (plugin_registry.plugin_ui_texts): with no dot in a core key, the two
    can never collide."""
    for lang in ("de", "en"):
        dotted = sorted(key for key in json.loads((I18N_DIR / f"{lang}.json").read_text(encoding="utf-8")) if "." in key)
        assert dotted == [], (lang, dotted)


def _plugin(root: Path, name: str, i18n: str) -> None:
    folder = root / "tools" / name
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text("")
    (folder / "i18n.json").write_text(i18n)


@pytest.mark.parametrize("broken", [
    json.dumps({"greeting": {"de": "Hallo"}}),                    # a language missing
    json.dumps({"greeting": {"de": "Hallo", "en": ""}}),          # an empty text
    "{ not json",                                                 # no JSON at all
])
def test_a_broken_plugins_texts_are_left_out_and_logged_once(
    broken: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One broken plugin must not keep the interface (its login comes after the texts) from loading: its texts are
    left out, the others and the core's come; the log names it, once (the texts are read once per language)."""
    from aifred.lib import logging_utils, plugin_registry

    _plugin(tmp_path, "fine", json.dumps({"greeting": {"de": "Hallo", "en": "Hello"}}))
    _plugin(tmp_path, "lonely", broken)
    monkeypatch.setattr(plugin_registry, "_plugins_root", lambda: tmp_path)
    monkeypatch.setattr(plugin_registry, "_ui_texts", {})
    logged: list[str] = []
    monkeypatch.setattr(logging_utils, "log_exception", lambda message, error: logged.append(message))
    client = TestClient(api_app)
    for _ in range(2):
        response = client.get("/app/i18n/en")
        assert response.status_code == 200
        assert response.json()["fine.greeting"] == "Hello"
        assert not any(key.startswith("lonely.") for key in response.json())
        assert response.json()["nav_chat"]
    assert len(logged) == 1 and "lonely" in logged[0] and "i18n.json" in logged[0]


def test_unknown_language_is_404() -> None:
    assert TestClient(api_app).get("/app/i18n/xx").status_code == 404


def test_the_shell_exemption_does_not_open_other_routes() -> None:
    client = TestClient(api_app)
    assert client.get("/settings").status_code == 403
    assert client.get("/application").status_code == 403   # only the /app/ folder is exempt
