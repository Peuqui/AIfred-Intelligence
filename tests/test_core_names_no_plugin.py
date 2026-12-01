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
from pathlib import Path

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

# Names the core's interface still carries, each with its reason. The list only shrinks: a name that no longer occurs
# must leave it (test below), so a plugin that has moved out cannot come back unnoticed.
STILL_NAMED = {
    # Moves out with its code in a later package (Peuqui 30.11.2026: real plugins).
    "vigilantia": "5c: Vigilantia's page, its components and texts",
    # Core by decision (Peuqui 30.11.2026), although its code is a plugin folder.
    "horarium": "Horarium is core: the jobs page and its texts",
    # Found when the check was built (5a), not yet judged: the plugin's name is also an ordinary word or another
    # thing's name (a sandbox in the chat, research, the workspace, a sub-agent's transcript, Nextcloud as a document
    # source, a calculator in a tier's description).
    "sandbox": "open: ordinary word in chat and file view texts",
    "research": "open: ordinary word, vllm-research in tests",
    "workspace": "open: ordinary word in texts",
    "subagent": "open: the core's subagent_transcript_* texts",
    "nextcloud": "open: the document source key nextcloud_files in FileBrowser and its test",
    "calculator": "open: the tier description tier_0_desc",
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


def _naming(names: set[str], files: list[Path] | None = None) -> list[str]:
    lowered = {name.lower() for name in names}
    return [str(path) for path in (_interface_files() if files is None else files)
            if any(name in path.read_text(encoding="utf-8").lower() for name in lowered)]


def test_the_core_interface_names_no_plugin() -> None:
    plugins = _tool_plugin_names()
    assert {"narrator", "audio_player", "vigilantia"} <= plugins.keys()
    naming = {plugin: _naming(names) for plugin, names in plugins.items() if plugin not in STILL_NAMED}
    assert {plugin: files for plugin, files in naming.items() if files} == {}


def test_the_list_of_names_still_carried_only_shrinks() -> None:
    plugins = _tool_plugin_names()
    assert STILL_NAMED.keys() <= plugins.keys()
    gone = sorted(plugin for plugin in STILL_NAMED if not _naming(plugins[plugin]))
    assert gone == [], f"no longer named by the core's interface, take them off STILL_NAMED: {gone}"



# ── The core's code: its text, comments and docstrings included ──────────────────────────────────────────────────
# Names the core's Python code (aifred/lib/**/*.py) still carries, each with its reason and, as of the check's making
# (Paket 5a, 01.12.2026), the number of files. Like STILL_NAMED, the list only shrinks.
STILL_NAMED_IN_CODE = {
    # Moves out with its code in a later package (Peuqui 30.11.2026: real plugins).
    "vigilantia": "5c: Vigilantia's code still in the core (lib/vigilantia.py, camera_utils, its data in config.py, …), "
                  "53 files at the rename (5c-3; before it the plugin's name was the ordinary word vision)",
    # Core by decision (Peuqui 30.11.2026), although its code is a plugin folder.
    "horarium": "Horarium is core: scheduler, cron, jobs API, plan records, 8 files",
    # Found when the check was built (5a), not yet judged. An ordinary word or a core package of the same name:
    "research": "open: the core's research package (lib/research) and the word, 17 files",
    "sandbox": "open: the core's sandbox (lib/sandbox.py, its output folder) and the word, 27 files",
    "workspace": "open: the word for the documents folder, 12 files",
    "subagent": "open: lib/subagent_run.py (core of delegate_task and task plans) names the plugin, 4 files",
    # Comments and docstrings that name the plugin whose helper a core module is, or give it as an example:
    "bible": "open: config.py (separate corpora), reference_lookup.py, plugin_base.py, 3 files",
    "judaica": "open: config.py (DOCUMENT_SEARCH_SEPARATE_CORPORA), reference_lookup.py, document_store.py, 3 files",
    "epim": "open: security.py (tier examples), tool_args.py, markdown_render.py, firebird_embedded.py, …, 9 files",
    "nextcloud": "open: document sources (file_areas.py, source_ops.py, api/documents.py), tool_args.py, …, 5 files",
    "google_suite": "open: plugin_base.py, plugin_modules.py, 2 files",
    "calculator": "open: security.py (tier examples), 1 file",
}


def _core_code() -> list[Path]:
    return sorted(LIB.rglob("*.py"))


def test_the_core_code_names_no_plugin() -> None:
    plugins = _tool_plugin_names()
    naming = {plugin: _naming(names, _core_code()) for plugin, names in plugins.items() if plugin not in STILL_NAMED_IN_CODE}
    assert {plugin: files for plugin, files in naming.items() if files} == {}


def test_the_list_of_names_still_in_the_core_code_only_shrinks() -> None:
    plugins = _tool_plugin_names()
    assert STILL_NAMED_IN_CODE.keys() <= plugins.keys()
    gone = sorted(plugin for plugin in STILL_NAMED_IN_CODE if not _naming(plugins[plugin], _core_code()))
    assert gone == [], f"no longer named by the core's code, take them off STILL_NAMED_IN_CODE: {gone}"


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
# Plugins whose code still names others, with the reason. Like STILL_NAMED, the list only shrinks.
STILL_NAMING_PLUGINS: dict[str, str] = {}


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
    naming = {folder.name: found for folder in folders if folder.name not in STILL_NAMING_PLUGINS
              if (found := _foreign_plugin_names(folder, names))}
    assert naming == {}


def test_the_list_of_plugins_still_naming_others_only_shrinks() -> None:
    folders = {folder.name: folder for folder in _plugin_folders()}
    names = {_plugin_name(folder) for folder in folders.values()}
    assert STILL_NAMING_PLUGINS.keys() <= folders.keys()
    gone = sorted(name for name in STILL_NAMING_PLUGINS if not _foreign_plugin_names(folders[name], names))
    assert gone == [], f"no longer naming other plugins, take them off STILL_NAMING_PLUGINS: {gone}"


# ── Core → Vigilantia at the places 5c-2a moved to hooks ───────────────────────────────────────────────────────────
# Vigilantia's code still lies in aifred/lib until it moves into its plugin; these core places reach it only through
# hooks now (on_startup, on_shutdown, gpu_release_items, upload_folders, tool_bubble). The modules they imported
# before:
VIGILANTIA_MODULES_LEFT = ("camera_utils", "face_crop_store", "vision_filters", "vision_watcher", "vision_snap",
                           "vision_autostart")
HOOKED_PLACES = ("server_startup.py", "api/gpu.py", "upload_files.py", "vision_utils.py", "message_processor.py",
                 "llm_pipeline.py", "bubble.py")


def test_the_places_moved_to_hooks_import_no_vigilantia_module() -> None:
    trees = dict(_lib_modules())
    importing = {
        place: found for place in HOOKED_PLACES
        if (found := sorted(name for name in _imported_modules(place, trees[place])
                            if any(name == f"aifred.lib.{module}" or name.startswith(f"aifred.lib.{module}.")
                                   for module in VIGILANTIA_MODULES_LEFT)))
    }
    assert importing == {}



# ── Core → a plugin's tool by name (5c-2c) ─────────────────────────────────────────────────────────────────────────
# A string in the core's code that is the name of a plugin's tool is a special case for that plugin, as tight as its
# name (5c-2c: the Recensio censor kept the camera plugin's analyze tool to look at screenshots; the core's own
# ``describe_image`` does that now). A plugin's tools are the descriptions in its ``prompts/tools/``.

# Strings that are a tool's name and an ordinary word of the core, with the reason:
ORDINARY_TOOL_WORDS = {"rename": "the file operation of the file browser, the agents and the document sources"}
# (core file, tool) pairs still there, with the reason. The list only shrinks.
STILL_NAMING_PLUGIN_TOOLS = {
    ("config.py", "calculate"): "open: RECENSIO_CENSOR_TOOLS, the censor's tools of other plugins",
    ("config.py", "execute_code"): "open: RECENSIO_CENSOR_TOOLS",
    ("config.py", "list_files"): "open: RECENSIO_CENSOR_TOOLS",
    ("config.py", "read_file"): "open: RECENSIO_CENSOR_TOOLS",
    ("config.py", "render_html"): "open: RECENSIO_CENSOR_TOOLS",
    ("config.py", "search_in_file"): "open: RECENSIO_CENSOR_TOOLS",
    ("config.py", "web_fetch"): "open: RECENSIO_CENSOR_TOOLS",
    ("config.py", "web_search"): "open: RECENSIO_CENSOR_TOOLS",
    ("job_notes.py", "read_file"): "open: a job's notes are read and written with the workspace's tools",
    ("job_notes.py", "write_file"): "open: a job's notes are read and written with the workspace's tools",
    ("llm_pipeline.py", "web_fetch"): "open: the turn's sources block follows the fetched pages",
}


def _plugin_tool_names() -> set[str]:
    return {path.stem for path in PLUGINS.glob("*/*/prompts/tools/*.txt")}


def _core_naming_plugin_tools() -> set[tuple[str, str]]:
    tools = _plugin_tool_names() - ORDINARY_TOOL_WORDS.keys()
    return {(relative, node.value) for relative, tree in _lib_modules() for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in tools}


def test_the_core_code_names_no_tool_of_a_plugin() -> None:
    assert {"vigilantia_analyze", "vigilantia_capture", "web_fetch"} <= _plugin_tool_names()
    assert _core_naming_plugin_tools() - STILL_NAMING_PLUGIN_TOOLS.keys() == set()


def test_the_list_of_plugin_tools_the_core_still_names_only_shrinks() -> None:
    gone = sorted(STILL_NAMING_PLUGIN_TOOLS.keys() - _core_naming_plugin_tools())
    assert gone == [], f"no longer named by the core's code, take them off STILL_NAMING_PLUGIN_TOOLS: {gone}"


# ── The alert bus and the channels know no camera (5c-2c) ──────────────────────────────────────────────────────────
# A producer (Vigilantia's code, still in aifred/lib) hands the bus a neutral alert: text, attachments with their own
# labels, a gallery, its own describer. Neither the bus nor a channel reaches into the camera's modules or speaks its
# words (before: the bus described a cluster and wrote into the camera's store, the channels labelled films by lens).
# The modules of Vigilantia: everything named so, except ``vision_utils``, the core's helpers of image files and upload
# paths (URL ↔ file, what a channel may attach), which the chat uses as much.
CORE_IMAGE_HELPERS = {"vision_utils"}
ALERT_CORE = ("alert_bus.py", "envelope.py")


def _vigilantia_module(name: str) -> bool:
    module = name.removeprefix("aifred.lib.").split(".")[0]
    return (name.startswith("aifred.lib.") and module not in CORE_IMAGE_HELPERS
            and module.startswith(("vision_", "camera_", "face_", "frame_", "reolink", "vigilantia")))


def test_the_alert_bus_imports_no_vigilantia_module() -> None:
    trees = dict(_lib_modules())
    importing = {place: found for place in ALERT_CORE
                 if (found := sorted(name for name in _imported_modules(place, trees[place]) if _vigilantia_module(name)))}
    assert importing == {}


def test_no_channel_imports_a_vigilantia_module() -> None:
    importing: list[str] = []
    for folder in sorted((PLUGINS / "channels").iterdir()):
        if not (folder / "__init__.py").exists():
            continue
        for path in sorted(folder.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = _imported_modules(str(path.relative_to(PLUGINS)), tree, ("aifred", "plugins"))
            importing += [f"{path.relative_to(PLUGINS)}: {name}" for name in names if _vigilantia_module(name)]
    assert importing == []


def test_the_alert_bus_has_no_word_of_the_camera() -> None:
    """No string of the bus is the camera's producer name or one of its alert categories (a special case for it)."""
    from aifred.plugins.tools.vigilantia.config import VIGILANTIA_PLUGIN
    from aifred.plugins.tools.vigilantia.vision_alerts import VISION_RULE_CATEGORIES

    words = {VIGILANTIA_PLUGIN, *VISION_RULE_CATEGORIES}
    tree = dict(_lib_modules())["alert_bus.py"]
    naming = sorted({node.value for node in ast.walk(tree)
                     if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in words})
    assert naming == []
