# Document Tools (Core)

> **Deutsche Version:** [document-tools.md](../../de/guides/document-tools.md)

**File:** `aifred/lib/document_tools.py`; descriptions and parameters for the model in `prompts/tools/`, the
instructions per granted tool in `prompts/<de|en>/document_tools/` (`_intro.txt`, one file per tool, `a+b.txt` for
workflows of several; `prompt_loader.load_tool_instructions`, the same loader as for the plugins).

The document tools give the LLM direct file access to the documents directory (`data/documents/`) and central management of all ChromaDB vector database collections.

**Core since 2026-12-01** (Peuqui: files are a basic function): until then they were the plugin "Scriptorium" (`workspace`), which could be switched off. The core needs files in the documents folder in many places (the notes of Horarium jobs, `lib/job_notes.py`; the file management of the UI; the transcripts of sub-tasks, `lib/task_run.py`; pictures from files for `describe_image`; the reviewer of the Recensio). So the tools are always there, also with every plugin off; there is no switch any more. Which agent gets which tool is still decided by its tool list in `data/agents.json`. The agent editor shows them as a group of their own, "Scriptorium", after "Pictures"; the sub-agent's legend as a group after the plugins (core texts `tool_group_documents`, `tool_group_documents_description`).

**Owner only** (since 2026-11-22): the documents folder is the owner's. The core offers these tools only when the owner is the one asking (`security.in_owner_context`: the browser, the verified owner on a channel, their own jobs); so do `translate_file`, `narrate_file` and `print_file`. A foreign sender, an AI-Connect peer and a webhook get none of them, not even the READONLY readers.

## Tools

### File System

| Tool | Description | Tier |
|------|------------|------|
| `list_files` | List files and folders in the documents directory | READONLY |
| `read_file` | Read a file (PDFs page-by-page, text with line ranges) | READONLY |
| `write_file` | Write a text file (an existing one is overwritten) | WRITE_DATA |
| `patch_file` | Replace one exact passage (unique, or every one with `replace_all`) | WRITE_DATA |
| `search_in_file` | Find the lines with a literal text in a file (with line numbers for `read_file`) | READONLY |
| `create_folder` | Create a subfolder | WRITE_DATA |
| `rename` | Rename a file or folder (keeps the ChromaDB index in sync) | WRITE_DATA |
| `set_entry_file` | Set the entry of the chat: the file that leads to where the work goes (one per chat) | WRITE_DATA |
| `copy_file` | Copy a file (server-side, binary-safe — MP3/PDF too) | WRITE_DATA |
| `move_file` | Move a file or folder (index follows moved files) | WRITE_DATA |
| `delete_file` | Delete a file (also removes it from the index) | WRITE_DATA |
| `delete_folder` | Delete a folder (empty by default, `recursive=true` to wipe the tree) | WRITE_DATA |

### ChromaDB (Vector Database)

| Tool | Description | Tier |
|------|------------|------|
| `index_document` | Index a file into ChromaDB (chunking + embedding) | WRITE_DATA |
| `search_documents` | Search indexed documents semantically (folder filter, pagination, MMR) | READONLY |
| `list_indexed` | List all indexed documents | READONLY |
| `list_orphaned` | List indexed documents whose source file is missing on disk | READONLY |
| `chromadb_stats` | Show all collections with entry counts | READONLY |
| `chromadb_clear` | Clear all entries from a collection | WRITE_SYSTEM |

## Features

### File Access
- **Page-by-page PDF reading:** `read_file(filename="report.pdf", pages="1-5")` or `pages="3,7,10-12"`
- **Line-range reading for large files:** `read_file(filename="log.txt", line_start=100, line_end=200)`; from `READ_FILE_CHUNK_THRESHOLD_KB` (30 KB) the description tells the model to read in line ranges
- **Entry of the chat:** `set_entry_file(path="project/viewer.html")` names the file through which the chat gets to where the work leads (HTML viewer, main script that builds everything). The entry is a field of the chat (`entry`), not a mark on the files: the result bar above the input field shows it first, with the word "Entry". Opening the chat delivers it; a change goes to the open tabs as the event `session_entry` (path and file with their current state). One per chat: a new entry replaces the old one. The file must lie in the documents folder, otherwise the tool answers "File not found"; it need not have been written in the same turn. If the file vanishes, the chat has no entry any more. `move_file` and `rename` carry the entry along (also inside a moved folder); renaming on the documents page does not carry it along yet
- **Paths are relative to the documents folder:** every tool refuses a path starting with `documents/` (it would land in `documents/documents/`) instead of silently trimming it
- **Path traversal protection:** All paths validated against `data/documents/` — no escape possible
- **Answer on writing:** `write_file` and `patch_file` report characters and size (`chars` or `old_chars`/`new_chars`, `size_kb`); the file is not read back. An HTML file shows up embedded in the chat
- **Write formats:** any text file, whatever its suffix (.py, .js, .css, .yaml …); the content decides: `patch_file` changes only valid UTF-8 text, `write_file` never overwrites a file that is not text (an image, a GLB, an Office file). Until 04.12.2026 a fixed list of suffixes applied

### ChromaDB Management
- **Index:** Supports PDF, TXT, MD, CSV, DOCX, XLSX, PPTX, ODT, ODS, ODP
- **Chunking:** Automatic ~800-token chunks with overlap
- **Semantic search:** Embedding-based across all indexed documents
- **Folder filter:** `search_documents(folder="bibel")` restricts the search and automatically includes all nested sub-folders
- **By itself:** What the user uploads to the local folder on the documents page is indexed in the background after saving. If that fails the file stays, and a message says why. What agents produce enters the index only through `index_document`: working files and their own output should not come back as a source.
- **The index follows the file:** Deleting removes file and index. If the index fails, the file stays and the answer says so, otherwise the search would keep finding what no longer exists. Renaming and moving take the passages along with their embeddings, also everything below a folder.
- **Further sources:** The user indexes files of a document source (e.g. Nextcloud) on the documents page (context menu "Index", button "Index this folder"), per file or whole folder; the icon of each file shows how many sections are in the index, and "Take out of the index" leaves the file where it is. The file stays there; the index keeps its text under `<source>:/<id>`, e.g. `nextcloud_files:/reports/x.pdf`. `read_file` does not reach it; `folder="nextcloud_files:"` covers the whole source. When the file changes, the same as for local files applies: index it again. Agents can only index local files
- **Relevance labels:** Each hit is tagged `high` / `medium` (similarity) or `context` (neighbour chunks added around a hit)
- **MMR diversification:** Results are spread across files/vector regions instead of returning many near-duplicate chunks
- **Pagination:** Re-run the same query with `page=2`, `page=3`, … — the response carries `has_more` plus a `next_page_hint` or `pagination_note` telling you whether deeper pages are worthwhile
- **Orphan cleanup:** `list_orphaned` finds index entries whose source file was deleted on disk. Entries from further sources do not count, even if the file was deleted there
- **Central management:** `chromadb_stats` shows Documents and all Agent Memory collections at a glance

## Security

- All file operations confined to `data/documents/`
- Path traversal attempts (e.g. `../../etc/passwd`) are blocked
- Deleting files and folders requires WRITE_DATA, like writing
- ChromaDB clear requires WRITE_SYSTEM (highest before ADMIN) and `confirm=true` after asking the user
- `read_file`, `search_in_file` and `list_files` check work without changing anything (`checks_work`): the Recensio's reviewer keeps them
- `search_documents` is READONLY: what the user indexes from a source can be found by agents on every channel, even if the source itself demands a higher tier. Indexing from a source is therefore the user's deliberate decision per file or folder, also after uploading there, and only possible on the documents page
