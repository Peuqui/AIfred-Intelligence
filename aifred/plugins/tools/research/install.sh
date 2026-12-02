# shellcheck shell=bash
# The web search's own installation: the scraper's browser (Playwright's Chromium, for pages that need
# JavaScript) and the self-hosted SearXNG (searxng/, a compose project of its own).
#
# Sourced by scripts/install-all.sh (step 2g) with PLUGIN_DIR set to this folder; uses the installer's helpers
# (verify_step, warn_step, docker_run, docker_check) and variables (PROJECT_DIR, PKG, the colours). Its Python
# packages (requirements.txt) came with step 2.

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
verify_step "Playwright's Chromium starts (web search: pages that need JavaScript)" \
    "$CHROMIUM_STARTS" \
    "venv/bin/playwright install chromium && sudo venv/bin/playwright install-deps chromium"
echo ""

# ── SearXNG ──
# As searxng/docker-compose.yml names them.
SEARXNG_DIR="$PLUGIN_DIR/searxng"
SEARXNG_PROJECT="aifred-searxng"
SEARXNG_CONTAINER="aifred-searxng"
# docker-compose.yml requires SEARXNG_SECRET (no literal fallback — a default in the file would be the same,
# publicly known secret for every install). Generated once per machine into .env next to it (gitignored), which
# compose reads automatically; later runs keep the existing value.
if [ ! -f "$SEARXNG_DIR/.env" ] || ! grep -q "^SEARXNG_SECRET=" "$SEARXNG_DIR/.env"; then
    echo "SEARXNG_SECRET=$(python3 -c 'import secrets; print(secrets.token_hex(32))')" >> "$SEARXNG_DIR/.env"
    chmod 600 "$SEARXNG_DIR/.env"
    echo -e "${GREEN}✅ Generated SEARXNG_SECRET in ${SEARXNG_DIR#"$PROJECT_DIR"/}/.env${NC}"
fi
# The contact address is the owner's to give (mailto:… or a URL); Wikimedia and OpenStreetMap require one in every
# request, without it SearXNG leaves out wikipedia, wikidata and openstreetmap.
warn_step "SEARXNG_CONTACT_URL in ${SEARXNG_DIR#"$PROJECT_DIR"/}/.env (Wikipedia, Wikidata, OpenStreetMap)" \
    "grep -q '^SEARXNG_CONTACT_URL=.' '$SEARXNG_DIR/.env'" \
    "add SEARXNG_CONTACT_URL=mailto:<your address> to ${SEARXNG_DIR#"$PROJECT_DIR"/}/.env, then docker compose up -d there — without it these three engines stay out"
# Always up -d: compose leaves a current container alone and recreates one whose configuration changed.
if command -v docker &>/dev/null && docker compose version &>/dev/null; then
    echo "   docker compose up -d in ${SEARXNG_DIR#"$PROJECT_DIR"/} ..."
    docker_run "cd '$SEARXNG_DIR' && docker compose up -d"
else
    echo -e "${YELLOW}⚠️  docker / docker compose not available — SearXNG not started.${NC}"
fi
echo -e "${BLUE}🔎 Verifying SearXNG...${NC}"
# The container must be this compose project's: one of an older installation (project "docker", started from
# docker/) holds the name, and up -d above fails on it. Moving it is a manual step (deployment guide, update).
verify_step "container '$SEARXNG_CONTAINER' belongs to the compose project '$SEARXNG_PROJECT'" \
    "$(docker_check "docker inspect -f '{{index .Config.Labels \"com.docker.compose.project\"}}' $SEARXNG_CONTAINER | grep -qx $SEARXNG_PROJECT")" \
    "an older SearXNG holds the name: mv docker/.env ${SEARXNG_DIR#"$PROJECT_DIR"/}/.env; docker rm -fv $SEARXNG_CONTAINER; then cd ${SEARXNG_DIR#"$PROJECT_DIR"/} && docker compose up -d (deployment guide: updating an existing installation)"
# A JSON search on the loopback port proves the container answers AND the JSON format is enabled in
# searxng/settings.yml (the web search needs it).
verify_step "SearXNG answers JSON searches (port 8888)" \
    "for _ in \$(seq 1 15); do curl -sf --max-time 10 'http://127.0.0.1:8888/search?q=test&format=json' -o /dev/null && exit 0; sleep 2; done; exit 1" \
    "docker logs $SEARXNG_CONTAINER"
