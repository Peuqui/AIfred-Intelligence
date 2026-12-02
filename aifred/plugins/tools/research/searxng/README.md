# SearXNG Docker Setup

Self-hosted meta-search engine of the web search plugin, a compose project of its own (`aifred-searxng`).
The plugin's `install.sh` (run by `scripts/install-all.sh`, step 2g) generates its secret and starts it; Docker
starts it again after a reboot (`restart: unless-stopped`).

## Quick Start

Run these in this folder:

```bash
# Start SearXNG
docker compose up -d

# Check status
docker compose ps

# View logs
docker compose logs -f

# Stop SearXNG
docker compose down
```

## Access

- **Web Interface**: http://localhost:8888
- **JSON API**: http://localhost:8888/search?q=test&format=json&language=de

## Configuration

- `docker-compose.yml` - Docker Compose configuration
- `settings.yml` - SearXNG settings (search engines, timeout, etc.)
- `.env` - gitignored: `SEARXNG_SECRET` (generated once by `install.sh`) and `SEARXNG_CONTACT_URL`, the contact
  address Wikimedia and OpenStreetMap require (`mailto:…` or a URL). The address you add by hand
  (`install.sh` warns while it is missing); without it SearXNG leaves out wikipedia, wikidata and openstreetmap.
  After changing `.env`: `docker compose up -d`.

After changing `settings.yml`:
```bash
docker compose restart
```

## Details

- **Port**: 8888 (Host) → 8080 (Container)
- **Auto-restart**: Container starts automatically on reboot
- **Logs**: Max 10MB × 3 files (rotation)
- **Default Language**: German (de)
- **Enabled Engines**: Google, Bing, DuckDuckGo, Wikipedia, News
- **Disabled**: Reddit, Twitter, YouTube (for faster responses)

## Troubleshooting

**Port already in use?**
```bash
# Change port in docker-compose.yml (stays on the loopback):
ports:
  - "127.0.0.1:8889:8080"  # instead of 8888
```
Then set the same address in the settings of the web search plugin (Plugin Manager → gear → SearXNG address,
e.g. `http://127.0.0.1:8889`); AIfred asks `http://127.0.0.1:8888` when it is empty.

**Container not running?**
```bash
docker compose logs searxng
```

**Change secret key?**

The secret comes from `SEARXNG_SECRET` in `.env` next to `docker-compose.yml` (gitignored; generated
once by `install.sh`) and overrides `secret_key` in `settings.yml`.
To rotate it, replace the value and recreate the container (in this folder):
```bash
sed -i "s/^SEARXNG_SECRET=.*/SEARXNG_SECRET=$(openssl rand -hex 32)/" .env
docker compose up -d searxng
```
