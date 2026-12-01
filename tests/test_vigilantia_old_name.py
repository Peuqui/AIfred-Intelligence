"""The camera plugin is ``vigilantia`` since Paket 5c-3 (01.12.2026), its data lie under ``data/vigilantia/``. "Vision"
stays the word of the core for the image model (the Vision-LLM, the agent ``vision``, ``vision_routing`` …), so this
check does not ban the word: it bans the old plugin's name where it meant the plugin (its folder and package, its
switch, the producer of its alerts, its tools, its API and page paths) and its old data places. Only the one-time move
(scripts/migrate_vision_to_vigilantia.py) and the documentation's sections on the move still know them; tests and the
documentation that is history are not read."""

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
    "the plugin's name": (r"""\bname\s*:\s*str\s*=\s*["']vision["']""", '    name: str = "vision"'),
    "the plugin's switch by its old name": (r"""\b\w*([Pp]lugin\w*|toolO(n|ff))\(\s*["']vision["']""",
                                            'plugin_enabled=is_plugin_enabled("vision"),'),
    "the plugin's switch, checked by an endpoint": (r"""\b\w*([Pp]lugin\w*|toolO(n|ff))\(\s*["']vision["']""",
                                                    '    require_plugin_enabled("vision")'),
    "the page's plugin by its old name": (r"""plugin:\s*["']vision["']|<\w+[^>]*\bname=["']vision["']""",
                                          '{ path: "/vision", meta: { plugin: "vision", whileOff: x } }'),
    "the page's gate by its old name": (r"""plugin:\s*["']vision["']|<\w+[^>]*\bname=["']vision["']""",
                                        '<PluginGate name="vision">'),
    "the producer by its old name": (r"""producer\s*(==|=|:)\s*["']vision["']""", 'producer="vision",'),
    "the channel by its old name": (
        r"""\bchannel\w*\s*(==|=|:)\s*["']vision["']|session_for_channel\(\s*["']vision["']""",
        'with session_scope(session_for_channel("vision", source_id)):'),
    "the channel compared by its old name": (
        r"""\bchannel\w*\s*(==|=|:)\s*["']vision["']|session_for_channel\(\s*["']vision["']""",
        '    if channel == "vision":'),
    "an alert rule by its old name": (
        r"""["']vision-(person|vehicle|animal|face_known|face_unsure|face_unknown|known|unsure|stranger)["']|vision-\{""",
        '{"rule_id": "vision-person", "producer": x}'),
    "a text key by the old name": (r"""\b(channel_label_vision|tool_vision_\w+)\b""", '  "channel_label_vision": "Vision",'),
    "a tool's status text by the old name": (r"""\b(channel_label_vision|tool_vision_\w+)\b""",
                                             '  "tool_vision_capture": "Aufnahme läuft …",'),
    "a tool by its old name": (
        (r"(?<![\w.])vision_(list_sources|rescan_sources|capture|analyze|enroll_face|start_watch|stop_watch"
         r"|list_active_watches|query_events)(?![\w.])"),
        '"vision_analyze",'),
    "an API or page path by its old name": (
        r"""["'`#]/vision(/|\b)|api/vision/|\b(api|apiUrl|send)(<[^>]*>)?\(\s*["'`]vision/""",
        'api<CasusRecent>("vision/casus/recent")'),
}

# What may stand in a line although a pattern would take it: the core's prompt folder of the image model
# (prompts/<lang>/vision/…, loaded as "vision/<name>"). Only this span is taken out of the line, not the line.
ALLOWED = re.compile(r"""["'`]vision/(default_question|task_|sandbox_screenshot|image_|alert_description)""")
# A section of the documentation whose heading names the move (Paket 5c-3) tells where the data lay before it.
MOVE_SECTION = "5c-3"
# Documentation that is history, kept as it was written.
HISTORY = ("docs/de/architecture/vue-migration/", "PLUGIN_REVIEW_", "INFRA_ENTSCHLACKUNG_", "TODO.md")


def _files() -> list[Path]:
    globs = [("aifred", ("*.py", "*.json", "*.txt", "*.ts", "*.vue")), ("frontend/src", ("*.ts", "*.vue")),
             ("scripts", ("*",)), ("prompts", ("*.txt", "*.md")), ("docs", ("*.md",)), (".", ("README*.md", "CLAUDE.md"))]
    found = [path for folder, patterns in globs for pattern in patterns
             for path in ((ROOT / folder).rglob(pattern) if folder != "." else ROOT.glob(pattern))
             if path.is_file() and "node_modules" not in path.parts and "__pycache__" not in path.parts]
    files = {*found, ROOT / "data" / "agents.json"} - {MIGRATION, GENERATED}
    return sorted(path for path in files if not any(mark in path.relative_to(ROOT).as_posix() for mark in HISTORY))


def _without_the_move_sections(text: str) -> str:
    """A Markdown text without its sections whose heading names the move, up to the next heading of their level."""
    kept, skipping = [], 0
    for line in text.splitlines():
        level = len(line) - len(line.lstrip("#")) if line.startswith("#") else 0
        if skipping and level and level <= skipping:
            skipping = 0
        if level and MOVE_SECTION in line:
            skipping = level
        if not skipping:
            kept.append(line)
    return "\n".join(kept)


def _hits(text: str) -> list[str]:
    lines = [ALLOWED.sub("", line) for line in text.splitlines()]
    return [what for what, (pattern, _example) in OLD_PLUGIN.items() if any(re.search(pattern, line) for line in lines)]


def test_every_pattern_catches_its_old_line() -> None:
    assert [what for what, (_pattern, example) in OLD_PLUGIN.items() if what not in _hits(example)] == []


def test_the_core_s_image_model_words_are_no_hit() -> None:
    lines = ['load_prompt("vision/default_question")', 'PROMPTS_DIR / lang / "vision" / "vision_continuous.txt"',
             'from .vision_capture import output_chain', 'agent == "vision"', '"backend_models": {"vision": ""}',
             'api(`agents/vision/choices`)', '<section class="vision-settings">', 'name="vision"',
             'agent: "vision", agent_display_name: "Vision"', 'channel_label_scheduler', 'chat_toolbar_help_vision']
    assert {line: _hits(line) for line in lines} == {line: [] for line in lines}


def test_nothing_names_the_old_plugin_or_its_data() -> None:
    naming = {path.relative_to(ROOT).as_posix(): hits for path in _files()
              if (hits := _hits(_without_the_move_sections(path.read_text(encoding="utf-8", errors="replace"))))}
    assert naming == {}


def test_the_old_plugin_folder_holds_no_plugin() -> None:
    assert not (ROOT / "aifred" / "plugins" / "tools" / "vision" / "__init__.py").exists()
    assert (ROOT / "aifred" / "plugins" / "tools" / "vigilantia" / "__init__.py").exists()
