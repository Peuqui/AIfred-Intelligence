#!/bin/bash
#
# AIfred Intelligence - Python Environment Setup
# Erstellt venv und installiert Python-Dependencies
#

set -e  # Exit on error

echo "=================================================="
echo "  AIfred Intelligence - Python Setup"
echo "=================================================="
echo ""

# Farben für Output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Get script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

echo "📂 Projekt-Verzeichnis: $PROJECT_DIR"
echo ""

# Check if running with sudo (should NOT be run with sudo)
if [ "$EUID" -eq 0 ]; then
    echo -e "${RED}❌ Dieses Script sollte NICHT mit sudo ausgeführt werden!${NC}"
    echo "   Führe es als normaler User aus: ./scripts/setup-python.sh"
    exit 1
fi

# Check if Python 3 is installed
if ! command -v python3 &> /dev/null; then
    echo -e "${RED}❌ Python 3 ist nicht installiert${NC}"
    echo "   Installiere mit: sudo apt install python3 python3-venv python3-pip"
    exit 1
fi

PYTHON_VERSION_FULL=$(python3 --version)
echo -e "${GREEN}✅ $PYTHON_VERSION_FULL gefunden${NC}"

# Verify version >= 3.12: the requirements pin wheels tested on 3.12 (cp312).
PY_MAJOR=$(python3 -c 'import sys; print(sys.version_info.major)')
PY_MINOR=$(python3 -c 'import sys; print(sys.version_info.minor)')
if [ "$PY_MAJOR" -lt 3 ] || { [ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -lt 12 ]; }; then
    echo -e "${RED}❌ Python ${PY_MAJOR}.${PY_MINOR} ist zu alt — mindestens 3.12 wird benötigt.${NC}"
    exit 1
fi

# Verify venv can be created — Debian/Ubuntu split ensurepip out into
# python3-venv; 'import venv' alone succeeds without it.
if ! python3 -c 'import ensurepip' &>/dev/null; then
    echo -e "${RED}❌ Python venv (ensurepip) fehlt.${NC}"
    echo "   Installiere mit: sudo apt install python3-venv"
    exit 1
fi
echo ""

# Create venv if it doesn't exist
VENV_DIR="$PROJECT_DIR/venv"
if [ ! -d "$VENV_DIR" ]; then
    echo "📦 Erstelle Virtual Environment..."
    python3 -m venv "$VENV_DIR"
    echo -e "${GREEN}✅ Virtual Environment erstellt${NC}"
else
    echo -e "${YELLOW}ℹ️  Virtual Environment existiert bereits${NC}"
fi
echo ""

# Activate venv
echo "🔧 Aktiviere Virtual Environment..."
# shellcheck disable=SC1090
source "$VENV_DIR/bin/activate"

# Sanity-Check: pip muss in der venv vorhanden sein. Auf Debian-Minimal
# kann python3-venv ohne ensurepip geliefert werden — dann ist das venv
# zwar erstellt aber ohne pip nutzlos.
if ! python -m pip --version &>/dev/null; then
    echo -e "${RED}❌ pip ist im venv nicht verfügbar (ensurepip fehlt?).${NC}"
    echo "   Installiere: sudo apt install python3-venv python3-pip"
    exit 1
fi
echo ""

# Upgrade pip
echo "⬆️  Upgrade pip..."
python -m pip install --upgrade pip
echo ""

# Install requirements: the core's (requirements.txt) and every plugin's (scripts/plugin-files.sh) in one pip run,
# so pip resolves them together and refuses two different pins of one package. Every package is pinned (==), so
# this installs exactly the tested set. A plugin's requirements-nodeps.txt holds packages whose own dependency
# lists would drag in conflicting packages, or that must overwrite files of another one: installed last,
# --no-deps --force-reinstall.
# shellcheck source=plugin-files.sh
source "$SCRIPT_DIR/plugin-files.sh"
mapfile -t PLUGIN_REQUIREMENTS < <(plugin_files requirements.txt)
mapfile -t PLUGIN_NODEPS < <(plugin_files requirements-nodeps.txt)

echo "📥 Installiere Python-Dependencies (Kern und Plugins)..."
echo "   (Dies kann einige Minuten dauern...)"
REQUIREMENT_ARGS=(-r "$PROJECT_DIR/requirements.txt")
for file in "${PLUGIN_REQUIREMENTS[@]}"; do
    echo "   • ${file#"$PROJECT_DIR"/}"
    REQUIREMENT_ARGS+=(-r "$file")
done
echo ""
pip install "${REQUIREMENT_ARGS[@]}"
if [ ${#PLUGIN_NODEPS[@]} -gt 0 ]; then
    echo ""
    echo "📥 Zuletzt ohne eigene Abhängigkeiten:"
    NODEPS_ARGS=()
    for file in "${PLUGIN_NODEPS[@]}"; do
        echo "   • ${file#"$PROJECT_DIR"/}"
        NODEPS_ARGS+=(-r "$file")
    done
    pip install --no-deps --force-reinstall "${NODEPS_ARGS[@]}"
fi
echo ""
echo -e "${GREEN}✅ Alle Dependencies installiert (Versionen festgelegt)${NC}"
echo ""
echo "=================================================="
echo -e "${GREEN}✅ Python Setup abgeschlossen!${NC}"
echo "=================================================="
echo ""
echo "📊 Nützliche Befehle:"
echo "   Virtual Environment aktivieren: source venv/bin/activate"
echo "   Oberfläche bauen: ./scripts/build-frontend.sh"
echo "   AIfred starten: venv/bin/python -m aifred.server"
echo "   Tests ausführen: pytest"
echo ""
