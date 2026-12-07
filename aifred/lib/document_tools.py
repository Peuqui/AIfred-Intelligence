"""The core's tools for the documents folder (``data/documents``) and its search index (ChromaDB).

Files: list, read (PDF pages, Office text, images for the vision tools), write, patch, search in a file, create
folders, copy, move, rename, delete. Index: index a file, search the documents, list what is indexed and what lost its
file, the collections' statistics and clearing one. Core since 01.12.2026 (Peuqui: files are a basic function the core
needs in many places: a job's notes, the file browser, a task's transcripts, pictures from files for ``describe_image``,
a reviewer's checking tools); until then a plugin that could be switched off. With every plugin off they are there, in
the owner's contexts only (``security.in_owner_context``).

What the model reads lives as files beside the other core tools: the descriptions and parameters in
``prompts/tools/``, the instructions per granted tool in ``prompts/<lang>/document_tools/``. The group, its texts
and where it is read: ``core_tool_groups.DOCUMENTS``.
"""

import asyncio
import json
from collections.abc import AsyncGenerator
from pathlib import Path, PurePosixPath
from typing import Any

from . import file_manager as fm
from . import turn_files
from .bubble import KIND_DOCUMENT_PAGES, BubbleArtifact
from .chat_output import OUTPUT_HTML_URL_MARKER
from .config import (
    DOCUMENT_ALLOWED_EXTENSIONS,
    DOCUMENT_SEARCH_DISTANCE_STRONG,
    DOCUMENTS_DIR,
    PROJECT_ROOT,
    READ_FILE_CHUNK_THRESHOLD_KB,
    READ_MEMORY_GUARD_BYTES,
)
from .function_calling import Tool
from .i18n import t
from .line_window import line_range
from .logging_utils import log_message
from .message_builder import image_marker
from .pdf_pages import page_selection, render_scanned_pages
from .plugin_base import PluginContext, load_tool_description, load_tool_parameters
from .security import (
    TIER_READONLY,
    TIER_WRITE_DATA,
    TIER_WRITE_SYSTEM,
    in_owner_context,
    retrieved_data_notice,
)
from .session_storage import get_session_entry, update_session_entry
from .upload_files import DOCUMENTS_URL
from .vision_utils import is_image_file

# What write_file adds to its result for an HTML page (embedded in the chat): prompts/tools/<this>.txt, for the model.
HTML_EMBEDDED_NOTE = "write_file_html_embedded"
# Where search_documents' description and its folder parameter say which folders a search without a folder leaves out.
SEPARATE_CORPORA_KEY = "SEPARATE_CORPORA"
SEPARATE_CORPORA_PLACEHOLDER = "{" + SEPARATE_CORPORA_KEY + "}"


def _follow_entry(session_id: str, old_rel: str, new_rel: str) -> None:
    """A file or folder moved: the session's entry goes along when it is that file or lies in that folder, as the index
    does (under the old path it would name a file nothing shows any more)."""
    entry = get_session_entry(session_id)
    if entry is None or (entry != old_rel and not entry.startswith(f"{old_rel}/")):
        return
    moved = new_rel + entry.removeprefix(old_rel)
    update_session_entry(session_id, moved)
    turn_files.announce_entry(session_id, moved)


def _split_parent_leaf(rel_path: str) -> tuple[str, str]:
    """``"a/b/c.txt"`` → ``("a/b", "c.txt")`` — Parent + Leaf für die
    file_manager-Operationen, die beide getrennt validieren. Eine Wahrheit
    statt des früher 4× kopierten 3-Zeilen-Patterns."""
    parts = rel_path.strip("/").rsplit("/", 1)
    return ("", parts[0]) if len(parts) == 1 else (parts[0], parts[1])


def _container_text(file_path: Path) -> str | None:
    """Text of an Office/ODF file through the same parser the index uses
    (SSOT, document_store.PARSERS); None for every other format."""
    from .document_store import CONTAINER_FORMATS, PARSERS
    suffix = file_path.suffix.lower()
    if suffix not in CONTAINER_FORMATS:
        return None
    return PARSERS[suffix](file_path)


def _is_utf8_text(file_path: Path) -> bool:
    """Whether the file is text (valid UTF-8): what write_file may replace and patch_file may change."""
    try:
        file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _text_for_reading(file_path: Path) -> str:
    """What read_file shows of a file that is neither PDF nor image: an Office/ODF file's extracted text, any other
    file as text in its detected encoding. Runs in a worker thread: a large file took seconds on the event loop."""
    container_text = _container_text(file_path)
    if container_text is not None:
        return container_text
    try:
        return file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        import chardet
        raw = file_path.read_bytes()
        detected = chardet.detect(raw)
        return raw.decode(str(detected.get("encoding") or "utf-8"), errors="replace")


def _read_pdf(file_path: Path, pages: str, session_id: str) -> tuple[dict[str, Any], list[str]]:
    """Text of the selected PDF pages; pages without a text layer (scans) are
    rendered as images into the session's upload folder instead. Returns the
    result dict and the image URLs."""
    import pymupdf

    with pymupdf.open(str(file_path)) as doc:
        total_pages = len(doc)
        selected = page_selection(pages, total_pages) if pages else list(range(total_pages))
        text_parts: list[str] = []
        for index in selected:
            text = doc[index].get_text()
            if text.strip():
                text_parts.append(f"--- Page {index + 1} ---\n{text}")
        rendered, not_rendered = render_scanned_pages(doc, selected, file_path.stem, session_id)

    result: dict[str, Any] = {
        "filename": file_path.name,
        "type": "pdf",
        "total_pages": total_pages,
        "content": "\n\n".join(text_parts),
    }
    if rendered:
        result["image_pages"] = [{"page": page, "url": url} for page, url in rendered]
    if not_rendered:
        result["image_pages_not_rendered"] = not_rendered
    return result, [url for _page, url in rendered]


def _read_image(file_path: Path, session_id: str) -> tuple[dict[str, Any], list[str]]:
    """An image file from the documents folder, copied into the session's
    upload folder so the vision tools can look at it."""
    from .vision_utils import get_image_url, save_session_upload

    path = save_session_upload(
        file_path.read_bytes(), session_id, file_path.stem, file_path.suffix.lower().lstrip("."),
    )
    url = get_image_url(path)
    return {"filename": file_path.name, "type": "image", "image_url": url}, [url]


def separate_corpora_note() -> str:
    """The sentence on the folders a search without a folder leaves out, as the plugins report them
    (``document_store.separate_document_folder_owners``): the one source for search_documents' description, its folder
    parameter and its answer without hits. "" when no plugin reports one; the core names none of its own."""
    from .document_store import separate_document_folder_owners

    owners = separate_document_folder_owners()
    if not owners:
        return ""
    named = [f"'{folder}' ({name})" for folder, name in owners]
    if len(named) == 1:
        return f"The folder {named[0]} is a corpus of its own, searched only when named."
    return f"The folders {', '.join(named[:-1])} and {named[-1]} are corpora of their own, searched only when named."


def _with_space(sentence: str) -> str:
    """``sentence`` to follow another one: with a space before it, nothing for none."""
    return f" {sentence}" if sentence else ""


def _chroma_client():
    """ChromaDB-Client für die Admin-Tools — über die repo-weite
    Factory-SSOT (lib/chroma_client.py)."""
    from .chroma_client import chroma_client
    return chroma_client()


def document_tools(ctx: PluginContext) -> list[Tool]:
    """The tools for ``ctx``: all of them in an owner's context, none elsewhere. Which of them an agent gets, its
    tool list in agents.json decides (``agent_memory.prepare_agent_toolkit``)."""
    # The documents folder is the owner's (Peuqui 22.11.2026): a foreign sender, another assistant or a
    # webhook gets no tool that reads it.
    if not in_owner_context(ctx.source, ctx.trust):
        return []
    tools: list[Tool] = []

    # ============================================================
    # FILE SYSTEM TOOLS
    # ============================================================

    async def _list_files(subfolder: str = "") -> str:
        """List files in data/documents/ or a subfolder."""
        # SSOT: fm.list_directory (Hidden-Filter, is_dir-Check, Indexed-
        # Status) — keine zweite iterdir()-Implementierung hier. Im Thread: die Index-Abfrage
        # an ChromaDB hielt die Event-Loop 2,4 s an (04.12.2026).
        result = await asyncio.to_thread(fm.list_directory, subfolder)
        if not result.success:
            return json.dumps({"error": result.detail})

        # Pfad-Bezug ist IMMER die Dokumenten-Wurzel — genau das, was
        # read_file/write_file und die Dateiwerkzeuge der Plugins als Parameter erwarten
        # (Endlosschleifen-Bug "documents/documents" 2026-07-18).
        rel_dir = subfolder.strip("/")
        rel_prefix = f"{rel_dir}/" if rel_dir else ""

        entries = []
        for item in result.metadata.get("items", []):
            entry: dict[str, Any] = {"name": item["name"]}
            # Fertiger Pfad für die Datei-Tools — erspart dem Modell
            # das fehleranfällige Zusammensetzen aus Ordner + Name.
            entry["path"] = f"{rel_prefix}{item['name']}"
            if item["type"] == "folder":
                entry["type"] = "directory"
                entry["items"] = item.get("file_count", 0)
            else:
                entry["type"] = "file"
                entry["size"] = item.get("size", "")
                entry["extension"] = Path(item["name"]).suffix.lower()
                if item.get("indexed"):
                    entry["indexed"] = True
            entries.append(entry)

        log_message(f"📂 list_files: {rel_dir or '.'} ({len(entries)} entries)")
        return json.dumps(
            {"directory": rel_dir or ".", "entries": entries},
            ensure_ascii=False,
        )

    tools.append(Tool(
        name="list_files",
        checks_work=True,  # a reviewer keeps it (function_calling.Tool.checks_work)
        tier=TIER_READONLY,
        description=(
            load_tool_description(PROJECT_ROOT, "list_files")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "list_files"),
        executor=_list_files,
    ))

    async def _read_file(
        filename: str, pages: str = "", line_start: int | str = 0, line_end: int | str = 0,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Read a file from data/documents/. PDFs support page selection; text
        files and Office documents (extracted text) support line ranges.
        Scanned PDF pages and image files come back as image URLs (shown as
        thumbnails, kept in the llm_history) for the vision tools."""
        result, image_urls = await _read_file_result(filename, pages, line_start, line_end)
        if image_urls:
            yield {"artifacts": [BubbleArtifact(KIND_DOCUMENT_PAGES, {"urls": image_urls}).to_dict()]}
            yield {"note": image_marker(image_urls)}
        yield {"result": result}

    async def _read_file_result(
        filename: str, pages: str, line_start: int | str, line_end: int | str,
    ) -> tuple[str, list[str]]:
        """The tool result (JSON) and the image URLs it prepared."""
        file_path, error = fm.safe_resolve(filename)
        if error:
            return json.dumps({"error": str(error)}), []
        if not file_path or not file_path.exists():
            return json.dumps({"error": f"File not found: {filename}"}), []

        # Cap on file size: the whole file is loaded into RAM below, so a
        # very large file would blow the worker's memory. Point the model at
        # page/line ranges instead of failing opaquely.
        file_size = file_path.stat().st_size
        if file_size > READ_MEMORY_GUARD_BYTES:
            return json.dumps({
                "error": (
                    f"File too large ({round(file_size / 1024 / 1024, 1)} MB, "
                    f"limit {READ_MEMORY_GUARD_BYTES // 1024 // 1024} MB). "
                    "Use 'pages' (PDF) or 'line_start'/'line_end' (text, Office) to read a range."
                )
            }), []

        log_message(f"📄 read_file: {file_path.name}")

        try:
            if file_path.suffix.lower() == ".pdf":
                result, image_urls = await asyncio.to_thread(_read_pdf, file_path, pages, ctx.session_id)
                log_message(
                    f"  read_file: PDF {file_path.name} ({result['total_pages']} pages, "
                    f"{len(result['content'])} chars, {len(image_urls)} rendered)"
                )
            elif is_image_file(file_path):
                result, image_urls = await asyncio.to_thread(_read_image, file_path, ctx.session_id)
                log_message(f"  read_file: image {file_path.name} → {image_urls[0]}")
            else:
                all_text = await asyncio.to_thread(_text_for_reading, file_path)

                text, total_lines, range_info = line_range(all_text, int(line_start), int(line_end))

                log_message(f"  read_file: {file_path.name} ({range_info}, {len(text)} chars)")
                result = {
                    "filename": file_path.name,
                    "type": file_path.suffix.lower().lstrip("."),
                    "total_lines": total_lines,
                    "range": range_info,
                    "size_kb": round(file_path.stat().st_size / 1024, 1),
                    "content": text,
                }
                image_urls = []
        except Exception as e:  # noqa: BLE001 — the model sees the failure
            log_message(f"  read_file failed: {e}")
            return json.dumps({"error": f"Cannot read {filename}: {e}"}), []
        return json.dumps(result, ensure_ascii=False), image_urls

    tools.append(Tool(
        name="read_file",
        checks_work=True,  # a reviewer keeps it (function_calling.Tool.checks_work)
        tier=TIER_READONLY,
        description=load_tool_description(PROJECT_ROOT, "read_file")
        .replace("{CHUNK_THRESHOLD_KB}", str(READ_FILE_CHUNK_THRESHOLD_KB)),
        parameters=load_tool_parameters(PROJECT_ROOT, "read_file"),
        executor=_read_file,
        # A file's content is bulk in a sub-agent's transcript (a job's notes: 113 KB, in every part's bubble);
        # the call with the file name stays, the file itself can be opened (function_calling.Tool).
        transcript_without_result=True,
    ))

    def _embed_html_hint(file_path: Path, result_json: str) -> str:
        """HTML-Artefakte in derselben Chat-Bubble einbetten wie jede
        Seite, die ein Werkzeug erzeugt — die Pipeline parst
        `OUTPUT_HTML_URL_MARKER`-Zeilen aus dem Tool-Result und baut daraus
        ein iframe. URL geht über den vorhandenen /_upload/documents/
        static mount, kein Kopiervorgang nötig."""
        if file_path.suffix.lower() not in {".html", ".htm"}:
            return result_json
        # file_path is resolved (via fm.safe_resolve); use the resolved
        # base too, else a symlink in DATA_DIR makes relative_to raise.
        rel = file_path.relative_to(DOCUMENTS_DIR.resolve()).as_posix()
        return (
            f"{result_json}\n\n"
            f"{OUTPUT_HTML_URL_MARKER}{DOCUMENTS_URL}/{rel}\n\n"
            f"{load_tool_description(PROJECT_ROOT, HTML_EMBEDDED_NOTE)}"
        )

    async def _write_file(filename: str, content: str) -> str:
        """Write or overwrite a text file in data/documents/."""
        file_path, error = fm.safe_resolve(filename)
        if error:
            return json.dumps({"error": str(error)})
        if not file_path:
            return json.dumps({"error": f"Invalid path: {filename}"})

        # Any name: the content decides, not the suffix (Peuqui 04.12.2026; before only .txt/.md/.csv/.json/.xml/.html,
        # and an agent rewrote a .py by a script instead). Text never replaces a file that is not text (a
        # GLB, an Office file): it would be destroyed.
        if file_path.is_file() and not await asyncio.to_thread(_is_utf8_text, file_path):
            return json.dumps({"error": f"Cannot overwrite {filename}: it is not a text file"})

        result = await asyncio.to_thread(fm.write_file, filename, content)
        if not result.success:
            return json.dumps({"error": result.detail})

        size_kb = round(file_path.stat().st_size / 1024, 1)
        log_message(f"  write_file: {file_path.name} ({size_kb} KB)")
        result_json = json.dumps({
            "written": filename,
            "size_kb": size_kb,
            "chars": len(content),
        })
        return _embed_html_hint(file_path, result_json)

    tools.append(Tool(
        name="write_file",
        tier=TIER_WRITE_DATA,
        description=(
            load_tool_description(PROJECT_ROOT, "write_file")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "write_file"),
        executor=_write_file,
    ))

    async def _patch_file(
        filename: str, old_string: str, new_string: str, replace_all: bool = False
    ) -> str:
        """Replace an exact text passage in a file in data/documents/."""
        file_path, error = fm.safe_resolve(filename)
        if error:
            return json.dumps({"error": str(error)})
        if not file_path:
            return json.dumps({"error": f"Invalid path: {filename}"})

        # Any text file, whatever its suffix: the UTF-8 reading below refuses everything else (a GLB, an Office file,
        # whose read_file text written back would destroy it).
        if not file_path.is_file():
            return json.dumps({"error": f"File not found: {filename}"})
        if not old_string:
            return json.dumps({"error": "old_string must not be empty"})
        if old_string == new_string:
            return json.dumps({"error": "old_string and new_string are identical — nothing to patch"})

        try:
            content = await asyncio.to_thread(file_path.read_text, encoding="utf-8")
        except UnicodeDecodeError:
            return json.dumps({"error": f"File is not valid UTF-8 text: {filename}"})

        count = content.count(old_string)
        if count == 0:
            return json.dumps({
                "error": (
                    "old_string not found in the file. The file may have "
                    "changed — read the current content with read_file and "
                    "retry with an exact excerpt (whitespace matters)."
                )
            })
        if count > 1 and not replace_all:
            return json.dumps({
                "error": (
                    f"old_string matches {count} times — it must be unique. "
                    "Extend the excerpt with surrounding lines until it "
                    "matches exactly once, or pass replace_all=true to "
                    "deliberately replace every occurrence."
                )
            })

        replaced = count if replace_all else 1
        result = await asyncio.to_thread(
            fm.write_file, filename, content.replace(old_string, new_string, replaced)
        )
        if not result.success:
            return json.dumps({"error": result.detail})

        size_kb = round(file_path.stat().st_size / 1024, 1)
        log_message(
            f"  patch_file: {file_path.name} ({replaced} replacement(s), "
            f"{len(old_string)} -> {len(new_string)} chars, {size_kb} KB)"
        )
        result_json = json.dumps({
            "patched": filename,
            "replacements": replaced,
            "old_chars": len(old_string),
            "new_chars": len(new_string),
            "size_kb": size_kb,
        })
        return _embed_html_hint(file_path, result_json)

    tools.append(Tool(
        name="patch_file",
        tier=TIER_WRITE_DATA,
        description=load_tool_description(PROJECT_ROOT, "patch_file"),
        parameters=load_tool_parameters(PROJECT_ROOT, "patch_file"),
        executor=_patch_file,
    ))

    async def _search_in_file(
        filename: str, query: str, context_lines: int = 0
    ) -> str:
        """Find all lines containing a literal string in a file in data/documents/."""
        file_path, error = fm.safe_resolve(filename)
        if error:
            return json.dumps({"error": str(error)})
        if not file_path:
            return json.dumps({"error": f"Invalid path: {filename}"})
        if not file_path.is_file():
            return json.dumps({"error": f"File not found: {filename}"})
        if not query:
            return json.dumps({"error": "query must not be empty"})

        # Office/ODF: the same extracted text read_file returns, so the
        # line numbers of a hit fit read_file's line_start/line_end
        container_text = await asyncio.to_thread(_container_text, file_path)
        if container_text is not None:
            lines = container_text.splitlines()
        else:
            try:
                lines = (await asyncio.to_thread(file_path.read_text, encoding="utf-8")).splitlines()
            except UnicodeDecodeError:
                return json.dumps({
                    "error": f"File is not valid UTF-8 text: {filename} (for PDFs use read_file)"
                })

        context_lines = max(0, min(int(context_lines), 10))
        hit_numbers = [i for i, line in enumerate(lines, 1) if query in line]

        max_hits = 50
        shown: list[str] = []
        for n in hit_numbers[:max_hits]:
            start = max(1, n - context_lines)
            end = min(len(lines), n + context_lines)
            for k in range(start, end + 1):
                marker = ">" if k == n else " "
                shown.append(f"{marker}{k}: {lines[k - 1]}")
            if context_lines and n != hit_numbers[:max_hits][-1]:
                shown.append("---")

        result: dict[str, Any] = {
            "file": filename,
            "total_matches": len(hit_numbers),
            "total_lines": len(lines),
        }
        if not hit_numbers:
            result["hint"] = "No match. Search is literal and case-sensitive."
        elif len(hit_numbers) > max_hits:
            result["truncated_to"] = max_hits
        if shown:
            return json.dumps(result) + "\n\n" + "\n".join(shown)
        return json.dumps(result)

    tools.append(Tool(
        name="search_in_file",
        checks_work=True,  # a reviewer keeps it (function_calling.Tool.checks_work)
        tier=TIER_READONLY,
        description=load_tool_description(PROJECT_ROOT, "search_in_file"),
        parameters=load_tool_parameters(PROJECT_ROOT, "search_in_file"),
        executor=_search_in_file,
    ))

    async def _create_folder(folder_name: str) -> str:
        """Create a subfolder in data/documents/."""
        # Split into parent + leaf so file_manager.create_folder can
        # validate the leaf name and resolve the parent independently.
        parent_rel, leaf = _split_parent_leaf(folder_name)
        result = await asyncio.to_thread(fm.create_folder, parent_rel, leaf)
        if not result.success:
            return json.dumps({"error": result.detail})
        return json.dumps({"created": folder_name, "path": result.metadata.get("path", folder_name)})

    tools.append(Tool(
        name="create_folder",
        tier=TIER_WRITE_DATA,
        description=load_tool_description(PROJECT_ROOT, "create_folder"),
        parameters=load_tool_parameters(PROJECT_ROOT, "create_folder"),
        executor=_create_folder,
    ))

    async def _delete_file(filename: str) -> str:
        """Delete a file from data/documents/ (also removes from index if present)."""
        parent_rel, leaf = _split_parent_leaf(filename)
        # Capture size before delete for the JSON output. Resolve-Fehler
        # muss hier nicht separat behandelt werden (fm.delete_file
        # validiert gleich selbst) — aber nicht wegwerfen, sondern als
        # "keine Größe ermittelbar" behandeln.
        path, resolve_err = fm.safe_resolve(filename)
        size_kb = (
            round(path.stat().st_size / 1024, 1)
            if not resolve_err and path and path.is_file() else 0
        )
        result = await fm.delete_file(parent_rel, leaf, from_disk=True, from_index=True)
        if not result.success:
            return json.dumps({"error": result.detail})
        return json.dumps({
            "deleted": filename,
            "size_kb": size_kb,
            "chunks_removed": result.metadata.get("chunks_removed", 0),
        })

    tools.append(Tool(
        name="delete_file",
        tier=TIER_WRITE_DATA,
        description=load_tool_description(PROJECT_ROOT, "delete_file"),
        parameters=load_tool_parameters(PROJECT_ROOT, "delete_file"),
        executor=_delete_file,
    ))

    async def _delete_folder(folder_name: str, recursive: bool = False) -> str:
        """Delete a folder. Empty by default; ``recursive=True`` to wipe contents too."""
        parent_rel, leaf = _split_parent_leaf(folder_name)
        result = await fm.delete_folder(parent_rel, leaf, recursive=recursive, from_index=True)
        if not result.success:
            return json.dumps({"error": result.detail})
        return json.dumps({
            "deleted": folder_name,
            "recursive": recursive,
            "files_removed": result.metadata.get("files_removed", 0),
            "subfolders_removed": result.metadata.get("subfolders_removed", 0),
            "chunks_removed": result.metadata.get("chunks_removed", 0),
        })

    tools.append(Tool(
        name="delete_folder",
        tier=TIER_WRITE_DATA,
        description=(
            load_tool_description(PROJECT_ROOT, "delete_folder")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "delete_folder"),
        executor=_delete_folder,
    ))

    async def _copy_file(path: str, target_path: str, overwrite: bool = False) -> str:
        """Copy a file (binary-safe, server-side) inside the documents tree."""
        result = await asyncio.to_thread(fm.copy_file, path, target_path, overwrite=overwrite)
        if not result.success:
            return json.dumps({"error": result.detail})
        return json.dumps({
            "copied": path,
            "to": result.metadata.get("path", target_path),
            "bytes": result.metadata.get("bytes", 0),
        })

    tools.append(Tool(
        name="copy_file",
        tier=TIER_WRITE_DATA,
        description=(
            load_tool_description(PROJECT_ROOT, "copy_file")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "copy_file"),
        executor=_copy_file,
    ))

    async def _move_file(path: str, target_path: str, overwrite: bool = False) -> str:
        """Move a file or folder; the index follows."""
        result = await asyncio.to_thread(fm.move_file, path, target_path, overwrite=overwrite)
        if not result.success:
            return json.dumps({"error": result.detail})
        _follow_entry(ctx.session_id, str(PurePosixPath(path)), result.metadata["path"])
        return json.dumps({
            "moved": path,
            "to": result.metadata.get("path", target_path),
            "chunks_updated": result.metadata.get("chunks_updated", 0),
        })

    tools.append(Tool(
        name="move_file",
        tier=TIER_WRITE_DATA,
        description=(
            load_tool_description(PROJECT_ROOT, "move_file")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "move_file"),
        executor=_move_file,
    ))

    async def _rename(path: str, new_name: str) -> str:
        """Rename a file or folder; the index follows."""
        parent_rel, leaf = _split_parent_leaf(path)
        result = await asyncio.to_thread(fm.rename, parent_rel, leaf, new_name, sync_index=True)
        if not result.success:
            return json.dumps({"error": result.detail})
        _follow_entry(ctx.session_id, str(PurePosixPath(parent_rel, leaf)), str(PurePosixPath(parent_rel, new_name)))
        return json.dumps({
            "renamed": path,
            "to": new_name,
            "chunks_updated": result.metadata.get("chunks_updated", 0),
        })

    tools.append(Tool(
        name="rename",
        tier=TIER_WRITE_DATA,
        description=(
            load_tool_description(PROJECT_ROOT, "rename")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "rename"),
        executor=_rename,
    ))

    async def _set_entry_file(path: str) -> str:
        """Name the session's entry: the file the result bar opens first."""
        file_path, error = fm.safe_resolve(path)
        if error:
            return json.dumps({"error": str(error)})
        if not file_path or not file_path.is_file():
            return json.dumps({"error": f"File not found: {path}"})
        entry = file_path.relative_to(DOCUMENTS_DIR.resolve()).as_posix()
        if not update_session_entry(ctx.session_id, entry):
            return json.dumps({"error": f"Session not found: {ctx.session_id}"})
        turn_files.announce_entry(ctx.session_id, entry)
        log_message(f"🧭 set_entry_file: {entry}")
        return json.dumps({"entry": entry})

    tools.append(Tool(
        name="set_entry_file",
        tier=TIER_WRITE_DATA,
        description=load_tool_description(PROJECT_ROOT, "set_entry_file"),
        parameters=load_tool_parameters(PROJECT_ROOT, "set_entry_file"),
        executor=_set_entry_file,
    ))

    # ============================================================
    # CHROMA DB TOOLS
    # ============================================================

    async def _index_document(filename: str) -> str:
        """Index a file from data/documents/ into ChromaDB."""
        # Extension-Check bleibt hier, weil nur das index-Tool ihn braucht.
        file_path, error = fm.safe_resolve(filename)
        if error:
            return json.dumps({"error": str(error)})
        if not file_path or not file_path.exists():
            return json.dumps({"error": f"File not found: {filename}"})
        if file_path.suffix.lower() not in DOCUMENT_ALLOWED_EXTENSIONS:
            return json.dumps({
                "error": f"Unsupported file type: {file_path.suffix}. "
                f"Allowed: {', '.join(sorted(DOCUMENT_ALLOWED_EXTENSIONS))}"
            })
        try:
            result = await fm.index_file(filename)
        except Exception as e:  # noqa: BLE001 — the model sees the failure
            return json.dumps({"error": f"Indexing failed: {e}"})
        if not result.success:
            return json.dumps({"error": result.detail})
        return json.dumps({
            "indexed": file_path.name,
            "chunks": result.metadata.get("chunks", 0),
        })

    tools.append(Tool(
        name="index_document",
        tier=TIER_WRITE_DATA,
        description=(
            load_tool_description(PROJECT_ROOT, "index_document")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "index_document"),
        executor=_index_document,
    ))

    async def _search_documents(
        query: str,
        n_results: int = 5,
        folder: str | None = None,
        page: int = 1,
    ) -> str:
        """Search every indexed chunk by meaning and words, optionally in one folder.

        ``page`` enables pagination: page=2 returns hits ``n_results+1``
        through ``2*n_results`` of the same ranking. Use this when the
        topic is broad (many relevant passages exist) and the first page
        didn't surface enough material.
        """
        page = max(1, int(page or 1))
        result = await fm.search_index(
            query, n_results=n_results, folder=folder, page=page, without_corpora=folder is None
        )
        if not result.success:
            return json.dumps({"error": result.detail})
        hits = result.metadata.get("results", [])
        has_more = bool(result.metadata.get("has_more"))
        if not hits:
            # Bei page > 1 ist das Ende der Pagination — kein Hinweis
            # auf leeren Index, sondern nur "weiter gibt's nichts mehr".
            if page > 1:
                return json.dumps({
                    "results": [],
                    "page": page,
                    "has_more": False,
                    "message": (
                        f"No more results on page {page}. The previous "
                        f"page(s) covered all hits for this query — try "
                        f"refining the query."
                    ),
                })
            # Erst checken ob die Collection überhaupt was enthält —
            # bei leerer DB ist jeder Search-Call hoffnungslos und
            # der LLM würde sonst in einer Suchbegriff-Schleife landen.
            # Dem Aufrufer sofort signalisieren: hör auf zu suchen,
            # ruf list_indexed() auf oder index erst.
            idx_result = await asyncio.to_thread(fm.list_indexed)
            indexed_count = len(idx_result.metadata.get("documents", []))
            if indexed_count == 0:
                return json.dumps({
                    "results": [],
                    "message": (
                        "STOP — the document index is EMPTY (0 documents). "
                        "Searching with different queries will NOT help. "
                        "Either index documents first (index_document) or "
                        "tell the user that no knowledge base is available."
                    ),
                    "indexed_count": 0,
                })
            # Folder explizit nicht repräsentiert → klare Liste was es gibt
            if folder:
                folders_in_index = sorted({
                    d.get("folder", "") for d in idx_result.metadata.get("documents", [])
                })
                return json.dumps({
                    "results": [],
                    "message": (
                        f"No matches in folder '{folder}'. The index has "
                        f"{indexed_count} documents in these folders: "
                        f"{folders_in_index}. Try a different folder or "
                        f"omit the parameter to search all documents."
                    ),
                    "indexed_count": indexed_count,
                    "available_folders": folders_in_index,
                })
            return json.dumps({
                "results": [],
                "message": (
                    f"No matches for this query in the documents. The index "
                    f"has {indexed_count} documents.{_with_space(separate_corpora_note())} Try different keywords or "
                    f"list_indexed() to see what's available."
                ),
                "indexed_count": indexed_count,
            })
        # Tag each hit with a qualitative relevance label derived from
        # its L2 distance — the model can act on "high"/"medium" but
        # not on a raw distance whose scale it cannot interpret.
        # Neighbor chunks carry no distance → "context".
        results = []
        strong_hits = 0
        similarity_hits = 0
        for hit in hits:
            dist = hit.get("distance")
            if hit.get("_neighbor") or dist is None:
                relevance = "context"
            else:
                similarity_hits += 1
                if dist < DOCUMENT_SEARCH_DISTANCE_STRONG:
                    relevance = "high"
                    strong_hits += 1
                else:
                    relevance = "medium"
            results.append({
                "filename": hit["filename"],
                "folder": hit.get("folder", ""),
                "chunk": f"{hit['chunk_index'] + 1}/{hit['total_chunks']}",
                "content": hit["content"],
                "relevance": relevance,
            })
        # Notice as a field, not a wrap_untrusted_data fence: the output
        # cap trims this JSON by its "results" list.
        payload: dict[str, Any] = {
            "data_notice": retrieved_data_notice(),
            "total_results": len(results),
            "total_hits": result.metadata.get("total", 0),
            "page": page,
            "has_more": has_more,
            "results": results,
        }
        # Pagination guidance: only invite a next page while the current
        # one is still mostly strong hits. Once a page is dominated by
        # weak matches, deeper pages only get worse — withhold the
        # invitation and tell the model to stop instead.
        if has_more and similarity_hits and strong_hits * 2 >= similarity_hits:
            payload["next_page_hint"] = (
                f"Page {page} still has strong matches — call page={page + 1} "
                f"with the same query for more. Stop once the topic is covered."
            )
        elif has_more:
            payload["pagination_note"] = (
                f"Page {page} hits are only weakly related and further pages "
                f"will not be better. Stop paginating; refine the query or "
                f"work with what you have."
            )
        return json.dumps(payload, ensure_ascii=False)

    corpora = _with_space(separate_corpora_note())
    tools.append(Tool(
        name="search_documents",
        tier=TIER_READONLY,
        description=load_tool_description(PROJECT_ROOT, "search_documents").replace(SEPARATE_CORPORA_PLACEHOLDER, corpora),
        parameters=load_tool_parameters(
            PROJECT_ROOT, "search_documents",
            # The note goes into a JSON string of the file: escaped like one (a name could carry a quote)
            values={SEPARATE_CORPORA_KEY: json.dumps(corpora)[1:-1]},
        ),
        executor=_search_documents,
    ))

    async def _list_indexed() -> str:
        """List all documents indexed in ChromaDB."""
        result = await asyncio.to_thread(fm.list_indexed)
        if not result.success:
            return json.dumps({"error": result.detail})
        docs = result.metadata.get("documents", [])
        if not docs:
            return json.dumps({"documents": [], "message": "No documents indexed yet."})
        return json.dumps({"total_count": len(docs), "documents": docs}, ensure_ascii=False)

    tools.append(Tool(
        name="list_indexed",
        tier=TIER_READONLY,
        description=(
            load_tool_description(PROJECT_ROOT, "list_indexed")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "list_indexed"),
        executor=_list_indexed,
    ))

    async def _list_orphaned() -> str:
        """List indexed documents whose source file is missing on disk."""
        result = await asyncio.to_thread(fm.list_orphaned)
        if not result.success:
            return json.dumps({"error": result.detail})
        orphans = result.metadata.get("orphans", [])
        total = result.metadata.get("total_indexed", 0)
        if not orphans:
            return json.dumps({
                "orphans": [],
                "total_indexed": total,
                "message": "No orphans found — every indexed document still has its source file.",
            })
        return json.dumps({
            "total_indexed": total,
            "orphan_count": len(orphans),
            "orphans": orphans,
        }, ensure_ascii=False)

    tools.append(Tool(
        name="list_orphaned",
        tier=TIER_READONLY,
        description=(
            load_tool_description(PROJECT_ROOT, "list_orphaned")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "list_orphaned"),
        executor=_list_orphaned,
    ))

    # ============================================================
    # CHROMADB ADMIN TOOLS
    # ============================================================

    async def _chromadb_stats() -> str:
        """Show all ChromaDB collections with entry counts."""
        # The client talks HTTP synchronously: in a worker thread, not on the event loop.
        return await asyncio.to_thread(_chromadb_stats_now)

    def _chromadb_stats_now() -> str:
        try:
            client = _chroma_client()
            client.heartbeat()
        except Exception as e:  # noqa: BLE001 — the model sees the failure
            return json.dumps({"error": f"ChromaDB not reachable: {e}"})

        collections = client.list_collections()
        result = []
        for col in collections:
            count = col.count()
            # Get sample metadata for context
            sample = col.peek(limit=1)
            metadatas = sample.get("metadatas") if sample else None
            meta_keys = list(metadatas[0].keys()) if metadatas and len(metadatas) > 0 else []
            result.append({
                "name": col.name,
                "entries": count,
                "metadata_fields": meta_keys,
            })

        log_message(f"🗄️ chromadb_stats: {len(result)} collections")
        return json.dumps({
            "total_collections": len(result),
            "collections": result,
        }, ensure_ascii=False)

    tools.append(Tool(
        name="chromadb_stats",
        tier=TIER_READONLY,
        description=(
            load_tool_description(PROJECT_ROOT, "chromadb_stats")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "chromadb_stats"),
        executor=_chromadb_stats,
    ))

    async def _chromadb_clear(collection_name: str, confirm: bool = False) -> str:
        """Clear all entries from a ChromaDB collection."""
        if not confirm:
            # Destructive, irreversible bulk delete — require an explicit
            # confirm flag so a hallucinated/injected call can't wipe a
            # collection in one step. The model must ask the user first.
            return json.dumps({
                "error": "confirmation required",
                "hint": (
                    "This irreversibly deletes ALL entries of "
                    f"'{collection_name}'. Ask the user for confirmation, "
                    "then call again with confirm=true."
                ),
            })
        # The client talks HTTP synchronously: in a worker thread, not on the event loop.
        return await asyncio.to_thread(_chromadb_clear_now, collection_name)

    def _chromadb_clear_now(collection_name: str) -> str:
        try:
            client = _chroma_client()
            col = client.get_collection(collection_name)
        except Exception as e:  # noqa: BLE001 — the model sees the failure
            return json.dumps({"error": f"Collection '{collection_name}' not found: {e}"})

        count = col.count()
        if count == 0:
            return json.dumps({"collection": collection_name, "message": "Already empty"})

        all_ids = col.get(include=[])["ids"]
        col.delete(ids=all_ids)

        log_message(f"🗑️ chromadb_clear: {collection_name} ({count} entries removed)")
        return json.dumps({
            "cleared": collection_name,
            "entries_removed": count,
        })

    tools.append(Tool(
        name="chromadb_clear",
        tier=TIER_WRITE_SYSTEM,
        description=(
            load_tool_description(PROJECT_ROOT, "chromadb_clear")
        ),
        parameters=load_tool_parameters(PROJECT_ROOT, "chromadb_clear"),
        executor=_chromadb_clear,
    ))

    return tools


def document_tool_status(tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
    """The status line shown while one of these tools runs; "" for any other tool."""
    if tool_name == "list_files":
        sub = tool_args.get("subfolder", "")
        return f"📂 {sub or 'documents/'}"
    elif tool_name == "read_file":
        return f"📄 {tool_args.get('filename', '')}"
    elif tool_name == "write_file":
        return f"📝 {tool_args.get('filename', '')}"
    elif tool_name == "patch_file":
        return f"🩹 {tool_args.get('filename', '')}"
    elif tool_name == "search_in_file":
        return f"🔎 {tool_args.get('query', '')[:30]} in {tool_args.get('filename', '')}"
    elif tool_name == "create_folder":
        return f"📁 {tool_args.get('folder_name', '')}"
    elif tool_name == "delete_file":
        return f"🗑️ {tool_args.get('filename', '')}"
    elif tool_name == "delete_folder":
        return f"🗑️ {tool_args.get('folder_name', '')}"
    elif tool_name == "copy_file":
        return f"📄 {tool_args.get('path', '')} → {tool_args.get('target_path', '')}"
    elif tool_name == "move_file":
        return f"📦 {tool_args.get('path', '')} → {tool_args.get('target_path', '')}"
    elif tool_name == "rename":
        return f"✏️ {tool_args.get('path', '')} → {tool_args.get('new_name', '')}"
    elif tool_name == "set_entry_file":
        return f"🧭 {tool_args.get('path', '')}"
    elif tool_name == "list_orphaned":
        return t("tool_doc_list", lang=lang)
    elif tool_name == "index_document":
        return f"📥 {tool_args.get('filename', '')}"
    elif tool_name == "search_documents":
        query = tool_args.get("query", "")
        return f"🔍 {query[:50]}" if query else t("tool_doc_search", lang=lang)
    elif tool_name == "list_indexed":
        return t("tool_doc_list", lang=lang)
    elif tool_name == "chromadb_stats":
        return "🗄️ ChromaDB"
    elif tool_name == "chromadb_clear":
        return f"🗑️ {tool_args.get('collection_name', 'ChromaDB')}"
    return ""
