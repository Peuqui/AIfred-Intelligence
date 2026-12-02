#!/usr/bin/env bash
# Holt die lokal gespiegelten JS-Visualisierungs-Bibliotheken nach assets/vendor/.
#
# Warum lokal: Seiten, die ein Werkzeug im Chat rendert, laufen mit hart blockiertem externem Netz
# (fail-closed) — Modell-Visualisierungen dürfen keine
# externen CDNs mehr laden. Diese Libs werden über localhost (assets/vendor, vom Server
# unter /vendor ausgeliefert) und bleiben damit nutzbar. Fehlt eine Lib, hier ergänzen.
#
# Idempotent: bereits vorhandene, valide Dateien werden übersprungen.
set -euo pipefail

VENDOR_DIR="$(cd "$(dirname "$0")/.." && pwd)/assets/vendor"
mkdir -p "$VENDOR_DIR"

# Klassische Skript-Bibliotheken: name|version|url  (Major-gepinnt via jsdelivr-npm). three.js gibt es seit r161
# nicht mehr als klassisches Skript, es kommt nur noch als ES-Modul (siehe unten).
LIBS=(
  "chart.umd.min.js|4|https://cdn.jsdelivr.net/npm/chart.js@4/dist/chart.umd.min.js"
  "d3.min.js|7|https://cdn.jsdelivr.net/npm/d3@7/dist/d3.min.js"
  "plotly.min.js|2|https://cdn.jsdelivr.net/npm/plotly.js-dist-min@2/plotly.min.js"
)

for entry in "${LIBS[@]}"; do
  IFS='|' read -r name version url <<< "$entry"
  dest="$VENDOR_DIR/$name"
  if [ -s "$dest" ]; then
    echo "✓ $name ($version) bereits vorhanden — übersprungen"
    continue
  fi
  echo "↓ $name ($version) ← $url"
  tmp="$(mktemp)"
  if curl -fsSL "$url" -o "$tmp" && [ "$(wc -c < "$tmp")" -gt 10000 ]; then
    mv "$tmp" "$dest"
    echo "  ✅ $(wc -c < "$dest") bytes"
  else
    rm -f "$tmp"
    echo "  ❌ Download fehlgeschlagen ($url) — bitte URL/Version prüfen" >&2
    exit 1
  fi
done

# ES-Module aus npm-Tarballs, jeder gegen dist.integrity der Registry geprüft; Einbindung per Import-Map (siehe die
# Werkzeugbeschreibung execute_code). Jedes Paket liegt in einem Ordner mit einer Datei VERSION: Weicht sie von der
# gewünschten Version ab, wird der Ordner ersetzt (sonst bliebe eine ältere Fassung liegen).
#   three            three.module.js + three.core.js (seit r160 nicht mehr minifiziert im Paket) und die Zusatzteile
#                    (OrbitControls, Nachbearbeitung, lil-gui ...) unter addons/. Bewusst nicht kopiert: WebGPU- und
#                    Knoten-Materialien (importieren three/webgpu oder three/tsl), Bibliotheken mit Wasm oder CDN-
#                    Nachladen, Exporter, WebXR, Physik-Adapter. Die Liste steht unten in REMOVE.
#   three-mesh-bvh   BVH-Beschleunigung (Voraussetzung von three-bvh-csg); ohne WebGPU-Teil und ohne Web-Worker
#   three-bvh-csg    boolesche Operationen auf Netzen (Bohrungen, Fenster, Ausfräsungen); ohne Web-Worker
#   rapier           3D-Physik-Engine (Apache-2.0) in der "compat"-Fassung: das WebAssembly steckt als base64 in der
#                    einen Datei, es wird nichts nachgeladen
# Danach muss jeder Import jedes Moduls auflösen (check_vendor_imports.py), sonst bricht es im Browser still ab.
echo "↓ ES-Module (three, three-mesh-bvh, three-bvh-csg, rapier) ← registry.npmjs.org"
python3 -I - "$VENDOR_DIR" <<'PYEOF'
import base64
import hashlib
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path

vendor = Path(sys.argv[1])

ADDON_DIRS = [
    "animation", "controls", "csm", "curves", "effects", "environments",
    "geometries", "helpers", "interaction", "interactive", "lighting", "lights", "lines", "loaders",
    "materials", "math", "misc", "modifiers", "objects", "postprocessing",
    "renderers", "shaders", "textures", "utils",
]
LIB_FILES = [
    "fflate.module.js", "stats.module.js", "lil-gui.module.min.js",
    "tween.module.js", "potpack.module.js",
]
# Brauchen Teile, die nicht mitkopiert werden: three/webgpu und three/tsl, Wasm-Bibliotheken (libs/), Nachladen aus
# einem CDN
REMOVE = [
    "csm/CSMShadowNode.js",
    "helpers/LightProbeGridHelper.js", "helpers/LightProbeHelperGPU.js", "helpers/TextureHelperGPU.js",
    "lighting/ClusteredLighting.js", "lighting/DynamicLighting.js", "lighting/LightMapper.js",
    "lighting/LightProbeGrid.js", "lighting/vxgi",
    "lights/SunLightNode.js", "lights/SunShadowNode.js",
    "lines/webgpu",
    "loaders/GLTFGaussianSplatLoaderExtension.js", "loaders/KTX2Loader.js", "loaders/MaterialXLoader.js",
    "loaders/SPZLoader.js", "loaders/TIFFLoader.js", "loaders/TTFLoader.js", "loaders/VRMLLoader.js",
    "loaders/materialx",
    "materials/LDrawConditionalLineNodeMaterial.js", "materials/WoodNodeMaterial.js",
    "misc/ProgressiveLightMapGPU.js",
    "modifiers/CurveModifierGPU.js", "modifiers/SimplifyModifier.js",
    "objects/GaussianSplat.js", "objects/LensflareMesh.js", "objects/SkyMesh.js",
    "objects/Water2Mesh.js", "objects/WaterMesh.js",
    "utils/MeshletGeometryUtils.js", "utils/ShadowMapViewerGPU.js", "utils/WebGPUTextureUtils.js",
]
# three-mesh-bvh and three-bvh-csg: the module sources below src/ without the type declarations; the WebGPU part (it
# imports three/webgpu and three/tsl), the Web Worker files (a worker needs a file of its own, which a standalone
# page does not have) and the templates the generated files come from are left out
BVH_SKIP = ("webgpu", "workers")


def fail(message: str) -> None:
    print(f"  ❌ {message}", file=sys.stderr)
    sys.exit(1)


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=180) as response:
        return response.read()


def unpack_verified(registry_name: str, version: str, work: Path) -> Path:
    meta = json.loads(fetch(f"https://registry.npmjs.org/{registry_name}/{version}"))
    tarball = fetch(meta["dist"]["tarball"])
    algorithm, _, expected = meta["dist"]["integrity"].partition("-")
    if algorithm != "sha512" or base64.b64encode(hashlib.sha512(tarball).digest()).decode() != expected:
        fail(f"Integritätsprüfung von {registry_name} {version} fehlgeschlagen — nichts geschrieben")
    archive = work / "package.tgz"
    archive.write_bytes(tarball)
    unpacked = work / "unpacked"
    unpacked.mkdir()
    with tarfile.open(archive) as tar:
        tar.extractall(unpacked, filter="data")
    return unpacked / "package"


def copy_three(package: Path, target: Path) -> None:
    jsm = package / "examples" / "jsm"
    shutil.copy2(package / "build" / "three.module.js", target / "three.module.js")
    shutil.copy2(package / "build" / "three.core.js", target / "three.core.js")
    shutil.copy2(package / "LICENSE", target / "LICENSE")
    addons = target / "addons"
    for directory in ADDON_DIRS:
        shutil.copytree(jsm / directory, addons / directory, dirs_exist_ok=True)
    (addons / "libs").mkdir(parents=True, exist_ok=True)
    for lib in LIB_FILES:
        shutil.copy2(jsm / "libs" / lib, addons / "libs" / lib)
    (addons / "capabilities").mkdir(parents=True, exist_ok=True)
    shutil.copy2(jsm / "capabilities" / "WebGL.js", addons / "capabilities" / "WebGL.js")
    for relative in REMOVE:
        path = addons / relative
        if not path.exists():
            fail(f"REMOVE nennt {relative}, in dieser Fassung gibt es das nicht mehr")
        shutil.rmtree(path) if path.is_dir() else path.unlink()


def copy_bvh(package: Path, target: Path) -> None:
    source = package / "src"
    for file in source.rglob("*.js"):
        relative = file.relative_to(source)
        if relative.parts[0] in BVH_SKIP or file.name.endswith(".template.js"):
            continue
        (target / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, target / relative)
    shutil.copy2(package / "LICENSE", target / "LICENSE")


def copy_rapier(package: Path, target: Path) -> None:
    shutil.copy2(package / "dist" / "rapier.mjs", target / "rapier.module.js")
    shutil.copy2(package / "LICENSE", target / "LICENSE")


# folder, registry name, version, copy function
PACKAGES: list[tuple[str, str, str, Callable[[Path, Path], None]]] = [
    ("three", "three", "0.187.0", copy_three),
    ("three-mesh-bvh", "three-mesh-bvh", "0.10.0", copy_bvh),
    ("three-bvh-csg", "three-bvh-csg", "0.0.19", copy_bvh),
    ("rapier", "@dimforge/rapier3d-compat", "0.21.0", copy_rapier),
]

for folder, registry_name, version, copy in PACKAGES:
    target = vendor / folder
    marker = target / "VERSION"
    if marker.is_file() and marker.read_text(encoding="utf-8").strip() == version:
        print(f"✓ {folder} ({version}) bereits vorhanden — übersprungen")
        continue
    print(f"↓ {registry_name} {version}")
    work = Path(tempfile.mkdtemp())
    try:
        package = unpack_verified(registry_name, version, work)
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        copy(package, target)
        marker.write_text(version + "\n", encoding="utf-8")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"  ✅ {folder}/ geschrieben ({sum(1 for _ in target.rglob('*') if _.is_file())} Dateien)")
PYEOF
python3 -I "$(dirname "$0")/check_vendor_imports.py" "$VENDOR_DIR"
echo "✓ alle Importe der ES-Module lösen auf"

# Freie Dateien aus dem three.js-Repository, am Tag der three-Fassung geholt (der npm-Tarball führt sie nicht mehr)
# und gegen die Git-Blob-Prüfsumme des Repositorys geprüft:
#   three/fonts: die Schriften für TextGeometry (MgOpen, frei weitergebbar, solange der Lizenztext dabei bleibt)
#   models/RobotExpressive: die freie Figur (CC0 1.0, Tomás Laulhé/Quaternius; README des Ordners nennt die Lizenz),
#                           der Roboter aus den three.js-Beispielen
THREE_VERSION="$(cat "$VENDOR_DIR/three/VERSION")"
python3 -I - "$VENDOR_DIR" "$THREE_VERSION" <<'PYEOF'
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

vendor = Path(sys.argv[1])
tag = "r" + sys.argv[2].split(".")[1]
# folder below the vendor folder, folder in the repository, the files to take (None: all), the file that says it is there
FOLDERS = [
    ("three/fonts", "examples/fonts",
     {"helvetiker_regular.typeface.json", "helvetiker_bold.typeface.json", "optimer_regular.typeface.json",
      "optimer_bold.typeface.json", "LICENSE", "README.md"},
     "helvetiker_regular.typeface.json"),
    ("models/RobotExpressive", "examples/models/gltf/RobotExpressive", None, "RobotExpressive.glb"),
]


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "aifred-vendor-fetch"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


for folder, repository_folder, names, marker in FOLDERS:
    target = vendor / folder
    if (target / marker).is_file():
        print(f"✓ {folder} bereits vorhanden — übersprungen")
        continue
    print(f"↓ {folder} ← github.com/mrdoob/three.js ({tag})")
    listing = json.loads(fetch(f"https://api.github.com/repos/mrdoob/three.js/contents/{repository_folder}?ref={tag}"))
    items = [item for item in listing if item["type"] == "file" and (names is None or item["name"] in names)]
    if names is not None and {item["name"] for item in items} != names:
        print(f"  ❌ {folder}: erwartete Dateien fehlen in {tag}", file=sys.stderr)
        sys.exit(1)
    target.mkdir(parents=True, exist_ok=True)
    for item in items:
        data = fetch(item["download_url"])
        if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != item["sha"]:
            print(f"  ❌ Prüfsumme von {item['name']} stimmt nicht — nichts geschrieben", file=sys.stderr)
            sys.exit(1)
        (target / item["name"]).write_bytes(data)
    print(f"  ✅ {folder} geschrieben ({len(items)} Dateien)")
PYEOF

echo "Fertig. Vendor-Libs in: $VENDOR_DIR"
ls -la "$VENDOR_DIR"
