"""The Vue app shell under /api/app/: colours and UI texts from their single sources, reachable
before the login; everything else stays behind the login cookie."""

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from aifred.lib.api.app import api_app
from aifred.theme import COLORS

I18N_DIR = Path(__file__).resolve().parents[1] / "aifred" / "lib" / "i18n"
PLUGINS_DIR = Path(__file__).resolve().parents[1] / "aifred" / "plugins" / "tools"


def test_theme_carries_every_colour_without_login() -> None:
    response = TestClient(api_app).get("/app/theme.css")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/css")
    for name, value in COLORS.items():
        assert f"--aifred-{name.replace('_', '-')}: {value};" in response.text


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


def test_a_plugin_text_under_a_core_key_is_an_error_not_a_silent_overwrite(monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import plugin_registry

    monkeypatch.setattr(plugin_registry, "plugin_ui_texts", lambda lang: {"nav_chat": "Plaudern", "x.y": "z"})
    with pytest.raises(RuntimeError, match="nav_chat"):
        TestClient(api_app).get("/app/i18n/de")


def test_a_plugin_text_missing_in_the_language_is_a_packaging_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from aifred.lib import plugin_registry

    plugin = tmp_path / "tools" / "lonely"
    plugin.mkdir(parents=True)
    (plugin / "__init__.py").write_text("")
    (plugin / "i18n.json").write_text(json.dumps({"greeting": {"de": "Hallo"}}))
    monkeypatch.setattr(plugin_registry, "_plugins_root", lambda: tmp_path)
    assert plugin_registry.plugin_ui_texts("de") == {"lonely.greeting": "Hallo"}
    with pytest.raises(RuntimeError, match=r"lonely/i18n.json → greeting\[en\]"):
        plugin_registry.plugin_ui_texts("en")


def test_unknown_language_is_404() -> None:
    assert TestClient(api_app).get("/app/i18n/xx").status_code == 404


def test_the_shell_exemption_does_not_open_other_routes() -> None:
    client = TestClient(api_app)
    assert client.get("/settings").status_code == 403
    assert client.get("/application").status_code == 403   # only the /app/ folder is exempt
