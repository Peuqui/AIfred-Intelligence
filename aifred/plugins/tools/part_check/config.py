"""Part check configuration (plugin-local). What the user sets (build volume, nozzle, ...) is in ``settings.py``."""

# ── What is measured ──────────────────────────────────────────────────────────────────────────────────────────────
STEP_SUFFIXES = (".step", ".stp")
STL_SUFFIXES = (".stl",)

# Most parts one call takes. The penetration of every pair of STEP parts is a run of its own (about 3 s each: the
# OpenCascade import), so the pairs grow with the square: 8 parts are 28 pairs. More is refused with the reason, not cut.
MAX_PARTS_PER_CALL = 8

# ── The child process that reads the files ────────────────────────────────────────────────────────────────────────
# Reading a foreign file with OpenCascade can crash the process (SIGSEGV, exit 139, seen 02.12.2026), so it never runs
# in the server: every file is measured in a child process whose death is reported and nothing else.
CHILD_MEMORY_LIMIT_MB = 4096        # RLIMIT_AS of the child, set by the child itself before it imports anything big
CHILD_TIMEOUT_SECONDS = 120         # wall clock for one child, then it is killed
# glibc malloc arenas: each thread may reserve its own 64 MB. OpenCascade starts one thread per CPU (ignoring the
# thread variables) and grew 1,1 GB of address space with 0,5 GB in use; 2 arenas: 0,2 GB. Own value (not the
# sandbox's, no import from another plugin) for the same reason, measured there on 02.12.2026.
CHILD_MALLOC_ARENAS = 2
CHILD_STDERR_TAIL_CHARS = 400       # how much of a dying child's last words the error message carries

# ── How it is measured ────────────────────────────────────────────────────────────────────────────────────────────
# A triangle counts as lying on the print bed when all its corners are within this distance of the lowest point (mm).
BED_CONTACT_TOLERANCE_MM = 0.01
# STL vertices closer than this many decimals are one vertex (exporters write the same corner of neighbouring
# triangles bit-identical; the rounding only forgives float noise). 4 decimals = 0,1 µm.
STL_VERTEX_DECIMALS = 4
# Tessellation of a STEP part for the overhang: chord deviation in mm and angle between neighbouring normals in rad.
TESSELLATION_TOLERANCE_MM = 0.05
TESSELLATION_ANGULAR_TOLERANCE_RAD = 0.2
# A triangle whose normal is exactly at the overhang limit (the 45° chamfer the instructions recommend) must not count
# as overhang because of float noise: tolerance on the sine of the angle.
OVERHANG_SINE_EPSILON = 1e-6
# Cylinder faces of one axis that together span at least this many degrees are one complete bore or pin (the rest is a
# partial cylindrical surface: a fillet, a slot end, a bore cut open).
FULL_CIRCLE_MIN_DEGREES = 359.0
# An axis within this many degrees of the Z axis is vertical, within this many of the XY plane horizontal.
AXIS_ALIGNED_TOLERANCE_DEGREES = 1.0
# Cylinders are grouped by diameter and by axis position rounded to this many decimals (mm).
CYLINDER_ROUNDING_DECIMALS = 3
# A part fits when each size is at most the build volume plus this (mm): the bounding box of a 350 mm part comes
# out as 350,00000001.
FIT_TOLERANCE_MM = 0.01

# ── How it is written ─────────────────────────────────────────────────────────────────────────────────────────────
# Decimals of the numbers in the text for the model (a dot, no thousands separator: it reads them back, like calculate).
LENGTH_DECIMALS = 2
AREA_DECIMALS = 1
VOLUME_DECIMALS = 1
PERCENT_DECIMALS = 1
