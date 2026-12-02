# shellcheck shell=bash
# The sandbox's own installation: bubblewrap (bwrap, runs execute_code isolated) and the browser of render_html
# (Playwright's Chromium).
#
# Sourced by scripts/install-all.sh (step 2g) with PLUGIN_DIR set to this folder; uses the installer's helpers
# (install_one, verify_step) and variables (PROJECT_DIR, PKG, the colours). Its Python packages
# (requirements.txt) came with step 2.

# ── bubblewrap ──
install_one "bubblewrap (bwrap)" "command -v bwrap" \
    apt:bubblewrap dnf:bubblewrap pacman:bubblewrap brew:bubblewrap
verify_step "bwrap (bubblewrap) callable" \
    "bwrap --version" \
    "sudo apt install bubblewrap"
echo ""

# ── Playwright's Chromium ──
# A real headless start is the check: it fails on a missing browser and on missing system libraries ('browser
# closed unexpectedly'). Only when it fails: the browser binary (user context), then its system libraries
# (libnss3, libxkbcommon0, libasound2t64, …; root; `playwright install-deps` knows the list per Playwright version
# on apt and dnf). Another plugin may need the same browser and finds it installed then.
CHROMIUM_STARTS="'$PROJECT_DIR/venv/bin/python' -c 'from playwright.sync_api import sync_playwright; p=sync_playwright().start(); b=p.chromium.launch(headless=True); b.close(); p.stop()'"
if bash -c "$CHROMIUM_STARTS" &>/dev/null; then
    echo -e "${GREEN}✅ Playwright's Chromium starts${NC}"
else
    echo "🌐 Installing Playwright's Chromium..."
    "$PROJECT_DIR/venv/bin/playwright" install chromium
    case "$PKG" in
        apt|dnf) sudo "$PROJECT_DIR/venv/bin/playwright" install-deps chromium ;;
        *)
            echo -e "${YELLOW}ℹ️  install-deps is only natively supported by Playwright on apt/dnf.${NC}"
            echo "   On macOS/Arch the required libs are usually already present; on 'browser closed' errors see"
            echo "   https://playwright.dev/docs/browsers#install-system-dependencies"
            ;;
    esac
fi
verify_step "Playwright's Chromium starts (render_html)" \
    "$CHROMIUM_STARTS" \
    "venv/bin/playwright install chromium && sudo venv/bin/playwright install-deps chromium"
