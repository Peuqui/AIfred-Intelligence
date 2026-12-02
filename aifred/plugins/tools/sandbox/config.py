"""The code execution's and the render browser's configuration (plugin-local): the limits of a run in bubblewrap and
of a render in headless Chrome. Moved out of the core's config.py with the plugin's machinery (Paket 6a, 01.12.2026);
the session's output folder and its height in the chat stay the core's."""

from ....lib.config import env_int

# ============================================================
# SANDBOX (CODE EXECUTION) CONFIGURATION
# ============================================================
SANDBOX_TIMEOUT_SECONDS = env_int("SANDBOX_TIMEOUT_SECONDS", 120)  # Wall-clock limit per run; ending bwrap ends
                                     # everything in it. No CPU-time limit: it adds up all math threads
                                     # and killed multi-threaded numpy early, without a message.
SANDBOX_MAX_RAM_MB = env_int("SANDBOX_MAX_RAM_MB", 4096)  # RLIMIT_AS for subprocess: address space, not RAM in use.
                                     # build123d (OpenCascade) reserves 1,2 GB on import; the STL of a box with
                                     # 300 holes took 2,6 GB of it (1,8 GB in use) and crashed against 2048.
SANDBOX_MAX_FILE_SIZE_MB = env_int("SANDBOX_MAX_FILE_SIZE_MB", 512)  # RLIMIT_FSIZE: single-file write cap inside the
                                     # sandbox — stops code filling the host disk/tmpfs.
SANDBOX_MAX_PROCESSES = env_int("SANDBOX_MAX_PROCESSES", 64)  # RLIMIT_NPROC: cap child processes so a fork bomb
                                     # can't multiply past the per-process RAM limit.
SANDBOX_MATH_THREADS = 4             # OpenBLAS/OpenMP thread pools: each thread reserves
                                     # address space — at 16 threads `import cv2` needed
                                     # ~2,9 GB and crashed against SANDBOX_MAX_RAM_MB.
SANDBOX_MALLOC_ARENAS = 2           # glibc malloc arenas: each thread may reserve its own 64 MB; OpenCascade starts
                                     # one thread per CPU (ignoring the variables above) and grew 1,1 GB of address
                                     # space with 0,5 GB in use. 2 arenas: 0,2 GB.
SANDBOX_WORK_DIR = "/tmp/aifred_sandbox"

# Browser-Render-Tool (render_html): Playwright drives the SYSTEM Chrome
# (channel launch, no bundled browser) to render sandbox HTML, perform
# interactions (click/fill/drag) and capture console messages + screenshots
# so agents can verify their HTML/JS output actually works.
BROWSER_RENDER_CHANNEL = "chrome"            # Playwright browser channel (system Chrome)
BROWSER_RENDER_TIMEOUT_SECONDS = 60          # hard cap for the whole render session
BROWSER_RENDER_WINDOW_SIZE = "1280,800"      # viewport for screenshots
BROWSER_RENDER_DEFAULT_WAIT_MS = 2000        # settle time after load (real time —
                                             # animations run live before the shot)
# Meldungen der Browser-Konsole, die der Render-Browser dem Modell nicht weitergibt (Regex, gesucht im Text): Hinweise
# des Grafiktreibers oder einer Bibliothek ohne Bedeutung für die Seite; jede Rückmeldung kostet das Modell sonst Token
# und nimmt ihm das Zeichen „keine Meldungen“.
BROWSER_CONSOLE_IGNORE_PATTERNS = (
    r"GL Driver Message \(OpenGL, Performance, .*\): GPU stall due to ReadPixels",   # Auslesen der Zeichenfläche für den Screenshot
)
BROWSER_RENDER_ACTION_TIMEOUT_MS = 5000      # per-action timeout (missing selector
                                             # fails fast instead of hanging)
