# Officina Plugin (measure print parts)

> **Deutsche Version:** [part_check.md](../../../de/guides/plugins/part_check.md)

**File:** `aifred/plugins/tools/part_check/`

Measures finished 3D-printing parts from the documents folder (STEP and STL). The point: a part an agent has
designed is not finished until it is measured, and the user is told the measured values, not just "done". The tool's
instruction (`prompts/<de|en>/measure_part.txt`) tells the model so and carries the FDM design rules with the values
from the settings.

## Tool

| Tool | Description | Tier |
|------|------------|------|
| `measure_part` | Measure one to eight files (`.step`, `.stp`, `.stl`); with several STEP parts also the penetration of every pair | READONLY |

`checks_work`: the recensio's censor keeps the tool. It belongs to the owner: whoever does not speak in the owner's
context (a foreign sender, a peer, a webhook) does not get it, like every tool that reads the documents folder.

### Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `paths` | list of strings | yes | Files in the documents folder as `list_files` shows them; at most `MAX_PARTS_PER_CALL` (8), because every STEP pair needs a run of its own (28 pairs for 8 parts) |

A path outside the documents folder (`..`, absolute, a symlink leading out) is refused by `file_manager.safe_resolve`,
like with `read_file`. A file that is missing, of another type or unreadable appears in the result with the reason; the
other files are measured all the same.

## What is measured

Per part, everything in mm, mm² and mm³ (a dot as decimal separator, no thousands separator, decimals in `config.py`;
the text is for the model, so no `format_number`):

- **Format, valid, bodies, closed.** STEP: OpenCascade's validity check, number of solids, every shell closed. STL: no
  validity check ("not checked"); bodies = connected parts of the mesh; closed = every edge in exactly two triangles (own
  numpy check, binary and ASCII). An open mesh comes with the number of open and over-used edges, and volume and overhang
  count as unreliable. If the triangles of a closed mesh wind inwards, the measurement takes the volume as positive and
  turns the normals for the overhang; inconsistent winding is reported.
- **Volume and surface.** STEP exactly from the geometry, STL from the triangles.
- **Bounding box** (min, max, size per axis).
- **Build volume.** As the part is stored (Z up), and whether it fits after a 90° rotation about Z. If it does not, the
  result says per axis by how much it is too large. Allowance in the comparison: `FIT_TOLERANCE_MM`.
- **Overhang.** Area (mm² and share of the surface) of the downward-facing triangles whose surface is more than the
  overhang angle off the vertical (vertical wall 0°, horizontal ceiling 90°; the 45° chamfer the instruction recommends
  does not count, `OVERHANG_SINE_EPSILON` absorbs rounding noise), without the triangles on the print bed (all corners at
  z = lowest z, `BED_CONTACT_TOLERANCE_MM`). The area lying flat on the bed is reported beside it. A STEP part is
  tessellated for this (`TESSELLATION_*`).
- **Cylindrical faces (STEP only).** Grouped by diameter and axis direction (vertical, horizontal, inclined). A
  **bore** or a **pin** only where the faces of one axis together close the circle (at least `FULL_CIRCLE_MIN_DEGREES`;
  material outside = bore, inside = pin). Everything else is a "partial cylindrical surface" (a fillet, a slot end, a bore
  cut open): nothing is guessed.

With several files, when at least two STEP parts were measured: the **penetration volume** of every pair (intersection
of the solids, in the position the files store them) with its share of the smaller part. There is no penetration for
STL, boolean operations on meshes are not reliable; the result names the skipped STL files explicitly.

## Crash safety: one child process per measurement

Reading a foreign file with OpenCascade can crash the process (seen on 02.12.2026: exit 139). So no measurement runs in
the server process. `worker_process.py` starts a child process per file (and per STEP pair): `python -I
measure_worker.py`, the request as JSON on stdin, the result as JSON on stdout.

- `-I`: no user site, no environment variables, nothing of the working directory on the path. That is why
  `measure_worker.py` stands alone: it imports no module of the plugin or of aifred. The server imports it only for its
  data classes (`Parameters`, `PartMeasurement`), so the JSON between the two has one definition; only the child imports
  `build123d` and `OCP`.
- The child first sets `RLIMIT_AS` (`CHILD_MEMORY_LIMIT_MB`, 4096) and `RLIMIT_CORE` 0, before it imports anything big
  (no `preexec_fn` in the server with its many threads).
- Environment only `MALLOC_ARENA_MAX=2` (`CHILD_MALLOC_ARENAS`): OpenCascade starts one thread per CPU, each reserving a
  64 MB arena otherwise. An own constant with the same reason as the sandbox's, no import from another plugin.
- Time limit `CHILD_TIMEOUT_SECONDS` (120): then the child is killed; so it is when the tool call is cancelled.
- The child's stdout is a copy of the real stdout, file descriptor 1 leads to stderr: OpenCascade writes its messages to
  stdout at C level and would otherwise spoil the JSON.
- If the child dies (signal, exit code, time, memory), the tool reports for that file what happened (e.g. "killed by
  signal SIGSEGV"), the limits in force and the last lines of stderr. The server goes on. A file OpenCascade reads
  without an error but empty (not a STEP file) and a cut-off STL are reported by the child itself with the reason.

## Settings

In `settings.json` next to the module (git-ignored, form in the plugin administration; an empty value is the default, the
defaults are in `settings.py`):

| Key | Default | Effect |
|-----|---------|--------|
| `PART_CHECK_BUILD_X_MM`, `_Y_MM`, `_Z_MM` | 350, 350, 400 | Build volume; the code compares the sizes with it. Also in the instruction |
| `PART_CHECK_OVERHANG_ANGLE_DEG` | 45 | Overhang angle from the vertical; the code measures with it, also in the instruction |
| `PART_CHECK_NOZZLE_MM` | 0.4 | only in the instruction (walls never below two nozzle widths) |
| `PART_CHECK_MIN_WALL_MM` | 1.2 | only in the instruction |
| `PART_CHECK_CLEARANCE_MM` | 0.2 | only in the instruction (fit clearance per side) |

The instruction holds placeholders (`{nozzle}`, `{double_nozzle}`, `{min_wall}`, `{clearance}`, `{overhang_angle}`,
`{build_x}`, `{build_y}`, `{build_z}`) that `get_prompt_instructions` fills from the settings;
`tests/test_part_check.py` checks that both languages use the same ones and that every setting is read somewhere.

## Descriptions and instruction

Description and parameters for the model: `prompts/tools/measure_part.txt` and `measure_part.params.json`. Instruction
(name the values, target against measured, FDM design rules): `prompts/de/measure_part.txt` and
`prompts/en/measure_part.txt`.

## Installation

The plugin's `requirements.txt`: `build123d==0.13.0` and `cadquery-ocp-novtk==8.0.1.1.0` (OpenCascade without VTK); the
same pins as the sandbox's, `tests/test_plugin_installation.py` allows the same version in two plugins. numpy comes from
the core.
