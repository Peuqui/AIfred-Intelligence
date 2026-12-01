#!/bin/bash
#
# AIfred Intelligence - Complete Installation Script
# Installs everything: system deps, Python environment, systemd services (optional)
#
# Modes:
#   ./scripts/install-all.sh                   normal fresh-install / update
#   ./scripts/install-all.sh --dry-run         no disk writes, no apt/pip/
#                                              systemctl side-effects. Shows
#                                              what each step WOULD do.
#                                              Service diffs delegated to
#                                              install-services.sh --dry-run
#   ./scripts/install-all.sh --no-overwrite    pass --no-overwrite to the
#                                              systemd installer (keep local
#                                              service file tweaks)

set -e  # Exit on error

# ── Argument parsing ────────────────────────────────────────────
DRY_RUN=0
NO_OVERWRITE=0
for arg in "$@"; do
    case "$arg" in
        --dry-run|-n)         DRY_RUN=1 ;;
        --no-overwrite|-N)    NO_OVERWRITE=1 ;;
        --help|-h)
            sed -n '2,15p' "$0"
            exit 0
            ;;
        *)
            echo "❌ Unknown flag: $arg"
            sed -n '2,15p' "$0"
            exit 1
            ;;
    esac
done

# Build flag passthrough for the systemd sub-installer.
SYSTEMD_FLAGS=()
[ "$DRY_RUN" = "1" ]      && SYSTEMD_FLAGS+=("--dry-run")
[ "$NO_OVERWRITE" = "1" ] && SYSTEMD_FLAGS+=("--no-overwrite")

if [ "$DRY_RUN" = "1" ]; then
    echo "=================================================="
    echo "  AIfred Intelligence - Installation (DRY-RUN)"
    echo "=================================================="
    echo "  No disk writes, no apt/pip/systemctl side-effects."
    [ "$NO_OVERWRITE" = "1" ] && echo "  --no-overwrite is honored in the simulation."
    echo ""
elif [ "$NO_OVERWRITE" = "1" ]; then
    echo "=================================================="
    echo "  AIfred Intelligence - Installation (NO-OVERWRITE)"
    echo "=================================================="
    echo "  Existing systemd service files are kept untouched."
    echo ""
else
    echo "=================================================="
    echo "  AIfred Intelligence - Full installation"
    echo "=================================================="
    echo ""
fi

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Get script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

echo "📂 Project directory: $PROJECT_DIR"
echo ""

# ============================================================
# Global step verification infrastructure
# ============================================================
# Every step verifies itself after completion. Errors don't abort
# immediately (set -e is bypassed in verify_step()), they're collected
# in a global list — at the end there's a summary, and the script
# exits with code != 0 if blockers remain.
STEP_FAILURES=()      # red blockers per step
STEP_WARNINGS=()      # yellow hints per step

# verify_step <human-name> <test-cmd> [optional-fix-hint]
# Runs <test-cmd> in a subshell. Success → green ✅, otherwise
# red ❌ + hint, +1 STEP_FAILURES.
#
# IMPORTANT: this function ALWAYS returns exit 0. It only collects
# failures in the global array — the final summary at the end of the
# script decides the exit code. If verify_step returned 1 on failure,
# `set -e` would abort the script on the first failed check and skip
# all subsequent checks + the final summary.
verify_step() {
    local name="$1"
    local cmd="$2"
    local hint="${3:-}"
    if bash -c "$cmd" &>/dev/null; then
        echo -e "   ${GREEN}✅ verified:${NC} $name"
        return 0
    fi
    echo -e "   ${RED}❌ MISSING:${NC} $name"
    [ -n "$hint" ] && echo -e "      ${YELLOW}→ $hint${NC}"
    STEP_FAILURES+=("$name${hint:+  ($hint)}")
    return 0
}

# warn_step <human-name> <test-cmd> [hint]
# Like verify_step, but a yellow warning instead of red blocker
# (feature gap rather than broken install). Also ALWAYS returns
# exit 0 (see above).
warn_step() {
    local name="$1"
    local cmd="$2"
    local hint="${3:-}"
    if bash -c "$cmd" &>/dev/null; then
        echo -e "   ${GREEN}✅ verified:${NC} $name"
        return 0
    fi
    echo -e "   ${YELLOW}⚠️  missing:${NC} $name"
    [ -n "$hint" ] && echo -e "      ${YELLOW}→ $hint${NC}"
    STEP_WARNINGS+=("$name${hint:+  ($hint)}")
    return 0
}

# ask <ENV_VAR> <prompt> [line]
# Every question of this installer goes through here. When <ENV_VAR> is set,
# its value is the answer (unattended installs, e.g. a sandbox run with
# AIFRED_INSTALL_OLLAMA=n ...); without a terminal and without the variable
# the answer is empty, i.e. the question's default; otherwise the user types
# it — one key, or a whole line with "line". The answer ends up in REPLY.
ask() {
    local var="$1" prompt="$2" mode="${3:-key}"
    if [ -n "${!var+x}" ]; then
        REPLY="${!var}"
        echo "${prompt}${REPLY}   (from $var)"
    elif [ ! -t 0 ]; then
        REPLY=""
        echo "${prompt}   (default: no terminal, $var not set)"
    elif [ "$mode" = "line" ]; then
        read -r -p "$prompt" REPLY
    else
        read -r -p "$prompt" -n 1 REPLY
        echo ""
    fi
}

# step_summary <step-name>
# Shows a mini summary after each step. The hit list is shown again
# in the final summary — this is just direct per-step feedback.
step_summary() {
    local step="$1"
    echo ""
    echo -e "   ${BLUE}┄ Verification of step '$step' done${NC}"
}

# Warn if running as root — Python venv should not be owned by root
if [ "$EUID" -eq 0 ]; then
    echo -e "${RED}❌ Do NOT run with sudo.${NC}"
    echo "   System dependencies are installed with sudo specifically;"
    echo "   everything else must run as a normal user (venv owner)."
    exit 1
fi

# ============================================================
# Dry-run: skip steps 1 + 2 + 2b..2g (system deps, venv, embedding
# model, container builds). All of these are idempotent on a real run —
# already-installed packages skip themselves, the venv is reused if
# already present, ChromaDB/Whisper containers are no-ops if already
# up — so dry-running them gives no new information. The interesting
# dry-run is what install-services.sh would do to /etc/systemd/system,
# which is delegated below in Step 3.
# ============================================================
if [ "$DRY_RUN" = "1" ]; then
    echo -e "${YELLOW}📝 DRY-RUN: skipping Steps 1-2g (system deps, Python env, interface,${NC}"
    echo -e "${YELLOW}              ChromaDB, TTS-Suite, Whisper, SearXNG).${NC}"
    echo "   These steps are idempotent on a real run. To see actual"
    echo "   install effects, re-run without --dry-run."
    echo ""
else

# ============================================================
# STEP 1: System dependencies (with sudo)
# ============================================================
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Step 1/3: System dependencies${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "Required:"
echo "  • python3 (>=3.10), python3-venv, python3-pip — Python runtime + venv"
echo "  • poppler-utils — pdftotext for clean PDF indexing"
echo "  • ffmpeg        — audio concat (TTS replay, narrator)"
echo "  • bubblewrap    — sandbox for the execute_code tool (plugin sandbox)"
echo "  • polkit        — restart the TTS-Suite and GPU-Orc units without a password"
echo "  • docker + docker compose plugin — ChromaDB vector cache + Whisper STT"
echo ""

# Detect package manager
if command -v apt &>/dev/null; then
    PKG="apt"
elif command -v dnf &>/dev/null; then
    PKG="dnf"
elif command -v pacman &>/dev/null; then
    PKG="pacman"
elif command -v brew &>/dev/null; then
    PKG="brew"
else
    PKG=""
fi

# Aggregate one apt update up front so we don't run `sudo apt update`
# separately for each missing package (was: 8 packages missing → 8×
# apt update). We check all required packages once, and if ANY is
# missing we do ONE apt update. Saves 30-60s on a fresh start.
APT_UPDATED=0
apt_ensure_update() {
    if [ "$PKG" = "apt" ] && [ "$APT_UPDATED" = "0" ]; then
        echo "🔄 apt update (once)..."
        sudo apt update
        APT_UPDATED=1
    fi
}

# If any required package is missing → run apt update up front.
if [ "$PKG" = "apt" ]; then
    NEED_APT_UPDATE=0
    for cmd in python3 pdftotext ffmpeg bwrap docker; do
        command -v "$cmd" &>/dev/null || NEED_APT_UPDATE=1
    done
    python3 -c 'import ensurepip' &>/dev/null || NEED_APT_UPDATE=1
    python3 -m pip --version &>/dev/null || NEED_APT_UPDATE=1
    docker compose version &>/dev/null 2>&1 || NEED_APT_UPDATE=1
    [ "$NEED_APT_UPDATE" = "1" ] && apt_ensure_update
fi

install_one() {
    local human="$1"; shift
    local check_cmd="$1"; shift
    # Remaining args are pkg-name per manager: apt:name dnf:name pacman:name brew:name
    local apt_name="" dnf_name="" pacman_name="" brew_name=""
    for spec in "$@"; do
        case "$spec" in
            apt:*) apt_name="${spec#apt:}" ;;
            dnf:*) dnf_name="${spec#dnf:}" ;;
            pacman:*) pacman_name="${spec#pacman:}" ;;
            brew:*) brew_name="${spec#brew:}" ;;
        esac
    done

    if eval "$check_cmd" &>/dev/null; then
        echo -e "${GREEN}✅ $human already installed${NC}"
        return 0
    fi

    echo -e "${YELLOW}⚠️  $human missing — installing...${NC}"
    case "$PKG" in
        apt)    apt_ensure_update; [ -n "$apt_name" ] && sudo apt install -y $apt_name ;;
        dnf)    [ -n "$dnf_name" ]    && sudo dnf install -y $dnf_name ;;
        pacman) [ -n "$pacman_name" ] && sudo pacman -S --noconfirm $pacman_name ;;
        brew)   [ -n "$brew_name" ]   && brew install $brew_name ;;
        *)
            echo -e "${RED}❌ No known package manager — please install $human manually.${NC}"
            return 1
            ;;
    esac

    if eval "$check_cmd" &>/dev/null; then
        echo -e "${GREEN}✅ $human installed${NC}"
    else
        echo -e "${RED}❌ Failed to install $human${NC}"
        return 1
    fi
}

# Required packages (failure aborts)
install_one "Python 3" "command -v python3" \
    apt:python3 dnf:python3 pacman:python brew:python@3.12
# 'import venv' succeeds on Debian/Ubuntu without python3-venv; creating a
# venv then fails for the missing ensurepip, which only that package ships.
install_one "python3-venv (venv with ensurepip)" "python3 -c 'import ensurepip'" \
    apt:python3-venv dnf:python3 pacman:python brew:python@3.12
install_one "python3-pip" "command -v pip3 || python3 -m pip --version" \
    apt:python3-pip dnf:python3-pip pacman:python-pip brew:python@3.12
install_one "pdftotext (poppler-utils)" "command -v pdftotext" \
    apt:poppler-utils dnf:poppler-utils pacman:poppler brew:poppler
install_one "ffmpeg" "command -v ffmpeg" \
    apt:ffmpeg dnf:ffmpeg pacman:ffmpeg brew:ffmpeg
install_one "bubblewrap (bwrap)" "command -v bwrap" \
    apt:bubblewrap dnf:bubblewrap pacman:bubblewrap brew:bubblewrap
# polkit: the system units of the TTS-Suite and GPU-Orc come with a polkit rule, so this user restarts
# them (and AIfred starts the TTS-Suite) without a password. A fresh Ubuntu 24.04 container does not
# ship it, and their switch scripts stop without /etc/polkit-1/rules.d. macOS has no systemd units.
if [ "$PKG" != "brew" ]; then
    install_one "polkit (units restartable without a password)" "[ -d /etc/polkit-1/rules.d ]" \
        apt:polkitd dnf:polkit pacman:polkit
fi
# curl is needed in a moment for the Ollama installer ('curl | sh').
# Minimal images (Debian slim, some container hosts) don't ship curl
# out of the box.
install_one "curl (Ollama installer fetches install.sh via curl)" "command -v curl" \
    apt:curl dnf:curl pacman:curl brew:curl
# Ollama's installer unpacks its archive with zstd and aborts without it
# (seen on a fresh Ubuntu 24.04 minimal install).
install_one "zstd (Ollama installer unpacks with it)" "command -v zstd" \
    apt:zstd dnf:zstd pacman:zstd brew:zstd
# ca-certificates: without an up-to-date cert bundle, TLS connects to
# huggingface.co/ollama.com fail on some minimal images. Only needed
# on apt (dnf/pacman/brew ship one with their TLS tools).
if [ "$PKG" = "apt" ]; then
    install_one "ca-certificates (TLS truststore for HF/Ollama)" \
        "[ -f /etc/ssl/certs/ca-certificates.crt ]" \
        apt:ca-certificates dnf:ca-certificates pacman:ca-certificates brew:openssl
fi

# Docker + compose plugin — check separately, since compose v2 is its
# own package. Track whether we just freshly added the user to the
# docker group — that won't take effect in the current shell yet, so
# we need 'sg docker' so the later 'docker compose up -d chromadb'
# doesn't fail with a permission error.
DOCKER_GROUP_NEEDS_RELOGIN=0
if ! command -v docker &>/dev/null; then
    echo -e "${YELLOW}⚠️  docker missing — installing...${NC}"
    case "$PKG" in
        apt)    apt_ensure_update; sudo apt install -y docker.io ;;
        dnf)    sudo dnf install -y docker ;;
        pacman) sudo pacman -S --noconfirm docker ;;
        brew)   brew install --cask docker ;;
        *)      echo -e "${RED}❌ No known package manager — install docker manually: https://docs.docker.com/engine/install/${NC}"; exit 1 ;;
    esac

    # Start + enable service, add user to docker group (Linux)
    if command -v systemctl &>/dev/null; then
        sudo systemctl enable --now docker || true
    fi
    if [ "$(uname)" = "Linux" ] && getent group docker &>/dev/null; then
        if ! id -nG "$USER" | tr ' ' '\n' | grep -qx docker; then
            sudo usermod -aG docker "$USER"
            DOCKER_GROUP_NEEDS_RELOGIN=1
            echo -e "${YELLOW}ℹ️  Added $USER to 'docker' group — log out and back in for it to take effect.${NC}"
        fi
    fi
    command -v docker &>/dev/null && echo -e "${GREEN}✅ docker installed${NC}"
else
    echo -e "${GREEN}✅ docker already installed${NC}"
    # Check group membership even if docker is already there.
    if [ "$(uname)" = "Linux" ] && getent group docker &>/dev/null; then
        if ! id -nG "$USER" | tr ' ' '\n' | grep -qx docker; then
            echo -e "${YELLOW}ℹ️  $USER not in 'docker' group — adding...${NC}"
            sudo usermod -aG docker "$USER"
            DOCKER_GROUP_NEEDS_RELOGIN=1
        fi
    fi
fi

# Helper: run a docker command even if the group membership isn't
# active in the current shell yet. 'sg docker -c "<cmd>"' starts a
# subshell with the fresh group membership.
docker_run() {
    if [ "$DOCKER_GROUP_NEEDS_RELOGIN" = "1" ] && command -v sg &>/dev/null; then
        sg docker -c "$*"
    else
        bash -c "$*"
    fi
}

# docker_check <cmd> — the same for verify_step: prints <cmd> wrapped in sg
# while the fresh group membership is not active, else <cmd> itself. Without
# it every Docker check fails right after the installer set Docker up.
docker_check() {
    if [ "$DOCKER_GROUP_NEEDS_RELOGIN" = "1" ] && command -v sg &>/dev/null; then
        printf 'sg docker -c %q' "$1"
    else
        printf '%s' "$1"
    fi
}

if ! docker compose version &>/dev/null 2>&1; then
    echo -e "${YELLOW}⚠️  docker compose plugin missing — installing...${NC}"
    case "$PKG" in
        apt)
            # Ubuntu ships the plugin as docker-compose-v2 (next to its
            # docker.io); Debian 13 as docker-compose (2.x, with the plugin
            # for "docker compose"); docker-compose-plugin only exists in
            # Docker's own apt repo. Take the first one this machine offers.
            apt_ensure_update
            COMPOSE_PACKAGE=""
            for candidate in docker-compose-v2 docker-compose-plugin docker-compose; do
                if apt-cache show "$candidate" &>/dev/null; then
                    COMPOSE_PACKAGE="$candidate"
                    break
                fi
            done
            if [ -z "$COMPOSE_PACKAGE" ]; then
                echo -e "${RED}❌ No docker compose package in the apt sources — install it manually.${NC}"
                exit 1
            fi
            sudo apt install -y "$COMPOSE_PACKAGE" ;;
        dnf)    sudo dnf install -y docker-compose-plugin ;;
        pacman) sudo pacman -S --noconfirm docker-compose ;;
        brew)   brew install docker-compose ;;
        *)      echo -e "${RED}❌ Install docker compose plugin manually.${NC}"; exit 1 ;;
    esac
    docker compose version &>/dev/null && echo -e "${GREEN}✅ docker compose installed${NC}"
else
    echo -e "${GREEN}✅ docker compose already installed${NC}"
fi

# ─── Verification of step 1: each tool is callable + responds to --version ───
echo ""
echo -e "${BLUE}🔎 Verifying system dependencies...${NC}"
verify_step "python3 (>=3.10) callable" \
    "python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)'" \
    "sudo apt install python3 (or dnf/pacman/brew)"
verify_step "python3-venv: ensurepip importable" \
    "python3 -c 'import ensurepip'" \
    "sudo apt install python3-venv"
verify_step "pip3 callable" \
    "python3 -m pip --version" \
    "sudo apt install python3-pip"
verify_step "pdftotext (poppler) callable" \
    "pdftotext -v" \
    "sudo apt install poppler-utils"
verify_step "ffmpeg callable" \
    "ffmpeg -version" \
    "sudo apt install ffmpeg"
verify_step "bwrap (bubblewrap) callable" \
    "bwrap --version" \
    "sudo apt install bubblewrap"
verify_step "docker client callable" \
    "docker --version" \
    "sudo apt install docker.io"
verify_step "docker compose plugin callable" \
    "docker compose version" \
    "sudo apt install docker-compose-v2 (Ubuntu), docker-compose (Debian) or docker-compose-plugin (Docker's repo)"
verify_step "docker daemon reachable (server responds)" \
    "$(docker_check "docker info")" \
    "sudo systemctl start docker  (or log out/in if group is fresh)"
# GPU containers (Whisper STT, local TTS) need the NVIDIA Container Toolkit;
# without it docker refuses them with 'could not select device driver
# "nvidia"'. Not installed here: it needs NVIDIA's own package repository.
if command -v nvidia-smi &>/dev/null && nvidia-smi -L &>/dev/null; then
    verify_step "NVIDIA Container Toolkit (GPUs for Docker containers)" \
        "command -v nvidia-ctk" \
        "install per https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html, then: sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker"
fi

step_summary "1 — System dependencies"
echo ""
sleep 1

# ============================================================
# STEP 2: Python Environment Setup (NO sudo)
# ============================================================
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Step 2/3: Python environment setup${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""

if [ -f "$SCRIPT_DIR/setup-python.sh" ]; then
    bash "$SCRIPT_DIR/setup-python.sh"
else
    echo -e "${RED}❌ Script not found: $SCRIPT_DIR/setup-python.sh${NC}"
    exit 1
fi

echo ""
echo -e "${GREEN}✅ Python environment ready${NC}"
echo ""

# Playwright Chromium system libraries (required).
# setup-python.sh fetches the browser binary (user context). The
# system libraries (libnss3, libxkbcommon0, libasound2t64, …) need
# root → we install them here with sudo. Without them headless
# Chromium fails to start and web research over JS pages stays
# silent ("browser closed" in the logs).
#
# `playwright install-deps` detects the package manager itself
# (apt/dnf) and knows the library list per Playwright version. On
# brew/pacman/etc. Playwright just prints a hint — no failure path
# needed.
if [ -x "$PROJECT_DIR/venv/bin/playwright" ]; then
    echo -e "${BLUE}🌐 Installing Playwright Chromium system libraries (sudo)...${NC}"
    case "$PKG" in
        apt|dnf)
            if sudo "$PROJECT_DIR/venv/bin/playwright" install-deps chromium; then
                echo -e "${GREEN}✅ Playwright system libraries installed${NC}"
            else
                echo -e "${YELLOW}⚠️  playwright install-deps failed — web research with JS pages may be broken.${NC}"
                echo "   Catch up with: sudo $PROJECT_DIR/venv/bin/playwright install-deps chromium"
            fi
            ;;
        *)
            echo -e "${YELLOW}ℹ️  install-deps is only natively supported by Playwright on apt/dnf.${NC}"
            echo "   On macOS/Arch the required libs are usually already present."
            echo "   On 'browser closed' errors, consult the Playwright docs:"
            echo "   https://playwright.dev/docs/browsers#install-system-dependencies"
            ;;
    esac
    echo ""
fi

# ─── Verification of step 2: venv exists + core packages importable ───
echo -e "${BLUE}🔎 Verifying Python environment...${NC}"
verify_step "venv Python: $PROJECT_DIR/venv/bin/python" \
    "[ -x '$PROJECT_DIR/venv/bin/python' ]" \
    "Re-run scripts/setup-python.sh — venv creation failed"
verify_step "venv pip callable" \
    "'$PROJECT_DIR/venv/bin/python' -m pip --version" \
    "ensurepip problem — sudo apt install python3-venv python3-pip"
verify_step "import uvicorn (AIfred's server)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import uvicorn'" \
    "pip install -r requirements.txt in venv"
verify_step "import chromadb (vector cache client)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import chromadb'" \
    "pip install -r requirements.txt in venv"
verify_step "import ollama (embedding client)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import ollama'" \
    "pip install -r requirements.txt in venv"
verify_step "import fastapi (REST API)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import fastapi'" \
    "pip install -r requirements.txt in venv"
verify_step "import httpx (HTTP client)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import httpx'" \
    "pip install -r requirements.txt in venv"
# Vision stack: cv2 = motion detection + frame grab + pHash;
# insightface + onnxruntime-gpu = face recognition for vigilantia.
# cv2 + numpy are in requirements.txt, so hard verify_step. If
# missing, the vigilantia plugin start fails with ImportError.
verify_step "import cv2 (vision pipeline: motion, frames, pHash)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import cv2'" \
    "pip install -r requirements.txt in venv  (opencv-python-headless)"
verify_step "import numpy (cv2 + face embeddings)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import numpy'" \
    "pip install -r requirements.txt in venv"
# insightface + onnxruntime-gpu are only a soft requirement (for
# vigilantia face recognition). If the user doesn't use Vision /
# Vigilantia, an import failure isn't a blocker — hence warn_step.
warn_step "import insightface (vigilantia face recognition, optional)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import insightface'" \
    "pip install --no-deps -r requirements-nodeps.txt  (only if vigilantia is used)"
warn_step "import onnxruntime (insightface inference backend, optional)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'import onnxruntime'" \
    "pip install onnxruntime-gpu  (CUDA) or onnxruntime  (CPU-only)"
# A CPU onnxruntime installed next to onnxruntime-gpu overwrites it — face
# recognition then silently runs on the CPU.
if command -v nvidia-smi &>/dev/null && nvidia-smi -L &>/dev/null; then
    warn_step "onnxruntime offers CUDA (face recognition on the GPU)" \
        "'$PROJECT_DIR/venv/bin/python' -c 'import onnxruntime as o; assert \"CUDAExecutionProvider\" in o.get_available_providers()'" \
        "venv/bin/pip install --no-deps --force-reinstall -r requirements-nodeps.txt"
fi
# Webcam access via V4L2 requires the user account to be in the
# 'video' group. Otherwise opencv can't open /dev/video* and
# vigilantia source discovery returns "no devices" despite a
# connected camera. warn_step (no blocker — a server without a
# webcam is legitimate).
warn_step "User in 'video' group (webcam access for vigilantia)" \
    "groups | grep -qw video" \
    "sudo usermod -aG video $USER  → then log out + back in (or 'newgrp video')"
# Playwright binary + Chromium browser are required (web research
# with JS pages needs both). setup-python.sh fetches the browser
# binary, the install-deps block above pulls in the system libs.
# If both fail, web research with JS pages doesn't work — so hard
# verify_step instead of warn_step.
verify_step "playwright binary in venv" \
    "[ -x '$PROJECT_DIR/venv/bin/playwright' ]" \
    "pip install playwright in venv"
verify_step "Playwright Chromium browser installed" \
    "ls $HOME/.cache/ms-playwright/chromium-*/chrome-linux64/chrome 2>/dev/null | head -1 | grep -q ." \
    "venv/bin/playwright install chromium  (browser binary)"
# Chromium launchable — if system libs are missing (libnss3,
# libxkbcommon0, libasound2t64 etc.), the browser launch throws a
# 'browser closed unexpectedly' error. We do a real headless launch
# test that catches exactly this class of bugs.
verify_step "Playwright Chromium launchable (system libs complete)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'from playwright.sync_api import sync_playwright; p=sync_playwright().start(); b=p.chromium.launch(headless=True); b.close(); p.stop()'" \
    "sudo venv/bin/playwright install-deps chromium"

step_summary "2 — Python environment"
echo ""
sleep 1

# ============================================================
# STEP 2a: The interface (Vue, built with Node.js — NO sudo)
# ============================================================
# frontend/dist is not in the repository; the server serves it under /api/app/.
# Without a usable Node (^20.19 or >= 22.12) the user chooses: system-wide (sudo; on apt from
# NodeSource, since Ubuntu 24.04 and Debian 12 ship Node 18) or into the project folder
# (frontend/node, no sudo, the official archive from nodejs.org). The version: frontend/.node-version.
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Step 2a: Build the interface${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
# shellcheck source=node-env.sh
source "$SCRIPT_DIR/node-env.sh"

# NodeSource for apt, as its own setup script writes it: key, deb822 source, a pin above the distro's nodejs.
install_node_nodesource() {
    local major="${NODE_VERSION%%.*}"
    install_one "gnupg (reads NodeSource's key)" "command -v gpg" apt:gnupg
    sudo install -d -m 0755 /usr/share/keyrings
    curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
        | sudo gpg --dearmor --yes -o /usr/share/keyrings/nodesource.gpg
    printf 'Types: deb\nURIs: https://deb.nodesource.com/node_%s.x\nSuites: nodistro\nComponents: main\nArchitectures: %s\nSigned-By: /usr/share/keyrings/nodesource.gpg\n' \
        "$major" "$(dpkg --print-architecture)" | sudo tee /etc/apt/sources.list.d/nodesource.sources > /dev/null
    printf 'Package: nodejs\nPin: origin deb.nodesource.com\nPin-Priority: 600\n' \
        | sudo tee /etc/apt/preferences.d/nodejs > /dev/null
    sudo apt update
    sudo apt install -y nodejs
}

install_node_system() {
    case "$PKG" in
        apt)    install_node_nodesource ;;
        dnf)    sudo dnf install -y nodejs npm ;;
        pacman) sudo pacman -S --noconfirm nodejs npm ;;
        brew)   brew install node ;;
        *)      echo -e "${RED}❌ No known package manager — choose the project folder instead.${NC}"; return 1 ;;
    esac
}

# The official archive of the version in frontend/.node-version, checked against nodejs.org's SHASUMS256.txt.
install_node_local() {
    local platform name tmp
    case "$(uname -s)-$(uname -m)" in
        Linux-x86_64)  platform=linux-x64 ;;
        Linux-aarch64) platform=linux-arm64 ;;
        Darwin-arm64)  platform=darwin-arm64 ;;
        Darwin-x86_64) platform=darwin-x64 ;;
        *) echo -e "${RED}❌ No Node.js archive for $(uname -s) $(uname -m)${NC}"; return 1 ;;
    esac
    name="node-v${NODE_VERSION}-${platform}"
    tmp="$(mktemp -d)"
    curl -fsSL -o "$tmp/$name.tar.xz" "https://nodejs.org/dist/v${NODE_VERSION}/$name.tar.xz" || { rm -rf "$tmp"; return 1; }
    curl -fsSL -o "$tmp/SHASUMS256.txt" "https://nodejs.org/dist/v${NODE_VERSION}/SHASUMS256.txt" || { rm -rf "$tmp"; return 1; }
    if command -v sha256sum &>/dev/null; then
        (cd "$tmp" && grep " $name.tar.xz\$" SHASUMS256.txt | sha256sum -c -) || { rm -rf "$tmp"; return 1; }
    else
        (cd "$tmp" && grep " $name.tar.xz\$" SHASUMS256.txt | shasum -a 256 -c -) || { rm -rf "$tmp"; return 1; }
    fi
    rm -rf "$NODE_LOCAL_DIR"
    mkdir -p "$NODE_LOCAL_DIR"
    tar -xJf "$tmp/$name.tar.xz" --strip-components=1 -C "$NODE_LOCAL_DIR"
    rm -rf "$tmp"
    export PATH="$NODE_LOCAL_DIR/bin:$PATH"
}

if node_usable; then
    echo -e "${GREEN}✅ Node.js $(node --version) ($(command -v node))${NC}"
else
    if command -v node &>/dev/null; then
        echo -e "${YELLOW}⚠️  Node.js $(node --version) is too old to build the interface (^20.19 or >= 22.12).${NC}"
    else
        echo -e "${YELLOW}⚠️  Node.js missing — needed to build the interface.${NC}"
    fi
    echo "   s = system-wide (sudo; on apt from NodeSource, Node ${NODE_VERSION%%.*}.x)"
    echo "   l = into the project folder (frontend/node, Node $NODE_VERSION from nodejs.org, no sudo)"
    echo "   n = skip (the interface is not built)"
    ask AIFRED_INSTALL_NODE "Install Node.js? (S/l/n): "
    set +e
    case "$REPLY" in
        [Ll]) install_node_local ;;
        [Nn]) echo -e "${YELLOW}⏭️  Node.js skipped${NC}" ;;
        *)    install_node_system ;;
    esac
    set -e
fi
set +e
bash "$SCRIPT_DIR/build-frontend.sh"
set -e
echo ""
echo -e "${BLUE}🔎 Verifying the interface...${NC}"
verify_step "Node.js ^20.19 or >= 22.12" \
    "PROJECT_DIR='$PROJECT_DIR'; source '$SCRIPT_DIR/node-env.sh' && node_usable" \
    "re-run ./scripts/install-all.sh, or install Node.js yourself (deployment guide: Prerequisites)"
verify_step "interface built (frontend/dist/index.html)" \
    "[ -f '$PROJECT_DIR/frontend/dist/index.html' ]" \
    "./scripts/build-frontend.sh"
step_summary "2a — Interface"
echo ""

# ============================================================
# STEP 2b: Project initialization (.env, directories, embedding model)
# ============================================================
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Step 2b: Project initialization${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""

# Create .env from .env.example — only if no existing one.
if [ ! -f "$PROJECT_DIR/.env" ]; then
    if [ -f "$PROJECT_DIR/.env.example" ]; then
        cp "$PROJECT_DIR/.env.example" "$PROJECT_DIR/.env"
        chmod 600 "$PROJECT_DIR/.env"
        echo -e "${GREEN}✅ .env created from .env.example${NC}"
        echo -e "${YELLOW}   ℹ️  Don't forget to fill in API keys (BRAVE_API_KEY, TAVILY_API_KEY, …).${NC}"
    else
        echo -e "${YELLOW}⚠️  .env.example missing — skipping .env creation.${NC}"
    fi
else
    echo -e "${GREEN}✅ .env already exists${NC}"
fi

# Create the ChromaDB volume directory up front so docker doesn't
# create it as root (otherwise the user can't do backups/maintenance
# on the host filesystem later).
CHROMA_DIR="$PROJECT_DIR/data/chromadb"
if [ ! -d "$CHROMA_DIR" ]; then
    mkdir -p "$CHROMA_DIR"
    echo -e "${GREEN}✅ ChromaDB volume directory created: $CHROMA_DIR${NC}"
else
    echo -e "${GREEN}✅ ChromaDB volume directory exists${NC}"
fi

# Proactively create required data/ subdirs. The code creates them
# lazily on first access — but if data/ doesn't exist yet and e.g.
# a systemd service running as a different user accesses it, the
# permissions clash. Better to set them up once cleanly.
for sub in sessions images tts_audio html_preview logs documents audio \
           media chat_output scheduler security message_hub; do
    mkdir -p "$PROJECT_DIR/data/$sub"
done
echo -e "${GREEN}✅ data/ subdirectories created${NC}"

# Ollama check + embedding model pull.
# Ollama is not "nice to have" — the vector cache (ChromaDB) needs
# 'bge-m3' as embedding model. Without it the UI starts up, but
# every vector search (RAG, documents, memory) fails with a
# connection error against http://localhost:11434. We flag this
# clearly as strongly recommended (not as 'just one LLM backend
# among alternatives').
ollama_pull_bge_m3() {
    if timeout 10 ollama list 2>/dev/null | awk 'NR>1 {print $1}' | grep -qE '^bge-m3(:|$)'; then
        echo -e "${GREEN}✅ Embedding model 'bge-m3' already pulled${NC}"
        return 0
    fi
    echo "   Pulling embedding model 'bge-m3' (~1.2 GB, multilingual, 8192 ctx)..."
    if ollama pull bge-m3; then
        echo -e "${GREEN}✅ bge-m3 pulled successfully${NC}"
    else
        echo -e "${YELLOW}⚠️  Could not pull bge-m3 — internet ok?${NC}"
        echo "   Catch up with: ollama pull bge-m3"
    fi
}

# Starter model: one small model for chat, tools and images; the name is the Ollama default
# of the app (BACKEND_DEFAULT_MODELS), so there is a single source for it. Everything bigger the
# user chooses and downloads himself.
ollama_pull_default_model() {
    local model
    model=$(cd "$PROJECT_DIR" && AIFRED_CLI_MODE=1 venv/bin/python -c \
        "from aifred.lib.config import BACKEND_DEFAULT_MODELS; print(BACKEND_DEFAULT_MODELS['ollama']['aifred'])" | tail -1)
    if timeout 10 ollama list 2>/dev/null | awk 'NR>1 {print $1}' | grep -qx "$model"; then
        echo -e "${GREEN}✅ Starter model '$model' already pulled${NC}"
        return 0
    fi
    ask AIFRED_INSTALL_MODEL "Download the starter model '$model' (chat, tools and images in one small model)? (Y/n): "
    if [[ $REPLY =~ ^[Nn]$ ]]; then
        echo -e "${YELLOW}⏭️  Starter model skipped — pick a model in the UI and download it with: ollama pull <model>${NC}"
        STEP_WARNINGS+=("No chat model downloaded — AIfred answers nothing before you pull one  (ollama pull $model)")
    elif ollama pull "$model"; then
        echo -e "${GREEN}✅ $model pulled successfully${NC}"
    else
        echo -e "${YELLOW}⚠️  Could not pull $model — internet ok?${NC}"
        STEP_WARNINGS+=("Starter model '$model' not downloaded  (ollama pull $model)")
    fi
}

echo ""
echo "🦙 Ollama (embedding provider + starter LLM backend)..."
echo "   Note: Ollama provides 'bge-m3' embeddings for the ChromaDB"
echo "   vector cache. Without bge-m3 every vector search fails"
echo "   (RAG, document index, memory). De-facto required."
echo ""
if command -v ollama &>/dev/null; then
    echo -e "${GREEN}✅ ollama installed ($(ollama --version 2>&1 | head -1))${NC}"
    # Check if the Ollama daemon is reachable (otherwise 'ollama list' hangs).
    if ! timeout 5 ollama list &>/dev/null; then
        echo -e "${YELLOW}⚠️  Ollama daemon not reachable — bge-m3 pull skipped.${NC}"
        echo "   Start the daemon: ollama serve     (or via systemd: sudo systemctl start ollama)"
        echo "   Catch up:         ollama pull bge-m3"
    else
        ollama_pull_bge_m3
        ollama_pull_default_model
    fi
else
    echo -e "${YELLOW}⚠️  ollama not found — STRONGLY recommended to install.${NC}"
    echo ""
    echo "   The official installer is a pipe-to-shell:"
    echo "       curl -fsSL https://ollama.com/install.sh | sh"
    echo "   It detects the hardware (CUDA/ROCm/CPU) automatically, writes a"
    echo "   systemd unit, creates the 'ollama' system user and starts the"
    echo "   daemon. Source + instructions: https://ollama.com/download/linux"
    echo ""
    # Default YES — those who really don't want embeddings can skip.
    ask AIFRED_INSTALL_OLLAMA "Install Ollama now (curl | sh)? (Y/n): "
    OLLAMA_REPLY="$REPLY"
    if [[ ! $OLLAMA_REPLY =~ ^[Nn]$ ]]; then
        if ! command -v curl &>/dev/null; then
            echo -e "${RED}❌ curl missing — please run 'sudo apt install curl' first (or dnf/pacman/brew).${NC}"
        else
            echo "   Downloading and running the Ollama installer..."
            if curl -fsSL https://ollama.com/install.sh | sh; then
                echo -e "${GREEN}✅ Ollama installer done${NC}"
                # Give the daemon a moment to come up via systemd.
                for _ in 1 2 3 4 5 6 7 8 9 10; do
                    timeout 2 ollama list &>/dev/null && break
                    sleep 1
                done

                if timeout 5 ollama list &>/dev/null; then
                    ollama_pull_bge_m3
                    ollama_pull_default_model
                else
                    echo -e "${YELLOW}⚠️  Ollama daemon not yet responding.${NC}"
                    echo "   After reboot/login catch up with:  ollama pull bge-m3"
                fi
            else
                echo -e "${RED}❌ Ollama installation failed.${NC}"
                echo "   Catch up manually: curl -fsSL https://ollama.com/install.sh | sh"
            fi
        fi
    else
        echo -e "${YELLOW}⏭️  Ollama installation skipped.${NC}"
        echo -e "${YELLOW}   ⚠️  CAUTION: Vector cache (RAG, documents, memory) will NOT work without bge-m3.${NC}"
        echo "   Catch up later:"
        echo "       curl -fsSL https://ollama.com/install.sh | sh"
        echo "       ollama pull bge-m3                  # embeddings (required for vector cache)"
        echo "       ollama pull qwen3.5:4b              # starter model (chat, tools, images)"
    fi
fi
echo ""

# ─── Verification of step 2b: .env, data subdirs, Ollama + bge-m3 ───
echo -e "${BLUE}🔎 Verifying project initialization...${NC}"
verify_step ".env exists" \
    "[ -f '$PROJECT_DIR/.env' ]" \
    "cp .env.example .env"
verify_step "data/chromadb/ volume directory exists" \
    "[ -d '$PROJECT_DIR/data/chromadb' ]" \
    "mkdir -p data/chromadb"
# Check each data subdir individually — the code creates them lazily,
# but if e.g. a systemd service writes as a different user, there are
# permission issues.
for sub in sessions images tts_audio html_preview logs documents audio \
           media chat_output scheduler security message_hub; do
    verify_step "data/$sub exists" \
        "[ -d '$PROJECT_DIR/data/$sub' ]" \
        "mkdir -p '$PROJECT_DIR/data/$sub'"
done
# Ollama setup — warning (yellow), AIfred starts without it too, but
# vector cache fails.
if command -v ollama &>/dev/null; then
    warn_step "Ollama daemon responds" \
        "timeout 5 ollama list" \
        "ollama serve  (or sudo systemctl start ollama)"
    warn_step "Embedding model 'bge-m3' available" \
        "timeout 10 ollama list | awk 'NR>1{print \$1}' | grep -qE '^bge-m3(:|\$)'" \
        "ollama pull bge-m3"
else
    warn_step "ollama installed" "command -v ollama" \
        "curl -fsSL https://ollama.com/install.sh | sh"
fi

step_summary "2b — Project initialization"
echo ""

# ============================================================
# STEP 2c: Start ChromaDB (vector store) + SearXNG (web research)
# ============================================================
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Step 2c: Start ChromaDB + SearXNG containers${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "ChromaDB is required for the vector store (RAG, documents, memory),"
echo "SearXNG for web research."
echo "Started independently of the systemd setup via docker compose"
echo "so AIfred is immediately runnable even without the systemd path."
echo ""

# docker-compose.yml requires SEARXNG_SECRET (no literal fallback — a
# default in the file would be the same, publicly known secret for every
# install). Generated once per machine into docker/.env (gitignored), which
# compose reads automatically; later runs keep the existing value.
if [ ! -f "$PROJECT_DIR/docker/.env" ] || ! grep -q "^SEARXNG_SECRET=" "$PROJECT_DIR/docker/.env"; then
    echo "SEARXNG_SECRET=$(python3 -c 'import secrets; print(secrets.token_hex(32))')" >> "$PROJECT_DIR/docker/.env"
    chmod 600 "$PROJECT_DIR/docker/.env"
    echo -e "${GREEN}✅ Generated SEARXNG_SECRET in docker/.env${NC}"
fi

CHROMA_STARTED=0
if command -v docker &>/dev/null && docker compose version &>/dev/null 2>&1; then
    # Check if the container is already running (idempotent — re-runs
    # should not disturb).
    if docker_run "docker ps --format '{{.Names}}' 2>/dev/null | grep -qx aifred-chromadb" \
       && docker_run "docker ps --format '{{.Names}}' 2>/dev/null | grep -qx aifred-searxng"; then
        echo -e "${GREEN}✅ Containers 'aifred-chromadb' + 'aifred-searxng' already running${NC}"
        CHROMA_STARTED=1
    else
        echo "   Starting ChromaDB + SearXNG containers..."
        if docker_run "cd '$PROJECT_DIR/docker' && docker compose up -d chromadb searxng"; then
            echo -e "${GREEN}✅ docker compose up -d chromadb searxng (exit 0)${NC}"
            CHROMA_STARTED=1
        else
            echo -e "${YELLOW}⚠️  'docker compose up -d chromadb searxng' failed.${NC}"
            echo "   Possible causes:"
            echo "     • docker daemon not running (sudo systemctl start docker)"
            echo "     • user not yet active in docker group (log out + in)"
            echo "   Catch up manually:"
            echo "       cd $PROJECT_DIR/docker && docker compose up -d chromadb searxng"
        fi
    fi
else
    echo -e "${YELLOW}⚠️  docker / docker compose not available — ChromaDB + SearXNG not started.${NC}"
    echo "   Catch up once docker works:"
    echo "       cd $PROJECT_DIR/docker && docker compose up -d chromadb searxng"
fi

# ─── Verification of step 2c: container running + healthy + responding ───
# If the container couldn't start (CHROMA_STARTED=0), the following
# checks all go red — that's intentional, because ChromaDB is required
# for the vector cache (RAG, memory, documents).
echo ""
echo -e "${BLUE}🔎 Verifying ChromaDB service...${NC}"

# Container-running check (uses docker_run for correct group membership).
if docker_run "docker ps --filter name=^/aifred-chromadb\$ --filter status=running --format '{{.Names}}' | grep -qx aifred-chromadb"; then
    echo -e "   ${GREEN}✅ verified:${NC} Container 'aifred-chromadb' running"
else
    echo -e "   ${RED}❌ MISSING:${NC} Container 'aifred-chromadb' not running"
    echo -e "      ${YELLOW}→ cd docker && docker compose up -d chromadb${NC}"
    STEP_FAILURES+=("ChromaDB container not running")
fi

# Health status: docker-compose.yml sets a TCP health check on port
# 8000 (interval=30s, retries=3, start_period=10s). On a fresh start
# the image pull (chromadb/chroma:latest ~200 MB) is added on top, so
# we poll generously for 120s. As long as the status is "starting"
# (health check not yet through), that doesn't count as a failure.
echo "   ⏳ Waiting for container health (max 120s, probing every 2s)..."
chroma_healthy=0
chroma_no_healthcheck=0
chroma_last_state=""
for _ in $(seq 1 60); do
    state="$(docker_run "docker inspect --format '{{.State.Health.Status}}' aifred-chromadb 2>/dev/null" 2>/dev/null || echo "")"
    chroma_last_state="$state"
    if [ "$state" = "healthy" ]; then
        chroma_healthy=1
        break
    fi
    if [ -z "$state" ] || [ "$state" = "<no value>" ]; then
        # Image has no healthcheck — use running as a proxy.
        running="$(docker_run "docker inspect --format '{{.State.Running}}' aifred-chromadb 2>/dev/null" 2>/dev/null || echo "false")"
        if [ "$running" = "true" ]; then
            chroma_no_healthcheck=1
            break
        fi
    fi
    # "starting" or "unhealthy" → keep polling (fresh-start tolerance)
    sleep 2
done
if [ "$chroma_healthy" = "1" ]; then
    echo -e "   ${GREEN}✅ verified:${NC} Container health = 'healthy'"
elif [ "$chroma_no_healthcheck" = "1" ]; then
    echo -e "   ${GREEN}✅ verified:${NC} Container running (no healthcheck in image)"
elif [ "$chroma_last_state" = "starting" ]; then
    # Healthcheck still running (start_period 10s + interval 30s +
    # retries 3 = max ~100s). If the port heartbeat below succeeds
    # that's ok — we only emit a warning here, not a blocker.
    echo -e "   ${YELLOW}⚠️  Container health still 'starting' after 120s — heartbeat probe decides${NC}"
    STEP_WARNINGS+=("ChromaDB container health still 'starting' after 120s — heartbeat probe below decides")
else
    echo -e "   ${RED}❌ MISSING:${NC} Container not healthy after 120s (status: ${chroma_last_state:-unknown})"
    echo -e "      ${YELLOW}→ docker logs aifred-chromadb${NC}"
    STEP_FAILURES+=("ChromaDB container not healthy after 120s")
fi

# HTTP heartbeat. Chroma 0.4.x: /api/v1/heartbeat, Chroma 0.5+/0.6+:
# /api/v2/heartbeat. We try both; if neither answers (e.g. too early)
# a TCP probe acts as final anchor (says: port open, HTTP layer
# questionable). 15 × 2s = 30s probe — on a fresh start the HTTP
# layer can briefly not answer even after container start, even if
# health is already healthy.
chroma_http_ok=0
for _ in $(seq 1 15); do
    if curl -sf --max-time 5 http://localhost:8000/api/v2/heartbeat -o /dev/null 2>/dev/null \
       || curl -sf --max-time 5 http://localhost:8000/api/v1/heartbeat -o /dev/null 2>/dev/null; then
        chroma_http_ok=1
        break
    fi
    sleep 2
done
if [ "$chroma_http_ok" = "1" ]; then
    echo -e "   ${GREEN}✅ verified:${NC} ChromaDB HTTP heartbeat responds (port 8000)"
elif (echo > /dev/tcp/localhost/8000) &>/dev/null; then
    echo -e "   ${YELLOW}⚠️  Port 8000 open, but no heartbeat — maybe still warming up${NC}"
    STEP_WARNINGS+=("ChromaDB heartbeat doesn't respond (port open, API not ready yet?)")
else
    echo -e "   ${RED}❌ MISSING:${NC} ChromaDB responds neither via HTTP nor TCP on port 8000"
    echo -e "      ${YELLOW}→ docker logs aifred-chromadb${NC}"
    STEP_FAILURES+=("ChromaDB port 8000 not reachable")
fi

# SearXNG: a JSON search on the loopback port proves the container is up AND
# the JSON format is enabled in docker/searxng/settings.yml (AIfred needs it).
echo ""
echo -e "${BLUE}🔎 Verifying SearXNG service...${NC}"
searxng_ok=0
for _ in $(seq 1 15); do
    if curl -sf --max-time 10 "http://127.0.0.1:8888/search?q=test&format=json" -o /dev/null 2>/dev/null; then
        searxng_ok=1
        break
    fi
    sleep 2
done
if [ "$searxng_ok" = "1" ]; then
    echo -e "   ${GREEN}✅ verified:${NC} SearXNG answers JSON searches (port 8888)"
else
    echo -e "   ${RED}❌ MISSING:${NC} SearXNG does not answer on port 8888"
    echo -e "      ${YELLOW}→ docker logs aifred-searxng${NC}"
    STEP_FAILURES+=("SearXNG not reachable on port 8888")
fi

step_summary "2c — ChromaDB + SearXNG containers"
echo ""
sleep 1

# ============================================================
# STEP 2d: TTS-Suite (spoken output — its own service, its own repo)
# ============================================================
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Step 2d: TTS-Suite (spoken output)${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "All spoken output (browser, Echo, announcements, narrator) comes from the TTS-Suite,"
echo "a separate service on 127.0.0.1:5090 with its own repo:"
echo "https://github.com/Peuqui/TTS-Suite"
echo "It runs the engines (XTTS, Qwen3-TTS, ...) as Docker containers on demand and carries"
echo "the voices; cloud keys and further machines are set on its own web page afterwards."
echo ""

TTS_SUITE_REPO_URL="https://github.com/Peuqui/TTS-Suite.git"
# Next to AIfred, like the STT-Suite.
TTS_SUITE_DIR="$(dirname "$PROJECT_DIR")/TTS-Suite"
TTS_SUITE_DIR_FROM_ENV=$(grep -E "^TTS_SUITE_DIR=" "$PROJECT_DIR/.env" 2>/dev/null | tail -1 | cut -d= -f2-)
if [ -n "$TTS_SUITE_DIR_FROM_ENV" ]; then
    TTS_SUITE_DIR="$TTS_SUITE_DIR_FROM_ENV"
fi

TTS_SUITE_INSTALLED=0
TTS_SUITE_CHECKOUT_OK=0
if [ -d "$TTS_SUITE_DIR/.git" ]; then
    echo "   Updating TTS-Suite in $TTS_SUITE_DIR ..."
    if ! git -C "$TTS_SUITE_DIR" pull --ff-only; then
        echo -e "${YELLOW}⚠️  git pull failed — installing from the current checkout.${NC}"
        STEP_WARNINGS+=("TTS-Suite not updated (git pull failed in $TTS_SUITE_DIR)")
    fi
    TTS_SUITE_CHECKOUT_OK=1
else
    echo "   Cloning TTS-Suite into $TTS_SUITE_DIR ..."
    if git clone "$TTS_SUITE_REPO_URL" "$TTS_SUITE_DIR"; then
        TTS_SUITE_CHECKOUT_OK=1
    else
        echo -e "${YELLOW}⚠️  git clone of $TTS_SUITE_REPO_URL failed.${NC}"
    fi
fi

if [ "$TTS_SUITE_CHECKOUT_OK" = "1" ]; then
    # venv, command, token and first configuration (voices of the clone, pronunciation of AIfred)
    if bash "$TTS_SUITE_DIR/deploy/install.sh"; then
        TTS_SUITE_INSTALLED=1
    else
        echo -e "${YELLOW}⚠️  deploy/install.sh of the TTS-Suite failed.${NC}"
    fi
fi

TTS_SUITE_UNIT=0
if [ "$TTS_SUITE_INSTALLED" = "1" ]; then
    echo ""
    echo "AIfred starts the service when it is needed. That works through the system unit"
    echo "tts-suite@$USER with a polkit rule (one sudo step); without it the service runs as"
    echo "a user service and has to be started by hand after a reboot."
    ask AIFRED_INSTALL_TTS_SYSTEMD "Install the TTS-Suite as system service tts-suite@$USER? Needs sudo. (Y/n): "
    if [[ ! $REPLY =~ ^[Nn]$ ]]; then
        if sudo bash "$TTS_SUITE_DIR/deploy/switch-to-system-unit.sh" "$USER"; then
            TTS_SUITE_UNIT=1
        else
            echo -e "${YELLOW}⚠️  switch-to-system-unit.sh failed.${NC}"
            STEP_WARNINGS+=("TTS-Suite system unit not installed — sudo bash $TTS_SUITE_DIR/deploy/switch-to-system-unit.sh $USER")
        fi
    elif command -v systemctl &>/dev/null && systemctl --user enable --now tts-suite; then
        echo -e "${GREEN}✅ TTS-Suite runs as user service${NC}"
    else
        STEP_WARNINGS+=("TTS-Suite not started — systemctl --user enable --now tts-suite")
    fi
fi

# Verification — the service answers on port 5090.
echo ""
echo -e "${BLUE}🔎 Verifying TTS-Suite...${NC}"
if [ "$TTS_SUITE_INSTALLED" = "1" ]; then
    tts_ok=0
    for _ in $(seq 1 30); do
        if curl -sf --max-time 3 http://127.0.0.1:5090/health -o /dev/null 2>/dev/null; then
            tts_ok=1
            break
        fi
        sleep 2
    done
    if [ "$tts_ok" = "1" ]; then
        echo -e "   ${GREEN}✅ verified:${NC} TTS-Suite /health responds (port 5090)"
    else
        echo -e "   ${YELLOW}⚠️  TTS-Suite /health not ready after 60s${NC}"
        STEP_WARNINGS+=("TTS-Suite not answering on port 5090 — systemctl status tts-suite@$USER (or --user tts-suite)")
    fi
    if ! docker compose version &>/dev/null 2>&1; then
        STEP_WARNINGS+=("TTS-Suite: docker compose missing — the local engines (XTTS, Qwen3-TTS) cannot start; cloud engines and the browser voice still work")
    fi
else
    STEP_WARNINGS+=("TTS-Suite not installed — spoken output falls back to the browser voice (see $TTS_SUITE_REPO_URL)")
fi
step_summary "2d — TTS-Suite"
echo ""
sleep 1

# ============================================================
# STEP 2e: Whisper STT (required — voice input in the UI)
# ============================================================
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Step 2e: Whisper STT (voice input)${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "Whisper STT is the speech recognition behind the voice-input button in the UI."
echo "Runs as its own Docker container (faster-whisper, CPU+GPU dual device)"
echo "from its own repo: https://github.com/Peuqui/STT-Suite"
echo "First start: image build takes 5-10 min + model pull (~1.5 GB for 'medium')."
echo ""

STT_SUITE_REPO_URL="https://github.com/Peuqui/STT-Suite.git"
# Same default as STT_SUITE_DIR in aifred/lib/config.py: next to AIfred.
STT_SUITE_DIR="$(dirname "$PROJECT_DIR")/STT-Suite"
STT_SUITE_DIR_FROM_ENV=$(grep -E "^STT_SUITE_DIR=" "$PROJECT_DIR/.env" 2>/dev/null | tail -1 | cut -d= -f2-)
if [ -n "$STT_SUITE_DIR_FROM_ENV" ]; then
    STT_SUITE_DIR="$STT_SUITE_DIR_FROM_ENV"
fi

WHISPER_STARTED=0
if command -v docker &>/dev/null && docker compose version &>/dev/null 2>&1; then
    WHISPER_CHECKOUT_OK=0
    if [ -d "$STT_SUITE_DIR/.git" ]; then
        echo "   Updating STT-Suite in $STT_SUITE_DIR ..."
        if ! git -C "$STT_SUITE_DIR" pull --ff-only; then
            echo -e "${YELLOW}⚠️  git pull failed — building from the current checkout.${NC}"
            STEP_WARNINGS+=("STT-Suite not updated (git pull failed in $STT_SUITE_DIR)")
        fi
        WHISPER_CHECKOUT_OK=1
    else
        echo "   Cloning STT-Suite into $STT_SUITE_DIR ..."
        if git clone "$STT_SUITE_REPO_URL" "$STT_SUITE_DIR"; then
            WHISPER_CHECKOUT_OK=1
        else
            echo -e "${YELLOW}⚠️  git clone of $STT_SUITE_REPO_URL failed.${NC}"
        fi
    fi

    if [ "$WHISPER_CHECKOUT_OK" = "1" ]; then
        # Until 10/2026 Whisper lived in AIfred's docker/whisper/ and the container was called
        # 'whisper-stt' (volumes 'whisper_models' / 'whisper_state'). The STT-Suite names container,
        # image, project and volumes 'stt-suite' / 'stt_suite_*' and uses the same port 5080, so the
        # old container has to go before the new one can start. The old models stay in their volume;
        # the STT-Suite README says how to copy them (otherwise they download again).
        if [ -n "$(docker_run "docker ps -a --filter name=^whisper-stt\$ --format '{{.Names}}'")" ]; then
            echo -e "${YELLOW}ℹ️  Whisper STT is now the STT-Suite (container 'stt-suite').${NC}"
            echo "   Removing the old container 'whisper-stt'; its models stay in the volume"
            echo "   'whisper_models' (copy: see the STT-Suite README, 'Updating')."
            docker_run "docker rm -f whisper-stt" >/dev/null
        fi

        # Without an NVIDIA GPU the base compose file cannot start (it reserves one): add the CPU variant.
        WHISPER_COMPOSE_FILES="-f docker-compose.yml"
        if ! command -v nvidia-smi &>/dev/null || ! nvidia-smi -L &>/dev/null; then
            WHISPER_COMPOSE_FILES="-f docker-compose.yml -f docker-compose.cpu.yml"
            echo -e "${YELLOW}ℹ️  No NVIDIA GPU found — Whisper STT runs on the CPU only.${NC}"
        fi

        echo "   Building + starting Whisper container (can take a while on first run)..."
        if docker_run "cd '$STT_SUITE_DIR' && docker compose $WHISPER_COMPOSE_FILES up -d --build"; then
            echo -e "${GREEN}✅ Whisper container running${NC}"
            WHISPER_STARTED=1
        else
            echo -e "${YELLOW}⚠️  Whisper build/start failed.${NC}"
            echo "   Catch up manually:"
            echo "       cd $STT_SUITE_DIR && docker compose $WHISPER_COMPOSE_FILES up -d --build"
        fi
    fi
else
    echo -e "${YELLOW}⚠️  docker / docker compose not available — skipped.${NC}"
fi

# Verification — container running + port 5080 (external) listens.
echo ""
echo -e "${BLUE}🔎 Verifying Whisper STT...${NC}"
if [ "$WHISPER_STARTED" = "1" ]; then
    verify_step "stt-suite container running" \
        "$(docker_check "docker ps --format '{{.Names}}' | grep -qx stt-suite")" \
        "cd '$STT_SUITE_DIR' && docker compose up -d --build"
    # Healthcheck inside the container: 30s interval + start_period 60s.
    # Poll generously because the model pull on a fresh start takes
    # 1-2 min.
    echo "   ⏳ Waiting for Whisper health (max 180s — first start loads 'medium' model)..."
    whisper_ok=0
    for _ in $(seq 1 90); do
        if curl -sf --max-time 5 http://localhost:5080/health -o /dev/null 2>/dev/null; then
            whisper_ok=1
            break
        fi
        sleep 2
    done
    if [ "$whisper_ok" = "1" ]; then
        echo -e "   ${GREEN}✅ verified:${NC} Whisper /health responds (port 5080)"
    else
        echo -e "   ${YELLOW}⚠️  Whisper /health not ready after 180s${NC}"
        echo -e "      ${YELLOW}→ docker logs stt-suite -f${NC}"
        STEP_WARNINGS+=("Whisper STT taking longer to come up — check docker logs stt-suite")
    fi
else
    STEP_WARNINGS+=("Whisper STT not started — voice input in the UI won't work (see $STT_SUITE_REPO_URL)")
fi
step_summary "2e — Whisper STT"
echo ""
sleep 1

# ============================================================
# STEP 2f: SearXNG (required — privacy-friendly web search)
# ============================================================
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Step 2f: SearXNG (web search)${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "SearXNG is the local, privacy-friendly meta search engine that"
echo "AIfred's web research uses (alternative/complement to Brave + Tavily)."
echo "Defined in docker-compose.yml under 'profiles: [full]' — we start"
echo "it explicitly with --profile full."
echo ""

SEARXNG_STARTED=0
if [ -f "$PROJECT_DIR/docker/docker-compose.yml" ] \
   && command -v docker &>/dev/null \
   && docker compose version &>/dev/null 2>&1; then
    if docker_run "docker ps --format '{{.Names}}' | grep -qx searxng"; then
        echo -e "${GREEN}✅ SearXNG container 'searxng' already running${NC}"
        SEARXNG_STARTED=1
    else
        echo "   Starting SearXNG container..."
        if docker_run "cd '$PROJECT_DIR/docker' && docker compose --profile full up -d searxng"; then
            echo -e "${GREEN}✅ SearXNG started${NC}"
            SEARXNG_STARTED=1
        else
            echo -e "${YELLOW}⚠️  SearXNG start failed.${NC}"
            echo "   Catch up manually:"
            echo "       cd $PROJECT_DIR/docker && docker compose --profile full up -d searxng"
        fi
    fi
else
    echo -e "${YELLOW}⚠️  docker / docker compose not available — skipped.${NC}"
fi

echo ""
echo -e "${BLUE}🔎 Verifying SearXNG...${NC}"
if [ "$SEARXNG_STARTED" = "1" ]; then
    verify_step "searxng container running" \
        "$(docker_check "docker ps --format '{{.Names}}' | grep -qx aifred-searxng")" \
        "cd docker && docker compose --profile full up -d searxng"
    # SearXNG needs a few seconds before HTTP responds — image usually
    # already pulled (~50 MB), actual boot ~5s. 60s polling generous.
    echo "   ⏳ Waiting for SearXNG (port 8888, max 60s)..."
    searxng_ok=0
    for _ in $(seq 1 30); do
        if curl -sf --max-time 5 http://localhost:8888/ -o /dev/null 2>/dev/null; then
            searxng_ok=1
            break
        fi
        sleep 2
    done
    if [ "$searxng_ok" = "1" ]; then
        echo -e "   ${GREEN}✅ verified:${NC} SearXNG responds on port 8888"
    else
        echo -e "   ${YELLOW}⚠️  SearXNG not ready after 60s${NC}"
        echo -e "      ${YELLOW}→ docker logs searxng -f${NC}"
        STEP_WARNINGS+=("SearXNG not ready yet — web research falls back to Brave/Tavily")
    fi
else
    STEP_WARNINGS+=("SearXNG not started — web research uses only Brave/Tavily (if API keys are set)")
fi
step_summary "2f — SearXNG"
echo ""
sleep 1

# ============================================================
# STEP 2g: GPU-Orc (clears the cards before a model loads — its own service, its own repo)
# ============================================================
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Step 2g: GPU-Orc (frees the GPUs before a load)${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "Before a model or the image describer loads, AIfred asks GPU-Orc to clear its cards:"
echo "GPU-Orc asks the STT-Suite, the TTS-Suite and llama-swap to let go of what they hold there."
echo "A separate service on 127.0.0.1:5070 with its own repo:"
echo "https://github.com/Peuqui/GPU-Orc"
echo "Without it every load says so in the log, and the describer finds no room next to the model."
echo ""

GPU_ORC_REPO_URL="https://github.com/Peuqui/GPU-Orc.git"
# Next to AIfred, like the STT-Suite and the TTS-Suite.
GPU_ORC_DIR="$(dirname "$PROJECT_DIR")/GPU-Orc"
GPU_ORC_DIR_FROM_ENV=$(grep -E "^GPU_ORC_DIR=" "$PROJECT_DIR/.env" 2>/dev/null | tail -1 | cut -d= -f2-)
if [ -n "$GPU_ORC_DIR_FROM_ENV" ]; then
    GPU_ORC_DIR="$GPU_ORC_DIR_FROM_ENV"
fi

GPU_ORC_INSTALLED=0
GPU_ORC_CHECKOUT_OK=0
if [ -d "$GPU_ORC_DIR/.git" ]; then
    echo "   Updating GPU-Orc in $GPU_ORC_DIR ..."
    if ! git -C "$GPU_ORC_DIR" pull --ff-only; then
        echo -e "${YELLOW}⚠️  git pull failed — installing from the current checkout.${NC}"
        STEP_WARNINGS+=("GPU-Orc not updated (git pull failed in $GPU_ORC_DIR)")
    fi
    GPU_ORC_CHECKOUT_OK=1
else
    echo "   Cloning GPU-Orc into $GPU_ORC_DIR ..."
    if git clone "$GPU_ORC_REPO_URL" "$GPU_ORC_DIR"; then
        GPU_ORC_CHECKOUT_OK=1
    else
        echo -e "${YELLOW}⚠️  git clone of $GPU_ORC_REPO_URL failed.${NC}"
    fi
fi

if [ "$GPU_ORC_CHECKOUT_OK" = "1" ]; then
    # venv, command, user unit and first configuration (STT-Suite, TTS-Suite, llama-swap at the
    # addresses AIfred uses; an existing configuration is kept)
    if bash "$GPU_ORC_DIR/deploy/install.sh"; then
        GPU_ORC_INSTALLED=1
    else
        echo -e "${YELLOW}⚠️  deploy/install.sh of GPU-Orc failed.${NC}"
    fi
fi

if [ "$GPU_ORC_INSTALLED" = "1" ]; then
    echo ""
    # System and user unit share port 5070: once the system unit is set up, never enable the user unit.
    if systemctl is-enabled --quiet "gpu-orc@$USER" 2>/dev/null; then
        echo "   GPU-Orc runs as system service gpu-orc@$USER — restarting it with the new code ..."
        if systemctl restart "gpu-orc@$USER"; then
            echo -e "${GREEN}✅ gpu-orc@$USER restarted${NC}"
        else
            STEP_WARNINGS+=("gpu-orc@$USER not restarted (no polkit rule yet?) — sudo bash $GPU_ORC_DIR/deploy/switch-to-system-unit.sh $USER")
        fi
    else
        echo "GPU-Orc has to run whenever AIfred loads a model. The system unit gpu-orc@$USER starts it"
        echo "at boot without a login and comes with a polkit rule to restart it (one sudo step);"
        echo "without it the service runs as a user service of your login."
        ask AIFRED_INSTALL_GPU_ORC_SYSTEMD "Install GPU-Orc as system service gpu-orc@$USER? Needs sudo. (Y/n): "
        if [[ ! $REPLY =~ ^[Nn]$ ]]; then
            if ! sudo bash "$GPU_ORC_DIR/deploy/switch-to-system-unit.sh" "$USER"; then
                echo -e "${YELLOW}⚠️  switch-to-system-unit.sh failed.${NC}"
                STEP_WARNINGS+=("GPU-Orc system unit not installed — sudo bash $GPU_ORC_DIR/deploy/switch-to-system-unit.sh $USER")
            fi
        elif command -v systemctl &>/dev/null && systemctl --user enable gpu-orc && systemctl --user restart gpu-orc; then
            echo -e "${GREEN}✅ GPU-Orc runs as user service${NC}"
        else
            STEP_WARNINGS+=("GPU-Orc not started — systemctl --user enable --now gpu-orc")
        fi
    fi
fi

# Verification — the service answers on port 5070.
echo ""
echo -e "${BLUE}🔎 Verifying GPU-Orc...${NC}"
if [ "$GPU_ORC_INSTALLED" = "1" ]; then
    gpu_orc_ok=0
    for _ in $(seq 1 15); do
        if curl -sf --max-time 3 http://127.0.0.1:5070/health -o /dev/null 2>/dev/null; then
            gpu_orc_ok=1
            break
        fi
        sleep 2
    done
    if [ "$gpu_orc_ok" = "1" ]; then
        echo -e "   ${GREEN}✅ verified:${NC} GPU-Orc /health responds (port 5070)"
    else
        echo -e "   ${YELLOW}⚠️  GPU-Orc /health not ready after 30s${NC}"
        STEP_WARNINGS+=("GPU-Orc not answering on port 5070 — systemctl status gpu-orc@$USER (or --user gpu-orc)")
    fi
else
    STEP_WARNINGS+=("GPU-Orc not installed — AIfred loads models without clearing the cards (see $GPU_ORC_REPO_URL)")
    # Without GPU-Orc its default address would be asked before every request (the hold) and warn every time:
    # switch it off explicitly. A GPU_ORC_URL the .env has already is kept.
    if grep -q "^GPU_ORC_URL=" "$PROJECT_DIR/.env" 2>/dev/null; then
        echo -e "${GREEN}✅ GPU_ORC_URL already set in .env — kept${NC}"
    else
        printf '\n# GPU-Orc is not installed here: empty = off (nothing is asked, models load directly)\nGPU_ORC_URL=\n' >> "$PROJECT_DIR/.env"
        echo -e "${GREEN}✅ GPU_ORC_URL= (GPU-Orc off) written to .env${NC}"
    fi
fi
step_summary "2g — GPU-Orc"
echo ""

fi  # end of "if [ "$DRY_RUN" = "1" ] / else" — steps 1-2g

# The first user comes before the services: creating it writes
# MESSAGE_HUB_OWNER to .env, and AIfred refuses to start without it.
echo ""
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Create whitelist user${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "AIfred needs at least one whitelist user so someone can register"
echo "in the web UI. Without this entry registration rejects every"
echo "username — the UI loads but no one gets in."
echo "This first user also owns the sessions the Message Hub creates"
echo "(Telegram, Discord, e-mail, FreeEcho.2, scheduler) — MESSAGE_HUB_OWNER."
echo ""

# Tracking flag for the final summary (health check reads it).
WHITELIST_USER_CREATED=0

if [ "$DRY_RUN" = "1" ]; then
    if [ -f "$PROJECT_DIR/data/allowed_users.json" ]; then
        echo -e "${YELLOW}📝 DRY-RUN: allowed_users.json already exists — would be skipped.${NC}"
    else
        echo -e "${YELLOW}📝 DRY-RUN: WOULD prompt for whitelist user (writes data/allowed_users.json).${NC}"
    fi
    echo ""
else

# Repeat until a user is created OR the user explicitly types
# 'skip'. This avoids the common silent-fail case where enter-enter
# leads to a skipped step.
while true; do
    ask AIFRED_INSTALL_USER "Username [$USER] (skip = skip with warning): " line
    WHITELIST_USER="${REPLY:-$USER}"
    if [ "$WHITELIST_USER" = "skip" ]; then
        echo -e "${YELLOW}⚠️  Whitelist user creation skipped.${NC}"
        echo -e "${YELLOW}   Login won't work in the UI until you catch up:${NC}"
        echo "       ./aifred-admin add <username>"
        break
    fi
    if [ -x "$PROJECT_DIR/aifred-admin" ]; then
        if "$PROJECT_DIR/aifred-admin" add "$WHITELIST_USER"; then
            WHITELIST_USER_CREATED=1
            # Owner of Message-Hub sessions. An existing value is kept — it
            # may deliberately name another account.
            if grep -q "^MESSAGE_HUB_OWNER=" "$PROJECT_DIR/.env" 2>/dev/null; then
                echo -e "${GREEN}✅ MESSAGE_HUB_OWNER already set in .env — kept${NC}"
            else
                printf '\n# Owner of Message-Hub sessions (an AIfred username)\nMESSAGE_HUB_OWNER=%s\n' "$WHITELIST_USER" >> "$PROJECT_DIR/.env"
                echo -e "${GREEN}✅ MESSAGE_HUB_OWNER=$WHITELIST_USER written to .env${NC}"
            fi
            break
        else
            echo -e "${YELLOW}⚠️  aifred-admin add failed — please try again or enter 'skip'.${NC}"
            # A preset answer would fail the same way forever.
            [ -n "${AIFRED_INSTALL_USER+x}" ] && break
        fi
    else
        echo -e "${YELLOW}⚠️  $PROJECT_DIR/aifred-admin not executable — skipping.${NC}"
        break
    fi
done
fi  # end of "if [ "$DRY_RUN" = "1" ] / else" — whitelist user prompt

# ─── Verification of whitelist user ───
if [ "$WHITELIST_USER_CREATED" = "1" ]; then
    echo ""
    echo -e "${BLUE}🔎 Verifying whitelist user...${NC}"
    verify_step "allowed_users.json exists" \
        "[ -f '$PROJECT_DIR/data/allowed_users.json' ]" \
        "./aifred-admin add <username>"
    verify_step "Whitelist user '$WHITELIST_USER' registered" \
        "'$PROJECT_DIR/aifred-admin' users | grep -qiF '$WHITELIST_USER'" \
        "./aifred-admin add $WHITELIST_USER"
fi


# ============================================================
# STEP 3: Systemd services installation (optional, WITH sudo)
# ============================================================
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Step 3/3: Systemd services installation (optional)${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "Systemd services for automatic start at boot."
if [ "$DRY_RUN" = "1" ]; then
    echo -e "${YELLOW}📝 DRY-RUN: no sudo, no disk writes — delegated to install-services.sh --dry-run.${NC}"
    REPLY="y"
else
    echo -e "${YELLOW}⚠️  Needs sudo!${NC}"
    echo ""
    ask AIFRED_INSTALL_SYSTEMD "Install systemd services? (Y/n): "
fi

SYSTEMD_CHOSEN=0
SYSTEMD_SVC_EXIT=0
if [[ ! $REPLY =~ ^[Nn]$ ]]; then
    SYSTEMD_CHOSEN=1
    if [ -f "$SCRIPT_DIR/install-services.sh" ]; then
        # In dry-run we don't need sudo (install-services.sh handles it
        # itself). In a real or --no-overwrite run sudo is required.
        if [ "$DRY_RUN" = "1" ]; then
            echo "   Starting install-services.sh ${SYSTEMD_FLAGS[*]} (no sudo needed in dry-run)..."
            set +e
            bash "$SCRIPT_DIR/install-services.sh" "${SYSTEMD_FLAGS[@]}"
            SYSTEMD_SVC_EXIT=$?
            set -e
        else
            echo "   Starting installation with sudo ${SYSTEMD_FLAGS[*]}..."
            # install-services.sh has its own verification and exits with
            # !=0 if services don't run. We want to reach the final
            # summary in install-all.sh though, so we remember the exit
            # code instead of aborting. set +e/-e bypasses the outer
            # script's set -e.
            set +e
            sudo bash "$SCRIPT_DIR/install-services.sh" "${SYSTEMD_FLAGS[@]}"
            SYSTEMD_SVC_EXIT=$?
            set -e
        fi
        if [ "$SYSTEMD_SVC_EXIT" -ne 0 ]; then
            STEP_FAILURES+=("install-services.sh exit $SYSTEMD_SVC_EXIT — see output above")
        fi
    else
        echo -e "${RED}❌ Script not found: $SCRIPT_DIR/install-services.sh${NC}"
        echo "   Skipping systemd installation..."
        SYSTEMD_CHOSEN=0
    fi
else
    echo -e "${YELLOW}⏭️  Systemd installation skipped${NC}"
    echo ""
    echo "   You can start AIfred manually with:"
    echo "   cd $PROJECT_DIR"
    echo "   venv/bin/python -m aifred.server"
fi

# ─── Verification of step 3: only when user chose systemd ───
# On skip it's intentionally not there → no error, just info.
# In --dry-run we skip the whole verification: no service was
# actually installed/started, and port probes would wrongly count
# running host services in the same network namespace (sandbox
# without --private-network = host ports visible).
if [ "$DRY_RUN" = "1" ]; then
    echo ""
    echo -e "${YELLOW}📝 DRY-RUN: service verification skipped (no real service start).${NC}"
elif [ "$SYSTEMD_CHOSEN" = "1" ]; then
    echo ""
    echo -e "${BLUE}🔎 Verifying systemd services...${NC}"
    verify_step "aifred-chromadb.service is-enabled" \
        "systemctl is-enabled aifred-chromadb.service" \
        "sudo systemctl enable aifred-chromadb.service"
    verify_step "aifred-chromadb.service is-active" \
        "systemctl is-active aifred-chromadb.service" \
        "sudo systemctl start aifred-chromadb.service"
    verify_step "aifred-intelligence.service is-enabled" \
        "systemctl is-enabled aifred-intelligence.service" \
        "sudo systemctl enable aifred-intelligence.service"
    verify_step "aifred-intelligence.service is-active" \
        "systemctl is-active aifred-intelligence.service" \
        "sudo systemctl start aifred-intelligence.service"
    # The server listens once ChromaDB, the plugins and the channels are open (some 10-30 s).
    echo "   ⏳ Waiting for AIfred (port 8002, max 120s)..."
    aifred_port_ok=0
    for _ in $(seq 1 60); do
        if (echo > /dev/tcp/localhost/8002) &>/dev/null; then
            aifred_port_ok=1
            break
        fi
        sleep 2
    done
    if [ "$aifred_port_ok" = "1" ]; then
        echo -e "   ${GREEN}✅ verified:${NC} AIfred listens on port 8002"
    else
        echo -e "   ${RED}❌ MISSING:${NC} AIfred not reachable on port 8002 after 120s"
        echo -e "      ${YELLOW}→ journalctl -u aifred-intelligence.service -e --no-pager${NC}"
        STEP_FAILURES+=("AIfred port 8002 not listening")
    fi
    step_summary "3 — Systemd services"
fi

echo ""
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BLUE}  Final summary${NC}"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
echo "Summary of all step verifications (failures from each step)."
echo ""

# Whitelist user skip is a soft-fail, not a step failure — put it
# into STEP_WARNINGS here if not already there.
if [ "${WHITELIST_USER_CREATED:-0}" = "0" ]; then
    STEP_WARNINGS+=("Whitelist user not created — registration in the UI rejects every user  (./aifred-admin add <user>)")
fi

if [ ${#STEP_FAILURES[@]} -gt 0 ]; then
    echo -e "${RED}❌ Critical issues from step checks — AIfred won't run (fully):${NC}"
    for b in "${STEP_FAILURES[@]}"; do
        echo -e "${RED}   • $b${NC}"
    done
    echo ""
fi

if [ ${#STEP_WARNINGS[@]} -gt 0 ]; then
    echo -e "${YELLOW}⚠️  Hints from step checks — AIfred starts, but features are missing:${NC}"
    for w in "${STEP_WARNINGS[@]}"; do
        echo -e "${YELLOW}   • $w${NC}"
    done
    echo ""
fi

if [ ${#STEP_FAILURES[@]} -eq 0 ] && [ ${#STEP_WARNINGS[@]} -eq 0 ]; then
    echo -e "${GREEN}✅ All step verifications passed.${NC}"
    echo ""
fi

echo "=================================================="
if [ ${#STEP_FAILURES[@]} -eq 0 ]; then
    echo -e "${GREEN}✅ Installation finished!${NC}"
else
    echo -e "${RED}❌ Installation finished with errors — please check above.${NC}"
fi
echo "=================================================="
echo ""
echo "📊 Next steps:"
echo ""
echo "1. Start AIfred:"
if systemctl is-enabled aifred-intelligence.service &>/dev/null; then
    echo "   sudo systemctl restart aifred-intelligence.service"
    echo "   journalctl -u aifred-intelligence.service -f    # logs"
else
    echo "   cd $PROJECT_DIR"
    echo "   venv/bin/python -m aifred.server"
fi
echo ""
echo "2. Open browser, register with the whitelist username:"
echo "   http://localhost:8002"
echo ""
echo "3. Set up at least ONE LLM backend (otherwise no agent answers):"
echo "   • Ollama (easiest start, local):"
echo "       the starter model is offered during the install; bigger ones: https://ollama.com/library"
echo "       (pick the model per agent in the UI, then: ollama pull <model>)"
echo "   • llama.cpp via llama-swap (best performance, see docs/en/guides/llamacpp-setup.md)"
echo "   • Cloud backends: enter API keys in .env (DASHSCOPE/DEEPSEEK/ANTHROPIC/MOONSHOT)"
echo ""
echo "4. Speech services (they run on their own and have their own pages):"
echo "   • Spoken output — TTS-Suite: http://127.0.0.1:5090/ui/"
echo "       engines, other machines (hosts), cloud keys, pronunciation; AIfred keeps only its list"
echo "       (Agent Editor → TTS tab)"
echo "   • Speech recognition — STT-Suite: http://127.0.0.1:5080/ui/"
echo "       engine/model/quality per device and the order of the automatic mode; AIfred chooses"
echo "       only the device (Agent Editor → STT tab)"
echo ""
if [ "$DOCKER_GROUP_NEEDS_RELOGIN" = "1" ]; then
    echo -e "${YELLOW}ℹ️  You were freshly added to the 'docker' group.${NC}"
    echo -e "${YELLOW}   For 'docker' to work in normal shells without sg,${NC}"
    echo -e "${YELLOW}   log out once and back in.${NC}"
    echo ""
fi
echo "💡 Optional components (not part of the base installation):"
echo ""
echo "   • llama-swap (LLM backend proxy for llama.cpp, lives outside this repo):"
echo "       https://github.com/mostlygeek/llama-swap"
echo "       Binary into ~/bin, config in ~/.config/llama-swap/config.yaml,"
echo "       systemd unit into /etc/systemd/system/llama-swap.service (own research)."
echo ""
echo "   • Own domain with TLS: a reverse proxy (nginx, Caddy) in front of port 8002"
echo "       (deployment guide: Access the web UI)"
echo ""
echo "📚 Documentation: $PROJECT_DIR/README.md"
echo ""

# Exit code != 0 if step failures occurred — important for CI / script
# callers that want to evaluate the install result.
if [ ${#STEP_FAILURES[@]} -gt 0 ]; then
    exit 1
fi
exit 0
