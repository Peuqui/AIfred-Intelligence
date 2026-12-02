# Docker Services for AIfred Intelligence

This directory contains all Docker services required by AIfred Intelligence.

## Services

### 1. ChromaDB (Essential)
Vector database for indexed documents (RAG) and agent memory.

**Start:**
```bash
docker compose up -d chromadb
```

**Stop:**
```bash
docker compose stop chromadb
```

**Check status:**
```bash
docker compose ps
```

### 2. SearXNG
Local meta-search engine for web research. Started together with ChromaDB by `docker compose up -d`
(`scripts/install-all.sh`, step 2c); the compose file has no profiles.

**Access:** http://127.0.0.1:8888 (loopback only)

## Management

### Start all services
```bash
# ChromaDB + SearXNG
docker compose up -d

# ChromaDB only
docker compose up -d chromadb
```

### Stop all services
```bash
docker compose down
```

### View logs
```bash
# All services
docker compose logs -f

# ChromaDB only
docker compose logs -f chromadb

# SearXNG only
docker compose logs -f searxng
```

### Reset ChromaDB (deletes indexed documents and agent memory)
```bash
# Option 1: Stop container + delete data
docker compose stop chromadb
sudo rm -rf ../data/chromadb/   # files are created by the container (root)
docker compose up -d chromadb

# Option 2: Delete a single collection only (see main README)
```

## Network

All services run in the shared `aifred-network`, allowing inter-service communication.

- ChromaDB: `http://localhost:8000`
- SearXNG: `http://127.0.0.1:8888`

## Volumes

- `../data/chromadb/` - Persistent storage for ChromaDB
- `./searxng/settings.yml` - SearXNG configuration
