"""Running Python code in bubblewrap for the plugin's execute_code tools.

Runs user-provided Python code in an isolated subprocess with:
- Resource limits (RAM via RLIMIT_AS, file size, process count)
- Wall-clock timeout (SANDBOX_TIMEOUT_SECONDS)
- Matplotlib auto-capture
- HTML output detection (for interactive visualizations)

Output files are stored in the session's output folder of the core (lib/chat_output.py, data/chat_output/{session_id}/)
for session-scoped cleanup (like images in data/upload/images/{session_id}/). Moved out of the core (then lib/sandbox.py) with the
plugin's machinery (Paket 6a, 01.12.2026).
"""

import asyncio
import os
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ....lib.chat_output import (
    chat_output_url,
    content_hash,
    output_filename,
    session_output_dir,
)
from ....lib.config import DOCUMENTS_DIR, PROJECT_ROOT
from ....lib.logging_utils import log_message
from .config import (
    SANDBOX_MALLOC_ARENAS,
    SANDBOX_MATH_THREADS,
    SANDBOX_MAX_FILE_SIZE_MB,
    SANDBOX_MAX_PROCESSES,
    SANDBOX_MAX_RAM_MB,
    SANDBOX_TIMEOUT_SECONDS,
    SANDBOX_WORK_DIR,
)


@dataclass
class SandboxResult:
    """Result of a sandboxed code execution."""

    stdout: str = ""
    stderr: str = ""
    exit_code: int = -1
    images: list[str] = field(default_factory=list)   # URLs to plot images
    html_urls: list[str] = field(default_factory=list)  # URLs to interactive HTMLs
    timed_out: bool = False


_IMPORT_GUARD = '''
# Sandbox: no import restrictions (resource limits provide safety)
'''

_MATPLOTLIB_HOOK = '''
import sys as _sys
if "matplotlib" in _sys.modules or "matplotlib.pyplot" in _sys.modules:
    import matplotlib.pyplot as _plt
    for _fig_num in _plt.get_fignums():
        _fig = _plt.figure(_fig_num)
        _fig.savefig(f"__plot_{_fig_num}.png", dpi=150, bbox_inches="tight")
    _plt.close("all")
'''


def _build_wrapper_script(code: str, work_dir: Path) -> str:
    """Build the full Python script with guards and hooks.

    Note: CWD is set by the bwrap --chdir flag; no os.chdir here.
    """
    parts = [
        _IMPORT_GUARD,
        code,
        _MATPLOTLIB_HOOK,
    ]
    return "\n".join(parts)


_PLOT_HOOK_PREFIX = "__plot_"


def _produced_files(work_dir: Path, pattern: str) -> list[Path]:
    """The real files matching ``pattern`` the run wrote into ``work_dir``, sorted. A symlink is no
    product: the sandboxed code can point one at any host path, and reading it here (outside the
    sandbox) would copy that file into the session's output."""
    return [path for path in sorted(work_dir.glob(pattern)) if not path.is_symlink() and path.is_file()]


def _collect_images(work_dir: Path, session_id: str) -> list[str]:
    """Collect generated PNG images, save to chat_output/{session_id}/, return URLs.

    Two sources, one result: figures still open at the end of the script
    (``__plot_N.png`` from the matplotlib hook, named ``plot``) and every PNG
    the script wrote itself (``plt.savefig("name.png")``, PIL, …). Without the
    second one a script that saves and closes its figure produced an image
    that never reached the result — and the model then invented a URL."""
    output_dir = session_output_dir(session_id)

    urls: list[str] = []
    for png in _produced_files(work_dir, "*.png"):
        stem = "plot" if png.name.startswith(_PLOT_HOOK_PREFIX) else png.stem
        filename = output_filename(stem, png.read_bytes(), ".png")
        shutil.copy2(png, output_dir / filename)
        url = chat_output_url(session_id, filename)
        if url not in urls:
            urls.append(url)
    return urls


def _collect_html(work_dir: Path, session_id: str) -> list[str]:
    """Persist every HTML produced in ``work_dir`` and return their URLs.

    Reads ``output.html`` first (legacy single-file convention) followed by
    every other ``*.html`` in alphabetical order. Empty files are skipped.
    Each kept file is copied to ``chat_output/{session_id}/`` under a
    ``<name>-<content hash>.html`` (see ``output_filename``); the same content
    under a second name in one run is kept once, under the first name.
    """
    all_files = list(work_dir.iterdir())
    log_message(f"Sandbox _collect_html: files={[f.name for f in all_files]}")

    produced = _produced_files(work_dir, "*.html")
    primary = work_dir / "output.html"
    candidates = [primary] if primary in produced else []
    candidates += [extra for extra in produced if extra != primary]

    urls: list[str] = []
    seen_hashes: set[str] = set()
    output_dir = session_output_dir(session_id)
    for html_file in candidates:
        try:
            html_content = html_file.read_text(encoding="utf-8")
        except OSError as e:
            log_message(f"Sandbox _collect_html: cannot read {html_file.name}: {e}")
            continue
        if not html_content.strip():
            continue
        data = html_content.encode("utf-8")
        if content_hash(data) in seen_hashes:
            continue
        seen_hashes.add(content_hash(data))
        filename = output_filename(html_file.stem, data, ".html")
        (output_dir / filename).write_text(html_content, encoding="utf-8")
        urls.append(chat_output_url(session_id, filename))

    if not urls:
        log_message("Sandbox _collect_html: no HTML file found")
    else:
        log_message(f"Sandbox: {len(urls)} HTML output(s) saved")
    return urls


# Extensions that we'll inline-embed when written into the documents mount.
_DOCS_HTML_EXTS = {".html", ".htm"}
_DOCS_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}


def _collect_documents_changes(start_time: float) -> tuple[list[str], list[str]]:
    """Return URLs for HTML/image files written to ``DOCUMENTS_DIR`` after
    ``start_time``.

    ``execute_code_write`` mounts ``data/documents/`` read-write, so the
    model can produce named artifacts (``mandelbrot_3d_interactive.html``
    etc.). Those don't land in the sandbox temp dir — collecting them
    here closes the gap so they get embedded in the chat just like
    ``output.html``.

    Files served via the existing ``/_upload/documents/<name>`` mount;
    no copy needed.
    """
    if not DOCUMENTS_DIR.exists():
        return [], []
    html_urls: list[str] = []
    image_urls: list[str] = []
    for path in sorted(DOCUMENTS_DIR.iterdir()):
        # Skip symlinks: sandboxed code (execute_code_write) can create a symlink
        # in documents/ pointing at an arbitrary host path. Following it here (or
        # in the non-resolving document-browser layer) would expose files outside
        # documents/. Only embed real files this run produced.
        if path.is_symlink() or not path.is_file():
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime < start_time:
            continue
        ext = path.suffix.lower()
        url = f"/_upload/documents/{path.name}"
        if ext in _DOCS_HTML_EXTS:
            html_urls.append(url)
        elif ext in _DOCS_IMAGE_EXTS:
            image_urls.append(url)
    if html_urls or image_urls:
        log_message(
            f"Sandbox: documents/ produced {len(html_urls)} HTML, "
            f"{len(image_urls)} image(s)"
        )
    return html_urls, image_urls


def _collect_outputs(
    work_dir: Path, session_id: str, allow_write: bool, docs_snapshot_time: float,
) -> tuple[list[str], list[str]]:
    """The URLs of the images and of the HTML pages a run produced. When documents/ is mounted read-write, also any
    HTML/image artifacts the model wrote there during this run: only files newer than ``docs_snapshot_time`` are
    picked up."""
    images = _collect_images(work_dir, session_id)
    html_urls = _collect_html(work_dir, session_id)
    if allow_write:
        doc_html, doc_images = _collect_documents_changes(docs_snapshot_time)
        html_urls.extend(doc_html)
        images.extend(doc_images)
    return images, html_urls


async def execute_sandboxed_code(
    code: str,
    session_id: str = "",
    allow_write: bool = False,
) -> SandboxResult:
    """Execute Python code in a bubblewrap-sandboxed subprocess.

    Args:
        code: Python code to execute
        session_id: Session ID for output file organization and cleanup
        allow_write: If True, documents/ is mounted read-write (needs higher tier).
                     If False (default), documents/ is read-only.
    """
    bwrap = shutil.which("bwrap")
    if not bwrap:
        result = SandboxResult()
        result.stderr = (
            "Sandbox error: bubblewrap (bwrap) not installed. "
            "Install with: sudo apt install bubblewrap"
        )
        result.exit_code = -1
        log_message("Sandbox: bwrap not available — refusing to execute")
        return result

    exec_id = uuid.uuid4().hex[:12]
    work_dir = Path(SANDBOX_WORK_DIR) / exec_id
    work_dir.mkdir(parents=True, exist_ok=True)

    script = _build_wrapper_script(code, work_dir)
    script_path = work_dir / "__main.py"
    script_path.write_text(script, encoding="utf-8")

    venv_path = PROJECT_ROOT / "venv"
    venv_python = str(venv_path / "bin" / "python3")
    if not Path(venv_python).exists():
        venv_python = shutil.which("python3") or "python3"
    site_packages = venv_path / "lib" / "python3.12" / "site-packages"

    # Inside the sandbox: work_dir is mounted at /work, documents at /work/documents
    sandbox_work = "/work"
    sandbox_script = f"{sandbox_work}/__main.py"
    sandbox_docs = f"{sandbox_work}/documents"

    bwrap_args: list[str] = [
        bwrap,
        "--die-with-parent",
        "--unshare-all",             # user, pid, net, ipc, uts, cgroup, mount
        "--new-session",
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--ro-bind", "/usr", "/usr",
        # /etc NICHT komplett binden (Info-Disclosure: /etc/ssh, Server-
        # Configs, Hostnamen …) — nur was Python/matplotlib tatsächlich
        # brauchen. Netz ist eh unshared, CA-Pfade sind Defense-in-Depth.
        # *-try: fehlende Pfade (andere Distros) sind kein Fehler.
        "--ro-bind-try", "/etc/ld.so.cache", "/etc/ld.so.cache",
        "--ro-bind-try", "/etc/alternatives", "/etc/alternatives",
        "--ro-bind-try", "/etc/localtime", "/etc/localtime",
        "--ro-bind-try", "/etc/timezone", "/etc/timezone",
        "--ro-bind-try", "/etc/passwd", "/etc/passwd",
        "--ro-bind-try", "/etc/group", "/etc/group",
        "--ro-bind-try", "/etc/nsswitch.conf", "/etc/nsswitch.conf",
        "--ro-bind-try", "/etc/fonts", "/etc/fonts",
        "--ro-bind-try", "/etc/ssl", "/etc/ssl",
        "--ro-bind-try", "/etc/ca-certificates", "/etc/ca-certificates",
        "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib",
    ]
    if Path("/lib64").exists():
        bwrap_args += ["--symlink", "usr/lib64", "/lib64"]
    # Venv Python interpreter + site-packages (read-only)
    bwrap_args += ["--ro-bind", str(venv_path), str(venv_path)]
    # Work dir (read-write) for script + outputs
    bwrap_args += ["--bind", str(work_dir), sandbox_work]
    # Documents: read-only (default) or read-write (elevated tier)
    if DOCUMENTS_DIR.exists():
        mount_flag = "--bind" if allow_write else "--ro-bind"
        bwrap_args += [mount_flag, str(DOCUMENTS_DIR), sandbox_docs]
    # Environment + chdir: the code gets only the variables set here (bwrap starts with none, see
    # create_subprocess_exec below).
    bwrap_args += [
        "--chdir", sandbox_work,
        "--setenv", "HOME", sandbox_work,
        "--setenv", "MPLBACKEND", "Agg",
        "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
        "--setenv", "PYTHONUNBUFFERED", "1",
        # Thread pools of the math libraries (numpy/scipy via OpenBLAS, OpenCV
        # and scikit-learn via OpenMP) reserve address space per thread — with
        # one per CPU they burst RLIMIT_AS on import (cv2: segfault, 10.10.2026).
        "--setenv", "OPENBLAS_NUM_THREADS", str(SANDBOX_MATH_THREADS),
        "--setenv", "OMP_NUM_THREADS", str(SANDBOX_MATH_THREADS),
        # Libraries with their own thread pools (OpenCascade: one per CPU) still get a malloc arena per
        # thread, 64 MB of address space each: build123d crashed against RLIMIT_AS (02.12.2026).
        "--setenv", "MALLOC_ARENA_MAX", str(SANDBOX_MALLOC_ARENAS),
        "--setenv", "PYTHONPATH", str(site_packages) if site_packages.exists() else "",
        "--setenv", "PATH", "/usr/bin:/bin",
        "--",
        venv_python, sandbox_script,
    ]

    log_message(
        f"Sandbox({exec_id}): executing {len(code)} chars "
        f"(docs={'rw' if allow_write else 'ro'})"
    )

    result = SandboxResult()
    sid = session_id or "unknown"
    # Snapshot before exec so we can pick up only files the model wrote
    # during THIS call (older artifacts in documents/ stay invisible).
    import time as _time
    docs_snapshot_time = _time.time()

    try:
        # NPROC-Budget: aktuelle Tasks der UID + erlaubte Sandbox-Kinder
        # (RLIMIT_NPROC zählt Tasks pro UID — siehe _set_resource_limits).
        # In a thread: it walks /proc, one entry per process of the server's user.
        nproc_limit = await asyncio.to_thread(_count_user_tasks) + SANDBOX_MAX_PROCESSES
        # bwrap itself gets an empty environment: AIfred's holds the secrets of .env (load_dotenv), and
        # bwrap stays inside the sandbox as its PID 1, whose /proc/1/environ the code can read; clearing
        # only the child's environment (--clearenv) left them there.
        proc = await asyncio.create_subprocess_exec(
            *bwrap_args,
            env={},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            preexec_fn=lambda: _set_resource_limits(nproc_limit),
        )

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(),
                timeout=SANDBOX_TIMEOUT_SECONDS,
            )
        except asyncio.CancelledError:
            # The turn was stopped: the run ends with it, children included (bwrap is the PID 1 of its namespace).
            # Before 04.12.2026 it went on to its end, without a time limit, writing into the documents.
            if proc.returncode is None:
                proc.kill()
            raise
        except TimeoutError:
            proc.kill()
            await proc.wait()
            result.timed_out = True
            result.stderr = f"Execution timed out after {SANDBOX_TIMEOUT_SECONDS}s"
            result.exit_code = -9
            log_message(f"Sandbox({exec_id}): timed out")
            return result

        result.stdout = stdout_bytes.decode("utf-8", errors="replace")
        result.stderr = stderr_bytes.decode("utf-8", errors="replace")
        result.exit_code = proc.returncode or 0
        # In a thread: reading, hashing and copying what the run wrote (plots of several MB) must not hold the loop.
        result.images, result.html_urls = await asyncio.to_thread(
            _collect_outputs, work_dir, sid, allow_write, docs_snapshot_time,
        )

        log_message(
            f"Sandbox({exec_id}): exit={result.exit_code}, "
            f"stdout={len(result.stdout)}b, stderr={len(result.stderr)}b, "
            f"images={len(result.images)}, html_urls={len(result.html_urls)}"
        )

    except Exception as e:  # noqa: BLE001 — the model sees the failure
        result.stderr = f"Sandbox error: {e}"
        result.exit_code = -1
        log_message(f"Sandbox({exec_id}): {e}")

    finally:
        await asyncio.to_thread(shutil.rmtree, work_dir, ignore_errors=True)

    return result


def _count_user_tasks() -> int:
    """Anzahl laufender Tasks (Threads!) der eigenen UID.

    RLIMIT_NPROC zählt im Kernel Tasks, nicht Prozesse — der AIfred-User hat
    typischerweise einige hundert Threads (Server-Worker, Torch, …). Ein
    Budget auf Prozessbasis läge weit darunter und ließe bwraps clone() mit
    EAGAIN scheitern."""
    uid = os.getuid()
    count = 0
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            if p.stat().st_uid == uid:
                count += len(os.listdir(p / "task"))
        except OSError:
            continue
    return count


def _set_resource_limits(nproc_limit: int) -> None:
    """Set resource limits for the subprocess (called via preexec_fn)."""
    import resource

    max_bytes = SANDBOX_MAX_RAM_MB * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (max_bytes, max_bytes))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # RLIMIT_AS is per-process — a fork bomb multiplies past it. Cap the process
    # count so N children can't each claim the full RAM limit.
    # ACHTUNG: RLIMIT_NPROC zählt TASKS (Threads) systemweit pro UID, nicht
    # pro Prozessbaum — ein absolutes Limit unterhalb der aktuellen Task-Zahl
    # des Users lässt schon bwraps clone() mit EAGAIN scheitern (Sandbox
    # komplett tot; genau so war der ursprüngliche WS2-Fix kaputt). Der
    # Caller übergibt daher aktuelle Task-Zahl + SANDBOX_MAX_PROCESSES.
    resource.setrlimit(resource.RLIMIT_NPROC, (nproc_limit, nproc_limit))
    # RLIMIT_FSIZE: cap single-file writes so sandboxed code can't fill the host
    # disk / tmpfs (RAM) with a giant file (no disk quota exists otherwise).
    max_file_bytes = SANDBOX_MAX_FILE_SIZE_MB * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_FSIZE, (max_file_bytes, max_file_bytes))
