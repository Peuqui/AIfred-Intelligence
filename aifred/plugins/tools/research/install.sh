# shellcheck shell=bash
# The web search's own installation: the scraper's browser (Playwright's Chromium, for pages that need
# JavaScript) and the self-hosted SearXNG (searxng/, a compose project of its own).
#
# Sourced by scripts/install-all.sh (step 2g) with PLUGIN_DIR set to this folder; uses the installer's helpers
# (verify_step, docker_run) and variables (PROJECT_DIR, PKG, the colours). Its Python packages
# (requirements.txt) came with step 2.

# ── Playwright's Chromium ──
# The browser binary (user context), then its system libraries (libnss3, libxkbcommon0, libasound2t64, …;
# root). `playwright install-deps` knows the list per Playwright version on apt and dnf. Without them headless
# Chromium does not start ("browser closed" in the logs).
echo "🌐 Installing Playwright's Chromium..."
if ! "$PROJECT_DIR/venv/bin/playwright" install chromium; then
    echo -e "${YELLOW}⚠️  playwright install chromium failed — pages that need JavaScript cannot be read.${NC}"
fi
case "$PKG" in
    apt|dnf)
        if ! sudo "$PROJECT_DIR/venv/bin/playwright" install-deps chromium; then
            echo -e "${YELLOW}⚠️  playwright install-deps failed — pages that need JavaScript may not be readable.${NC}"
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
echo ""

# ── SearXNG ──
# docker-compose.yml requires SEARXNG_SECRET (no literal fallback — a default in the file would be the same,
# publicly known secret for every install). Generated once per machine into .env next to it (gitignored), which
# compose reads automatically; later runs keep the existing value.
SEARXNG_DIR="$PLUGIN_DIR/searxng"
if [ ! -f "$SEARXNG_DIR/.env" ] || ! grep -q "^SEARXNG_SECRET=" "$SEARXNG_DIR/.env"; then
    echo "SEARXNG_SECRET=$(python3 -c 'import secrets; print(secrets.token_hex(32))')" >> "$SEARXNG_DIR/.env"
    chmod 600 "$SEARXNG_DIR/.env"
    echo -e "${GREEN}✅ Generated SEARXNG_SECRET in ${SEARXNG_DIR#"$PROJECT_DIR"/}/.env${NC}"
fi
if command -v docker &>/dev/null && docker compose version &>/dev/null; then
    if docker_run "docker ps --format '{{.Names}}' 2>/dev/null | grep -qx aifred-searxng"; then
        echo -e "${GREEN}✅ Container 'aifred-searxng' already running${NC}"
    else
        echo "   Starting the SearXNG container..."
        docker_run "cd '$SEARXNG_DIR' && docker compose up -d" \
            || echo -e "${YELLOW}⚠️  'docker compose up -d' in ${SEARXNG_DIR#"$PROJECT_DIR"/} failed.${NC}"
    fi
else
    echo -e "${YELLOW}⚠️  docker / docker compose not available — SearXNG not started.${NC}"
fi
# A JSON search on the loopback port proves the container is up AND the JSON format is enabled in
# searxng/settings.yml (the web search needs it).
echo -e "${BLUE}🔎 Verifying SearXNG...${NC}"
verify_step "SearXNG answers JSON searches (port 8888)" \
    "for _ in \$(seq 1 15); do curl -sf --max-time 10 'http://127.0.0.1:8888/search?q=test&format=json' -o /dev/null && exit 0; sleep 2; done; exit 1" \
    "docker logs aifred-searxng"
