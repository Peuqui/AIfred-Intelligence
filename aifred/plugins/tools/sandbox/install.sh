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
# The browser binary (user context), then its system libraries (libnss3, libxkbcommon0, libasound2t64, …;
# root). `playwright install-deps` knows the list per Playwright version on apt and dnf. Without them headless
# Chromium does not start ("browser closed" in the logs).
echo "🌐 Installing Playwright's Chromium..."
if ! "$PROJECT_DIR/venv/bin/playwright" install chromium; then
    echo -e "${YELLOW}⚠️  playwright install chromium failed — render_html cannot render pages.${NC}"
fi
case "$PKG" in
    apt|dnf)
        if ! sudo "$PROJECT_DIR/venv/bin/playwright" install-deps chromium; then
            echo -e "${YELLOW}⚠️  playwright install-deps failed — render_html may not render pages.${NC}"
        fi
        ;;
    *)
        echo -e "${YELLOW}ℹ️  install-deps is only natively supported by Playwright on apt/dnf.${NC}"
        echo "   On macOS/Arch the required libs are usually already present; on 'browser closed' errors see"
        echo "   https://playwright.dev/docs/browsers#install-system-dependencies"
        ;;
esac
echo -e "${BLUE}🔎 Verifying Playwright...${NC}"
verify_step "playwright binary in venv" \
    "[ -x '$PROJECT_DIR/venv/bin/playwright' ]" \
    "re-run scripts/setup-python.sh"
verify_step "Playwright Chromium browser installed" \
    "ls $HOME/.cache/ms-playwright/chromium-*/chrome-linux64/chrome 2>/dev/null | head -1 | grep -q ." \
    "venv/bin/playwright install chromium  (browser binary)"
# A real headless launch catches missing system libraries ('browser closed unexpectedly').
verify_step "Playwright Chromium launchable (system libs complete)" \
    "'$PROJECT_DIR/venv/bin/python' -c 'from playwright.sync_api import sync_playwright; p=sync_playwright().start(); b=p.chromium.launch(headless=True); b.close(); p.stop()'" \
    "sudo venv/bin/playwright install-deps chromium"
