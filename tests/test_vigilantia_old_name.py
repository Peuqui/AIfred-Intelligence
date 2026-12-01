"""The camera plugin is ``vigilantia`` since Paket 5c-3 (01.12.2026), its data lie under ``data/vigilantia/``. "Vision"
stays the word of the core for the image model (the Vision-LLM, the agent ``vision``, ``vision_routing`` …), so this
check does not ban the word: it bans the old plugin's name where it meant the plugin (its folder and package, its
switch, the producer of its alerts, its tools, its API and page paths) and its old data places. Only the one-time move
(scripts/migrate_vision_to_vigilantia.py) still knows them; tests and the documentation are not read."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIGRATION = ROOT / "scripts" / "migrate_vision_to_vigilantia.py"
GENERATED = ROOT / "frontend" / "src" / "api" / "schema.d.ts"

# Each pattern with a line it caught before the rename (the check would be blind without them).
OLD_PLUGIN = {
    "the old data folder": (r"""DATA_DIR\s*/\s*["']vision["']|\bdata/vision\b""",
                            'DEFAULT_DB_PATH = DATA_DIR / "vision" / "vision.db"'),
    "the old database file": (r"\bvision\.db\b", "Path(...) / \"data\" / \"vision\" / \"vision.db\""),
    "the live view's old settings file": (r"\bvision_preview\.json\b", 'DATA_DIR / "vision_preview.json"'),
    "the old plugin folder or package": (
        r"""plugins[/.]tools[/.]vision\b|["']tools["']\s*/\s*["']vision["']""",
        'Path(__file__).resolve().parents[1] / "plugins" / "tools" / "vision" / "settings.json"'),
    "the plugin's switch by its old name": (r"""(is_plugin_enabled|toolOn)\(\s*["']vision["']""",
                                            'plugin_enabled=is_plugin_enabled("vision"),'),
    "the page's plugin by its old name": (r"""plugin:\s*["']vision["']""",
                                          '{ path: "/vision", meta: { plugin: "vision", whileOff: x } }'),
    "the producer by its old name": (r"""producer\s*(==|=|:)\s*["']vision["']""", 'producer="vision",'),
    "a tool by its old name": (
        (r"(?<![\w.])vision_(list_sources|rescan_sources|capture|analyze|enroll_face|start_watch|stop_watch"
         r"|list_active_watches|query_events)(?![\w.])"),
        '"vision_analyze",'),
    "an API or page path by its old name": (
        r"""["'`#]/vision(/|\b)|api/vision/|\b(api|apiUrl|send)(<[^>]*>)?\(\s*["'`]vision/""",
        'api<CasusRecent>("vision/casus/recent")'),
}

# Where a pattern may stand although it is no old name: the core's prompt folder of the image model
# (prompts/<lang>/vision/…, loaded as "vision/<name>") and the agent "vision" in its route.
ALLOWED = re.compile(r"""["'`]vision/(default_question|task_|sandbox_screenshot|image_|alert_description)"""
                     r"""|/agents/vision\b|["'`]/agents/["'`]?""")


def _files() -> list[Path]:
    globs = [("aifred", ("*.py", "*.json", "*.txt", "*.ts", "*.vue")), ("frontend/src", ("*.ts", "*.vue")),
             ("scripts", ("*",)), ("prompts", ("*.txt", "*.md"))]
    found = [path for folder, patterns in globs for pattern in patterns for path in (ROOT / folder).rglob(pattern)
             if path.is_file() and "node_modules" not in path.parts and "__pycache__" not in path.parts]
    return sorted({*found, ROOT / "data" / "agents.json"} - {MIGRATION, GENERATED})


def _hits(text: str) -> list[str]:
    return [what for what, (pattern, _example) in OLD_PLUGIN.items()
            if any(not ALLOWED.search(line) for line in text.splitlines() if re.search(pattern, line))]


def test_every_pattern_catches_its_old_line() -> None:
    assert [what for what, (_pattern, example) in OLD_PLUGIN.items() if what not in _hits(example)] == []


def test_the_core_s_image_model_words_are_no_hit() -> None:
    lines = ['load_prompt("vision/default_question")', 'PROMPTS_DIR / lang / "vision" / "vision_continuous.txt"',
             'from .vision_capture import output_chain', 'agent == "vision"', '"backend_models": {"vision": ""}',
             'api(`agents/vision/choices`)']
    assert {line: _hits(line) for line in lines} == {line: [] for line in lines}


def test_nothing_names_the_old_plugin_or_its_data() -> None:
    naming = {path.relative_to(ROOT).as_posix(): hits for path in _files()
              if (hits := _hits(path.read_text(encoding="utf-8", errors="replace")))}
    assert naming == {}


def test_the_old_plugin_folder_holds_no_plugin() -> None:
    assert not (ROOT / "aifred" / "plugins" / "tools" / "vision" / "__init__.py").exists()
    assert (ROOT / "aifred" / "plugins" / "tools" / "vigilantia" / "__init__.py").exists()
