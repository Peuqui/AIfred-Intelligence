# Sandbox Plugin

> **Deutsche Version:** [sandbox.md](../../../de/guides/plugins/sandbox.md)

**File:** `aifred/plugins/tools/sandbox/` — the tools in `__init__.py`, the execution in bubblewrap in `execution.py`,
the check browser in `browser_render.py`, their limits in `config.py` (since Paket 6a, 2026-12-01; before, execution and
rendering lay in the core). The session's output folder stays core (`aifred/lib/chat_output.py`: names and URLs of the
files, the marker lines `OUTPUT_HTML_URL`/`OUTPUT_IMAGE_URL`, which file a URL means, the description of the
screenshots), as other plugins, channels and the task-run core use it too.

Isolated Python code execution in a bubblewrap-sandboxed subprocess — for
calculations, data analysis, simulations and (interactive) visualizations.

## Tools

| Tool | Description | Tier |
|------|------------|------|
| `execute_code` | Run Python code; `data/documents/` mounted **read-only** | WRITE_DATA |
| `execute_code_write` | Run Python code with **write access** to `data/documents/` | WRITE_DATA |
| `render_html` | Render and check an HTML page produced by a sandbox run (`OUTPUT_HTML_URL`) in the headless browser (console messages, screenshot, optional click/input actions and `evaluate`: reads values out of the running page with a JavaScript expression, such as positions and distances, to check a simulation by numbers instead of judging pictures; `{"click": "<css>", "force": true}` skips the stability check that fails on animation-heavy pages; HTML pages only, never an image) | WRITE_DATA |

Both tools share the same parameters and run the identical sandbox — they only
differ in whether the documents directory is writable. The function-calling
pipeline filters by tier: contexts below WRITE_DATA see no sandbox tool, contexts
below WRITE_SYSTEM only `execute_code`.

### Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `code` | string | yes | Python code to execute |
| `description` | string | no | Brief description of what the code does (for logging / UI status) |

## Sandboxing

Code runs in a subprocess wrapped by **bubblewrap (`bwrap`)** with
`--unshare-all` and `--new-session`:

- **No network access** — the network namespace is unshared
- **No filesystem access** beyond `/usr`, single files from `/etc` (time zone, fonts,
  certificates …, read-only), a private `/tmp`, the venv interpreter + site-packages
  (read-only), and the per-run work dir
- **Empty environment:** bubblewrap starts without an environment (`env={}`), the code sees only
  the variables the plugin's `execution.py` sets itself (`HOME`, `PATH`, `PYTHONPATH`, thread limits …).
  AIfred's own environment holds the secrets of `.env`. Clearing only the child's environment
  (`--clearenv`) is not enough: bubblewrap stays in the sandbox as PID 1, and the code can read its
  `/proc/1/environ` (open until 2026-11-22)
- **Produced files without links:** after the run AIfred collects only real `.png` and `.html` files from
  the work dir, no symlinks; a link to a file of the machine would otherwise be read outside the sandbox
  and copied into the session's output (open until 2026-11-22)
- **Render browser (`render_html`) only in its own area:** the page loads files only from its area (the
  documents folder or the session's output folder, `data/chat_output/`), plus `data:`, `blob:` and the libraries under
  `/vendor`; every other `file:` URL, localhost and the network are blocked. Before, page script (such as
  an `evaluate` action) could navigate to any file or local service and read it
- **Resource limits:** RAM via `RLIMIT_AS` (default 4096 MB, address space, not memory in use) and a wall-clock limit of
  **120 seconds** (`asyncio.wait_for`, `SANDBOX_TIMEOUT_SECONDS`, adjustable in `.env`).
  When it is up, bubblewrap ends and everything in the sandbox with it, child processes
  included; the model is told `TIMEOUT`. There is deliberately no CPU-time limit: it adds
  up all math threads and ended numpy with four threads after a quarter of the time,
  without a message. Core dumps disabled;
  additionally a cap on the size of a single written file (`RLIMIT_FSIZE`,
  `SANDBOX_MAX_FILE_SIZE_MB`) and on the number of child processes (`RLIMIT_NPROC`,
  `SANDBOX_MAX_PROCESSES`)
- **Limited compute threads:** `OPENBLAS_NUM_THREADS` and `OMP_NUM_THREADS` are set to
  `SANDBOX_MATH_THREADS` (default 4). The thread pools of numpy/scipy (OpenBLAS) as well
  as OpenCV and scikit-learn (OpenMP) reserve address space per thread; with one thread
  per CPU they burst `RLIMIT_AS` on import (`import cv2` crashed). With the cap, OpenCV
  is importable. OpenCascade (build123d) ignores them and starts one thread per CPU; so `MALLOC_ARENA_MAX`
  (`SANDBOX_MALLOC_ARENAS`, default 2) caps malloc's arenas, which every thread would otherwise reserve with 64 MB
  of address space
- **Inside the sandbox:** the user's documents appear under the relative path
  `documents/` (read-only for `execute_code`, read-write for `execute_code_write`)

If `bwrap` is not installed, execution is refused (no fallback). The plugin's `install.sh` installs it (step 2g
of `install-all.sh`), together with Playwright's Chromium for `render_html`; by hand: `sudo apt install bubblewrap`.

## Output handling

- **stdout / stderr** are returned to the model (truncated at ~1 MB each). Always
  `print()` results you want back.
- **matplotlib plots** are auto-captured (`MPLBACKEND=Agg`) and embedded in the chat as images.
- **Interactive HTML/JS**: every `.html` file in the working directory (e.g. plotly
  `fig.write_html("chart.html", include_plotlyjs=True)`) is detected and embedded
  as a collapsed iframe with an "open in browser" link, with its source code
  collapsed below. The model is told to write one page into exactly one
  meaningfully named file.
- For `execute_code_write`, HTML/image artifacts written into `documents/` during
  the run are also surfaced in the chat.

Output files are stored per session under `data/chat_output/{session_id}/` and
cleaned up with the session. Their name is `<name>-<checksum>`, e.g.
`fibonacci-15f0ff.html` (plots `plot-…`, screenshots `shot-…`): a corrected
version gets a new checksum, a common name such as `index` does not overwrite
another page, and the same page under two names appears once in the chat. Plots and screenshots are collapsed as well.

## Available libraries

The sandbox runs the interpreter of AIfred's own venv (read-only, no network): what is
installed there can be imported — nothing can be installed from inside a run. The Python
standard library is always there.

Which libraries the model is told about in the tool description is defined in
`aifred/plugins/tools/sandbox/prompts/tools/sandbox_libraries.json`
(`{"module name": "description for the model"}`). Only entries that are really installed
in the venv are named (`importlib.util.find_spec`); the list says what the sandbox has,
not what it might have. New library: install it into the venv, then add it to the file.

Current candidates: `numpy`, `pandas`, `scipy`, `sympy`, `mpmath`, `build123d` (OpenCascade),
`sklearn`, `matplotlib`, `seaborn`, `plotly`, `networkx`, `PIL` (Pillow), `cv2` (OpenCV),
`skimage` (scikit-image), `pymupdf`, `docx` (python-docx), `openpyxl`, `xlsxwriter`, `pptx`
(python-pptx), `lxml`, `yaml` (PyYAML), `tabulate`, `dateutil` (python-dateutil), `pytz`.

## Configuration

Defaults in `aifred/plugins/tools/sandbox/config.py` (the first four settable in `.env`):

- `SANDBOX_TIMEOUT_SECONDS` = 120
- `SANDBOX_MAX_RAM_MB` = 4096
- `SANDBOX_MAX_FILE_SIZE_MB` = 512
- `SANDBOX_MAX_PROCESSES` = 64
- `SANDBOX_MATH_THREADS` = 4
- `SANDBOX_MALLOC_ARENAS` = 2
- `SANDBOX_WORK_DIR` = `/tmp/aifred_sandbox`
- `BROWSER_RENDER_*`, `BROWSER_CONSOLE_IGNORE_PATTERNS`: the check browser (`render_html`)

In the core (`aifred/lib/config.py`), as the output folder is core:

- `CHAT_OUTPUT_DIR` = `data/chat_output/`
