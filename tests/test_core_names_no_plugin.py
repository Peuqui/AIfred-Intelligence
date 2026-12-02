"""Kern → Plugin ist verboten (CLAUDE.md, Plugin-Atomarität): Der Kern (``aifred/lib``, seine Texte in
``aifred/lib/i18n``, das Frontend in ``frontend/src``) importiert kein Plugin, kennt keinen Sonderfall für die Kennung
eines Kanals und nennt weder in der Oberfläche noch im Text seines Codes (Kommentare eingeschlossen) ein Tool-Plugin.
Was ein Plugin beiträgt, meldet es über einen Hook oder bringt es in seinem eigenen Ordner mit. Plugin → Plugin ist
ebenso verboten: Kein Plugin importiert ein anderes, weder sein Python noch seine Oberfläche; was eines vom anderen
braucht, geht über eine Schnittstelle des Kerns. Jede Stelle schlägt hier an."""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parent.parent / "aifred" / "lib"
CHANNEL_PLUGINS = Path(__file__).resolve().parent.parent / "aifred" / "plugins" / "channels"

CHANNEL_ID = "freeecho2"


def _lib_modules() -> list[tuple[str, ast.Module]]:
    return [(str(path.relative_to(LIB)), ast.parse(path.read_text(encoding="utf-8"))) for path in sorted(LIB.rglob("*.py"))]


def _imported_modules(relative: str, tree: ast.Module, root: tuple[str, ...] = ("aifred", "lib")) -> list[str]:
    """Every module an import in the file names, relative imports resolved to ``aifred.…`` (``relative``: the file's
    path below the package ``root``)."""
    package = [*root, *Path(relative).parent.parts]
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            names.append(".".join([*base, *([node.module] if node.module else [])]))
    return names


def test_no_core_module_imports_a_plugin() -> None:
    importing = sorted(
        relative for relative, tree in _lib_modules()
        if any(name == "aifred.plugins" or name.startswith("aifred.plugins.") for name in _imported_modules(relative, tree))
    )
    assert importing == [], importing


def test_the_import_check_sees_relative_imports() -> None:
    """The check above resolves ``from ..plugins…`` (the form the core used) to ``aifred.plugins``."""
    tree = ast.parse("from ..plugins.channels.freeecho2_channel import _devices\nfrom ...plugins import x\n")
    assert _imported_modules("message_processor.py", tree)[0] == "aifred.plugins.channels.freeecho2_channel"
    assert _imported_modules("api/announce.py", tree)[1] == "aifred.plugins"


def test_no_core_module_has_a_special_case_for_the_echo_channel() -> None:
    """No string in the core's code is the channel's id (a comparison, a prefix, a ``require_channel_on`` …)."""
    naming = sorted(
        relative for relative, tree in _lib_modules()
        if any(isinstance(node, ast.Constant) and isinstance(node.value, str) and CHANNEL_ID in node.value
               for node in ast.walk(tree))
    )
    assert naming == [], naming


def _channel_names() -> set[str]:
    """Every channel plugin's name: its folder is ``<name>_channel`` (``BaseChannel._settings_path``)."""
    return {path.name.removesuffix("_channel") for path in CHANNEL_PLUGINS.glob("*_channel") if path.is_dir()}


def test_no_core_module_has_a_special_case_for_any_channel() -> None:
    """No string in the core's code is a channel's name: a channel's tier, owner check, rate limit and recipients
    are the channel's to report (``BaseChannel.default_tier``, ``is_owner``, ``default_rate_limit``,
    ``recipient_from_mapping``, ``fallback_recipient``), the core keeps no table keyed by channel."""
    names = _channel_names()
    assert {"email", "telegram", "discord", "ai_connect", "freeecho2"} <= names
    naming = sorted(
        relative for relative, tree in _lib_modules()
        if any(isinstance(node, ast.Constant) and node.value in names for node in ast.walk(tree))
    )
    assert naming == [], naming


def test_the_core_texts_name_no_plugin() -> None:
    """The core's UI texts neither carry a plugin's own texts nor point to one (the device, its plugin)."""
    for language in ("de", "en"):
        texts: dict[str, str] = json.loads((LIB / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
        naming = sorted(key for key, text in texts.items() if any(word in text for word in ("FreeEcho", "Echo Dot", "Puck", "puck")))
        assert naming == [], (language, naming)


# ── The interface: the frontend's own code and the core's texts ──────────────────────────────────────────────────
# A plugin's page, its parts of core pages and its texts live in its own folder (frontend/src/lib/pluginFrontends.ts,
# GET /app/i18n/{lang}); the core's interface names none of them, neither by folder nor by display name.

FRONTEND_SRC = Path(__file__).resolve().parent.parent / "frontend" / "src"
TOOL_PLUGINS = Path(__file__).resolve().parent.parent / "aifred" / "plugins" / "tools"
# Generated from the API's description (npm run api-types), which carries every plugin's endpoints and models.
GENERATED = {"api/schema.d.ts"}

# No exceptions: the core's interface names no plugin. The list of names it still carried shrank to nothing (Paket 6b took
# sandbox, research, subagent, nextcloud and calculator off; Paket 7, 01.12.2026, horarium: its chat tools are core,
# lib/horarium_tools.py, its folder is gone).
#
# A plugin's name is taken from its folder (``_tool_plugin_names``), so a core name is no plugin name: the document
# tools were the plugin "workspace" and the chat tools of the jobs the plugin "horarium" until 01.12.2026; with their
# folders gone the words (the workspace of the agents, CUDA's workspace; the Horarium, the core's jobs) are not checked
# and need no exception. Should a plugin of such a name come back, every place would show up.

# Foreign words: a phrase that spells a plugin's name but is another thing, each with the reason. It is taken out of a
# file's text before the search, in its narrowest form (the word with what makes it the foreign thing), never the bare
# word: the plugin's name in any other form is still found.
FOREIGN_PHRASES = {
    "sandbox": (
        re.compile(r'\bsandbox(?:="|", "| )allow-scripts'),
        ("the HTML attribute and the CSP directive sandbox with its value allow-scripts, how a page runs isolated "
         "(config.PAGE_CSP, formatting.build_output_iframe, markdown.ts and its test), not the code plugin"),
    ),
}


def _tool_plugin_names() -> dict[str, set[str]]:
    """Each tool plugin's folder name with the names it is shown by (``plugin_display_name``, both languages)."""
    names: dict[str, set[str]] = {}
    for folder in sorted(TOOL_PLUGINS.iterdir()):
        if not (folder / "__init__.py").exists() or folder.name.startswith("_"):
            continue
        shown = json.loads((folder / "i18n.json").read_text(encoding="utf-8"))["plugin_display_name"]
        names[folder.name] = {folder.name, *shown.values()}
    return names


def _interface_files() -> list[Path]:
    code = [path for path in sorted(FRONTEND_SRC.rglob("*")) if path.is_file() and str(path.relative_to(FRONTEND_SRC)) not in GENERATED]
    return [*code, *sorted((LIB / "i18n").glob("*.json"))]


def _without_foreign_phrases(text: str) -> str:
    for pattern, _reason in FOREIGN_PHRASES.values():
        text = pattern.sub("", text)
    return text


def _naming(names: set[str], files: list[Path] | None = None) -> list[str]:
    lowered = {name.lower() for name in names}
    return [str(path) for path in (_interface_files() if files is None else files)
            if any(name in _without_foreign_phrases(path.read_text(encoding="utf-8").lower()) for name in lowered)]


def test_a_foreign_phrase_hides_only_itself() -> None:
    """The exception takes out the attribute and the directive with their value, not the plugin's name in another form
    (the folder, URLs, keys and comments that named it before 6b)."""
    foreign = ['<iframe sandbox="allow-scripts">', 'PAGE_CSP = "sandbox allow-scripts"',
               'node.setAttribute("sandbox", "allow-scripts")']
    assert ["sandbox" in _without_foreign_phrases(text.lower()) for text in foreign] == [False] * len(foreign)
    named = ["data/sandbox_output", "/_upload/sandbox_output/", "`sandbox-${id}`", '"sandbox"', "leads_outside_sandbox",
             "a page opens sandboxed", 'ADD_ATTR: ["target", "sandbox"]', "sandbox allow-forms", "SANDBOX_HTML_URL: "]
    assert ["sandbox" in _without_foreign_phrases(text.lower()) for text in named] == [True] * len(named)


def test_the_core_interface_names_no_plugin() -> None:
    plugins = _tool_plugin_names()
    assert {"narrator", "audio_player", "vigilantia"} <= plugins.keys()
    naming = {plugin: _naming(names) for plugin, names in plugins.items()}
    assert {plugin: files for plugin, files in naming.items() if files} == {}


# ── The core's code: its text, comments and docstrings included ──────────────────────────────────────────────────
# The core's Python code (aifred/lib/**/*.py) names no plugin, without exceptions. The list of names it still carried
# shrank to nothing: Paket 6a (01.12.2026) took research, bible, judaica, epim, nextcloud, google_suite and calculator
# off (moved into their plugins, a hook, neutral comments), Paket 6b sandbox (the session's output folder is
# lib/chat_output.py, data/chat_output; the file browser's keys area_not_folder and leads_outside_area; the CSP
# directive and the iframe attribute are foreign phrases above) and subagent (task_run_transcript_*,
# shared/task_run_frame and task_run_task), Paket 7 horarium (its chat tools are core, lib/horarium_tools.py).


def _core_code() -> list[Path]:
    return sorted(LIB.rglob("*.py"))


def test_the_core_code_names_no_plugin() -> None:
    plugins = _tool_plugin_names()
    assert {"narrator", "audio_player", "vigilantia"} <= plugins.keys()
    naming = {plugin: _naming(names, _core_code()) for plugin, names in plugins.items()}
    assert {plugin: files for plugin, files in naming.items() if files} == {}


# ── The core's tool prompts (01.12.2026) ─────────────────────────────────────────────────────────────────────────
# What the core's tools tell the model (descriptions and parameters in prompts/tools/, the instructions of the core's
# groups in prompts/<lang>/<area>/, core_tool_groups) names no plugin: before, search_documents named the Bible and
# Judaica corpora and the Nextcloud source itself; the folders now come from the plugins (separate_document_folders).
# Not the whole prompts/ tree: the agents' and shared prompts use some names as ordinary words (a pastor's Bible in
# prompts/en/pater, "well-researched" in shared/).
PROMPTS = Path(__file__).resolve().parent.parent / "prompts"


def _core_tool_prompts() -> list[Path]:
    from aifred.lib.core_tool_groups import CORE_TOOL_GROUPS

    areas = [path for group in CORE_TOOL_GROUPS if group.instructions_area
             for path in PROMPTS.glob(f"*/{group.instructions_area}/*")]
    return sorted(path for path in [*(PROMPTS / "tools").iterdir(), *areas] if path.is_file())


def test_the_core_tool_prompts_name_no_plugin() -> None:
    files = _core_tool_prompts()
    assert {"search_documents.txt", "search_documents.params.json", "_intro.txt", "describe_image.txt",
            "horarium_create.txt", "horarium_list+horarium_update.txt"} <= {path.name for path in files}
    naming = {plugin: found for plugin, names in _tool_plugin_names().items() if (found := _naming(names, files))}
    assert naming == {}


# ── Plugin → Plugin: no plugin imports another ─────────────────────────────────────────────────────────────────────
# A plugin may be off or missing; one that imports another would break with it (Peuqui 30.11.2026: what one needs of
# another goes over a hook or an interface of the core that knows no plugin, e.g. lib/media_library.py).

PLUGINS = Path(__file__).resolve().parent.parent / "aifred" / "plugins"


def _plugin_folders() -> list[Path]:
    return sorted(folder for kind in ("tools", "channels") for folder in (PLUGINS / kind).iterdir()
                  if (folder / "__init__.py").exists() and not folder.name.startswith("_"))


def _foreign_plugin_imports(folder: Path) -> list[str]:
    """``file: module`` for every import in the plugin's Python that names another plugin (absolute or relative)."""
    own = f"aifred.plugins.{folder.parent.name}.{folder.name}"
    found: list[str] = []
    for path in sorted(folder.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for name in _imported_modules(str(path.relative_to(PLUGINS)), tree, ("aifred", "plugins")):
            if name.startswith("aifred.plugins") and name != own and not name.startswith(own + "."):
                found.append(f"{path.relative_to(PLUGINS)}: {name}")
    return found


# An import or a dynamic import() in the plugin's frontend files: the module it names.
_TS_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(\s*|^\s*import\s+)["']([^"']+)["']""", re.MULTILINE)


def _foreign_frontend_imports(folder: Path) -> list[str]:
    """``file: specifier`` for every import of the plugin's frontend that leads into another plugin's folder."""
    found: list[str] = []
    for path in sorted([*folder.rglob("*.ts"), *folder.rglob("*.vue")]):
        for specifier in _TS_IMPORT.findall(path.read_text(encoding="utf-8")):
            if specifier.startswith("."):
                target = (path.parent / specifier).resolve()
                if not target.is_relative_to(folder) and target.is_relative_to(PLUGINS):
                    found.append(f"{path.relative_to(PLUGINS)}: {specifier}")
            elif "plugins/" in specifier:
                found.append(f"{path.relative_to(PLUGINS)}: {specifier}")
    return found


def test_no_plugin_imports_another_plugin() -> None:
    folders = _plugin_folders()
    assert {"audio_player", "freeecho2_channel", "narrator"} <= {folder.name for folder in folders}
    foreign = [entry for folder in folders for entry in [*_foreign_plugin_imports(folder), *_foreign_frontend_imports(folder)]]
    assert foreign == [], foreign


def test_the_plugin_import_check_sees_both_kinds_of_imports() -> None:
    """The checks above resolve a plugin's relative import to ``aifred.plugins.…`` and see a frontend import that leaves
    the plugin's folder; the plugin's own modules and the core (``@core``, ``....lib``) do not count."""
    tree = ast.parse("from ...channels.freeecho2_channel import x\nfrom ....lib import config\nfrom . import api\n")
    assert _imported_modules("tools/audio_player/__init__.py", tree, ("aifred", "plugins")) == [
        "aifred.plugins.channels.freeecho2_channel", "aifred.lib", "aifred.plugins.tools.audio_player",
    ]
    source = 'import A from "./A.vue";\nimport { b } from "@core/lib/b";\nconst C = () => import("../../narrator/frontend/C.vue");\n'
    assert _TS_IMPORT.findall(source) == ["./A.vue", "@core/lib/b", "../../narrator/frontend/C.vue"]


# ── Plugin → Plugin by name: no plugin's code has a special case for another ────────────────────────────────────────
# A string in a plugin's code that is another plugin's name ("freeecho2", "telegram", "vigilantia") or one of its targets
# ("freeecho2:…") is a special case for that plugin, a coupling as tight as an import (Befund R1 of 5b: the player
# chose its target by channel names). What a plugin needs to know of another, the other reports through the core
# (e.g. ``AudioOutputChannel.target_for``). Comments, docstrings and prompts may still mention another plugin.

# Names that are also an ordinary word of a plugin's data, with the reason (they are not checked as exact strings):
ORDINARY_WORDS = {"email": "the vCard and iCal field of the contact and calendar plugins"}
def _plugin_name(folder: Path) -> str:
    return folder.name.removesuffix("_channel") if folder.parent.name == "channels" else folder.name


def _foreign_plugin_names(folder: Path, names: set[str]) -> list[str]:
    """``file:line: string`` for every string constant of the plugin's code that is another plugin's name or a target
    of it (``<name>:…``)."""
    others = names - {_plugin_name(folder)}
    found: list[str] = []
    for path in sorted(folder.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            text = node.value
            if (text in others and text not in ORDINARY_WORDS) or any(text.startswith(f"{other}:") for other in others):
                found.append(f"{path.relative_to(PLUGINS)}:{node.lineno}: {text!r}")
    return found


def test_no_plugin_names_another_plugin_in_its_code() -> None:
    folders = _plugin_folders()
    names = {_plugin_name(folder) for folder in folders}
    naming = {folder.name: found for folder in folders if (found := _foreign_plugin_names(folder, names))}
    assert naming == {}


# ── Core → a plugin's tool by name (5c-2c) ─────────────────────────────────────────────────────────────────────────
# A string in the core's code that is the name of a plugin's tool is a special case for that plugin, as tight as its
# name (5c-2c: the Recensio censor kept the camera plugin's analyze tool to look at screenshots; the core's own
# ``describe_image`` does that now). A plugin's tools are the descriptions in its ``prompts/tools/``. The last
# exceptions went on 01.12.2026: a job's notes (lib/job_notes.py) are read and written with read_file and write_file,
# which are core tools again (lib/document_tools.py).


def _plugin_tool_names() -> set[str]:
    return {path.stem for path in PLUGINS.glob("*/*/prompts/tools/*.txt")}


def _core_naming_plugin_tools() -> set[tuple[str, str]]:
    tools = _plugin_tool_names()
    return {(relative, node.value) for relative, tree in _lib_modules() for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in tools}


def test_the_core_code_names_no_tool_of_a_plugin() -> None:
    assert {"vigilantia_analyze", "vigilantia_capture", "web_fetch"} <= _plugin_tool_names()
    assert _core_naming_plugin_tools() == set()


# What the core's prompts tell a model names no plugin's tool either (6b, 01.12.2026): the frame of a task run, a job's
# notes and a plan's part named delegate_task, execute_code and web_fetch; with the plugin off the model was sent to a
# tool it does not have. They now say what kind of tool (one for delegating, one that runs code, one that fetches web
# pages). An agent's own files (the folder of its identity, e.g. hal/: HAL's identity names render_html) are its own,
# like its tools; every other prompt file is the core's (shared/, scheduler/, task_plan/, vision/, utility/, debate/,
# agent-template/, tools/, document_tools/ …).
AGENTS_FILE = Path(__file__).resolve().parent.parent / "data" / "agents.json"


def _agent_folders() -> set[str]:
    agents = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))["agents"]
    return {Path(agent["prompts"]["identity"]).parts[0] for agent in agents.values() if "identity" in agent["prompts"]}


def _core_prompts() -> list[Path]:
    """Every prompt file (``.txt``, ``.json``) under prompts/ but the agents' own folders (``prompts/<lang>/<agent>/``)."""
    own = _agent_folders()
    return sorted(path for path in PROMPTS.rglob("*") if path.is_file() and path.suffix in (".txt", ".json")
                  and not (len(parts := path.relative_to(PROMPTS).parts) > 2 and parts[1] in own))


def test_the_core_prompts_name_no_tool_of_a_plugin() -> None:
    assert {"hal", "aifred", "codine"} <= _agent_folders()
    files = {str(path.relative_to(PROMPTS)) for path in _core_prompts()}
    assert {"de/shared/task_run_frame.txt", "en/task_plan/part.txt", "de/scheduler/notes_data.txt"} <= files
    assert "de/hal/identity.txt" not in files
    tool = re.compile(r"\b(" + "|".join(sorted(map(re.escape, _plugin_tool_names()))) + r")\b")
    naming = sorted({f"{path.relative_to(PROMPTS)}: {name}" for path in _core_prompts()
                     for name in tool.findall(path.read_text(encoding="utf-8"))})
    assert naming == []


# ── The alert bus knows no camera (5c-2c) ────────────────────────────────────────────────────────────────────────
# A producer (Vigilantia, a plugin since 5c-4) hands the bus a neutral alert: text, attachments with their own labels, a
# gallery, its own describer. The bus speaks none of the camera's words (before: it described a cluster and wrote into
# the camera's store). That neither the bus nor a channel imports the plugin, the checks above see.
ALERT_CORE = ("alert_bus.py", "envelope.py")


def test_the_alert_bus_has_no_word_of_the_camera() -> None:
    """No string of the bus or its envelope is the camera's producer name or one of its alert categories (a special
    case for it)."""
    from aifred.plugins.tools.vigilantia.config import VIGILANTIA_PLUGIN
    from aifred.plugins.tools.vigilantia.vision_alerts import VISION_RULE_CATEGORIES

    words = {VIGILANTIA_PLUGIN, *VISION_RULE_CATEGORIES}
    trees = dict(_lib_modules())
    naming = sorted({f"{place}: {node.value}" for place in ALERT_CORE for node in ast.walk(trees[place])
                     if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in words})
    assert naming == []


# ── The core's colours (aifred/theme.py) hold no plugin's (5c-5) ───────────────────────────────────────────────────
# A plugin brings its colours in its folder (theme.json, served as --<plugin>-<name>); theme.py is the core's alone.
# Before, it held the zone mask's colours of the camera plugin.
THEME = Path(__file__).resolve().parent.parent / "aifred" / "theme.py"
CAMERA_WORDS = ("kamera", "camera", "zone", "vigilantia", "casus", "personarium")


def test_the_core_theme_holds_no_plugins_colours() -> None:
    from aifred.theme import COLORS

    text = THEME.read_text(encoding="utf-8").lower()
    assert [word for word in CAMERA_WORDS if word in text] == []
    plugin_colours = {name for path in TOOL_PLUGINS.glob("*/theme.json")
                      for name in json.loads(path.read_text(encoding="utf-8"))}
    assert plugin_colours & COLORS.keys() == set()


# ── Beyond aifred/lib (Paket 8a, 02.12.2026) ───────────────────────────────────────────────────────────────────────
# The checks above read aifred/lib, the frontend and the core's prompts. A final review found plugins named where none
# of them looked: the search keys of the research plugin printed by aifred/__init__.py, a core text only a plugin used,
# Google's sign-in in lib/oauth, the reading proxy of the web search in config.py. The three checks below see them.

ROOT = Path(__file__).resolve().parent.parent
CORE_AIFRED = ROOT / "aifred"


def _core_aifred_files() -> list[Path]:
    """Every file of the core's package: aifred/ without its plugins (``__init__.py``, ``server.py``, ``theme.py``,
    ``backends/``, ``lib/``)."""
    return sorted(path for path in CORE_AIFRED.rglob("*") if path.is_file() and "__pycache__" not in path.parts
                  and path.relative_to(CORE_AIFRED).parts[0] != "plugins")


def _tree_files(*folders: str) -> list[Path]:
    return sorted(path for folder in folders for path in (ROOT / folder).rglob("*")
                  if path.is_file() and "__pycache__" not in path.parts)


def _text(path: Path) -> str:
    """The file's text; a binary file (an image, a compiled module) has none."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return ""


def _found(names: dict[str, str], files: list[Path]) -> list[str]:
    """``file: name (owner)`` for every name (→ the plugin it belongs to) that stands in a file as a word of its own."""
    patterns = {name: re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])") for name in names}
    return [f"{path.relative_to(ROOT)}: {name} ({names[name]})" for path in files for name, pattern in patterns.items()
            if pattern.search(_text(path))]


# a) A plugin's environment variables: what its code reads from or sets in the environment (os.getenv,
# os.environ.get/setdefault/[…], env_int; a library's variable the plugin sets is the plugin's too) and the keys of its
# settings form (CredentialField.env_key). The core neither reads nor names them, in its package, its interface, its
# helpers, its units, its containers or its .env.example. A plugin may use what the core declares: the settings the core
# reads in its configuration (aifred/lib/config.py, the one place of the core's settings) and the few variables of the
# process the core and plugins share (SHARED_ENVIRONMENT). Not "every name the core reads": the core reading a plugin's
# key elsewhere (aifred/__init__.py read BRAVE_API_KEY and TAVILY_API_KEY) is the finding.
ENV_READERS = {"getenv", "env_int", "env_list"}
CORE_CONFIG = LIB / "config.py"
SHARED_ENVIRONMENT = {
    "AIFRED_CLI_MODE": "the core's switch for a helper outside the server (logging_utils): a plugin's script sets it "
                       "before it imports aifred",
    "HOME": "the user's home of the process, nobody's setting",
    "PATH": "the program search path of the process, nobody's setting",
}


def _is_environ(node: ast.expr) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "environ") or (isinstance(node, ast.Name) and node.id == "environ")


def _environment_names(path: Path) -> set[str]:
    """The environment variables the module reads or sets by a literal name."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str):
            function = node.func
            if (isinstance(function, ast.Name) and function.id in ENV_READERS) or (
                    isinstance(function, ast.Attribute) and (function.attr in ENV_READERS or (
                        function.attr in ("get", "pop", "setdefault") and _is_environ(function.value)))):
                names.add(node.args[0].value)
        elif isinstance(node, ast.Subscript) and _is_environ(node.value) and isinstance(node.slice, ast.Constant) \
                and isinstance(node.slice.value, str):
            names.add(node.slice.value)
    return names


def _plugin_environment() -> dict[str, str]:
    """Every environment variable a plugin reads, sets or offers in its form → the plugin, without the core's settings
    (config.py) and the shared variables of the process."""
    from aifred.lib import plugin_registry

    owned: dict[str, str] = {}
    for folder in _plugin_folders():
        for path in folder.rglob("*.py"):
            owned |= dict.fromkeys(_environment_names(path), folder.name)
    for plugin in [*plugin_registry.tool_plugins_on_or_off(), *plugin_registry.all_channels().values()]:
        folder_name = type(plugin).__module__.split(".")[3]  # aifred.plugins.<kind>.<folder>[.<module>]
        owned |= dict.fromkeys((field.env_key for field in getattr(plugin, "credential_fields", None) or []), folder_name)
    core_settings = _environment_names(CORE_CONFIG)
    return {name: owner for name, owner in owned.items() if name not in core_settings and name not in SHARED_ENVIRONMENT}


def _core_environment_files() -> list[Path]:
    interface = [path for path in sorted(FRONTEND_SRC.rglob("*")) if path.is_file()
                 and str(path.relative_to(FRONTEND_SRC)) not in GENERATED]
    return [*_core_aifred_files(), *interface, *_tree_files("scripts", "systemd", "docker"), ROOT / ".env.example"]


def test_the_core_names_no_environment_variable_of_a_plugin() -> None:
    names = _plugin_environment()
    assert {"TAVILY_API_KEY", "BRAVE_API_KEY", "NEXTCLOUD_URL", "TELEGRAM_BOT_TOKEN"} <= names.keys()
    assert names["TAVILY_API_KEY"] == "research" and names["TELEGRAM_BOT_TOKEN"] == "telegram_channel"
    assert {"AIFRED_CLI_MODE", "MESSAGE_HUB_OWNER"} & names.keys() == set()  # shared; a core setting (config.py)
    assert {"OPENCV_FFMPEG_CAPTURE_OPTIONS", "FIREBIRD"} <= names.keys()  # a library's variables a plugin sets
    assert _found(names, _core_environment_files()) == []


def test_the_environment_check_sees_every_way_of_reading(tmp_path: Path) -> None:
    path = tmp_path / "probe.py"
    path.write_text('import os\nfrom os import environ\nos.getenv("A")\nos.environ.get("B", "")\nos.environ["C"]\n'
                    'environ["D"]\nenv_int("E", 1)\nos.environ.setdefault("F", "1")\n', encoding="utf-8")
    path.write_text(path.read_text(encoding="utf-8") + 'os.environ["G"] = "x"\n', encoding="utf-8")
    assert _environment_names(path) == {"A", "B", "C", "D", "E", "F", "G"}


# b) A core text only a plugin uses belongs in the plugin's i18n.json (Paket 8a moved tool_search, tool_code_* and
# error_announcement_not_delivered): a key the plugin names literally — ``t("key")``, a ``UserError`` without
# ``catalog`` (its text is ``error_<key>``), ``t("key")`` in its frontend — that no file of the core names literally and
# no key the core builds (CORE_KEY_PREFIXES) covers.
CORE_KEY_PREFIXES = {
    # The words of the core's interface of a document source: a source (a plugin's files) raises
    # ``DocumentSourceError``/``UserError`` with them, the documents page shows them; the interface is the core's even
    # while one plugin alone uses a word of it.
    "error_source_": "lib/document_sources: the vocabulary of DocumentSourceError",
}
_TS_TEXT = re.compile(r"""\bt\(\s*["'`]([a-z0-9_]+)["'`]""")


def _user_error_classes() -> set[str]:
    """``UserError`` and every class that derives from it, in the core and the plugins."""
    bases: dict[str, set[str]] = {}
    for path in CORE_AIFRED.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef):
                bases.setdefault(node.name, set()).update(
                    base.id if isinstance(base, ast.Name) else getattr(base, "attr", "") for base in node.bases)
    errors = {"UserError"}
    while grown := {name for name, of in bases.items() if name not in errors and of & errors}:
        errors |= grown
    return errors


def _texts_a_plugin_names(path: Path, errors: set[str]) -> set[str]:
    if path.suffix != ".py":
        return set(_TS_TEXT.findall(path.read_text(encoding="utf-8")))
    keys: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)):
            continue
        function = node.func
        name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
        if name == "t":
            keys.add(node.args[0].value)
        elif name in errors and not any(keyword.arg == "catalog" for keyword in node.keywords):
            keys.add(f"error_{node.args[0].value}")
    return keys


def _core_code_text() -> str:
    code = [path for path in _core_aifred_files() if path.suffix == ".py"]
    code += [path for path in sorted(FRONTEND_SRC.rglob("*")) if path.suffix in (".ts", ".vue")
             and str(path.relative_to(FRONTEND_SRC)) not in GENERATED]
    return "\n".join(path.read_text(encoding="utf-8") for path in code)


def _core_names_text(key: str, code: str) -> bool:
    if re.search(rf"""["'`]{re.escape(key)}["'`]""", code):
        return True
    raised = key.removeprefix("error_")
    return raised != key and re.search(rf"""["']{re.escape(raised)}["']""", code) is not None


def _core_texts_only_plugins_use() -> dict[str, list[str]]:
    core_keys = set(json.loads((LIB / "i18n" / "de.json").read_text(encoding="utf-8")))
    errors = _user_error_classes()
    used: dict[str, list[str]] = {}
    for folder in _plugin_folders():
        for path in sorted([*folder.rglob("*.py"), *folder.rglob("*.ts"), *folder.rglob("*.vue")]):
            for key in _texts_a_plugin_names(path, errors) & core_keys:
                used.setdefault(key, []).append(str(path.relative_to(PLUGINS)))
    code = _core_code_text()
    return {key: places for key, places in sorted(used.items())
            if not _core_names_text(key, code) and not key.startswith(tuple(CORE_KEY_PREFIXES))}


def test_no_core_text_is_only_a_plugins() -> None:
    assert _core_texts_only_plugins_use() == {}


def test_the_text_check_sees_what_a_plugin_names(tmp_path: Path) -> None:
    """A plugin's ``t()``, its refusal without ``catalog`` (the core's ``error_<key>``) and its frontend's ``t()``;
    a refusal with ``catalog`` is the plugin's own text."""
    path = tmp_path / "probe.py"
    path.write_text('t("a_key")\nMissing("gone", x=1)\nConflict("own", catalog=PLUGIN_DIR)\n', encoding="utf-8")
    assert _texts_a_plugin_names(path, _user_error_classes()) == {"a_key", "error_gone"}
    assert _TS_TEXT.findall('t("ok_key")\nt(`tick`)') == ["ok_key", "tick"]
    assert {"DocumentSourceError", "Missing", "UpstreamFailed"} <= _user_error_classes()


# d) Foreign names: what only a plugin knows of the world (a provider, a service, a protocol, a device, its display
# name as a channel) stands in its folder's ``foreign_names.json``; the core names none of them, case-sensitive as a word
# of its own. Not plain words ("Google", "email"): the browser's dictation of the core sends speech to Google.
FOREIGN_NAMES_FILE = "foreign_names.json"


def _foreign_names() -> dict[str, str]:
    """Every name a plugin lists → the plugin."""
    return {name: folder.name for folder in _plugin_folders() if (folder / FOREIGN_NAMES_FILE).exists()
            for name in json.loads((folder / FOREIGN_NAMES_FILE).read_text(encoding="utf-8"))}


def _core_files_for_foreign_names() -> list[Path]:
    """The core's package, its interface, its prompts, its helpers, units and containers and its .env.example (the
    helpers, units and containers since the installation of a plugin's services lives in the plugin, Paket 8c)."""
    interface = [path for path in sorted(FRONTEND_SRC.rglob("*")) if path.is_file()
                 and str(path.relative_to(FRONTEND_SRC)) not in GENERATED]
    return [*_core_aifred_files(), *interface, *_core_prompts(), *_tree_files("scripts", "systemd", "docker"),
            ROOT / ".env.example"]


def test_a_plugins_foreign_names_stand_in_the_plugin() -> None:
    """A name a plugin lists is its own: it stands in the plugin's folder (a stale entry would check nothing)."""
    names = _foreign_names()
    assert {"Brave", "Tavily", "SearXNG", "r.jina.ai", "googleapis", "DeepL", "Telegram", "FreeEcho"} <= names.keys()
    missing = [f"{owner}: {name}" for name, owner in names.items()
               if not _found({name: owner}, [path for path in _plugin_folder(owner).rglob("*") if path.is_file()
                                             and path.name != FOREIGN_NAMES_FILE])]
    assert missing == []


def _plugin_folder(name: str) -> Path:
    return next(folder for folder in _plugin_folders() if folder.name == name)


def test_the_core_names_no_foreign_name_of_a_plugin() -> None:
    assert _found(_foreign_names(), _core_files_for_foreign_names()) == []


def test_a_foreign_name_is_found_only_as_a_word(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    names = {"Brave": "research", "r.jina.ai": "research"}
    path = tmp_path / "probe.txt"
    path.write_text("bravely, Braveheart, xr.jina.ai.de", encoding="utf-8")
    assert _found(names, [path]) == []
    path.write_text("Brave Search via https://r.jina.ai/x", encoding="utf-8")
    assert len(_found(names, [path])) == 2


# c) The import check above, for the core outside aifred/lib (Paket 8a): the package's own modules (aifred/*.py,
# aifred/backends) and the helper scripts (scripts/). A helper that needs a plugin's machinery lives in the plugin's
# scripts/ folder (Paket 8a moved build_bible, the Judaica helpers and scan_loudness there).
def _core_modules_outside_lib() -> list[tuple[str, ast.Module]]:
    """``relative path below aifred/`` (or ``scripts/…``) with its tree, for every module of the core outside lib."""
    modules = [*sorted(CORE_AIFRED.glob("*.py")), *sorted((CORE_AIFRED / "backends").rglob("*.py"))]
    found = [(str(path.relative_to(CORE_AIFRED)), ast.parse(path.read_text(encoding="utf-8"))) for path in modules]
    found += [(str(path.relative_to(ROOT)), ast.parse(path.read_text(encoding="utf-8")))
              for path in sorted((ROOT / "scripts").rglob("*.py"))]
    return found


def test_no_core_module_outside_lib_imports_a_plugin() -> None:
    modules = _core_modules_outside_lib()
    assert {"server.py", "backends/tool_loop.py", "scripts/bibliothek_server.py"} <= {relative for relative, _ in modules}
    importing = sorted(
        relative for relative, tree in modules
        if any(name == "aifred.plugins" or name.startswith("aifred.plugins.")
               for name in _imported_modules(relative, tree, ("aifred",)))
    )
    assert importing == [], importing


def test_the_import_check_outside_lib_sees_relative_imports() -> None:
    """``from .plugins…`` in aifred/*.py and ``from ..plugins…`` in aifred/backends resolve to ``aifred.plugins``."""
    assert _imported_modules("server.py", ast.parse("from .plugins.tools import research\n"), ("aifred",)) == [
        "aifred.plugins.tools"]
    assert _imported_modules("backends/tool_loop.py", ast.parse("from ..plugins import x\n"), ("aifred",)) == [
        "aifred.plugins"]
