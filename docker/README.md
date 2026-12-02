# Docker Services for AIfred Intelligence

This directory contains the core's Docker services. A plugin that needs a container of its own brings its
compose project in its folder (`aifred/plugins/<kind>/<plugin>/`), and its `install.sh` starts it
(`scripts/install-all.sh`, step 2g).

## ChromaDB (Essential)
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

### View logs
```bash
docker compose logs -f chromadb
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

ChromaDB runs in the network `aifred-network` and is published on the loopback: `http://localhost:8000`.

## Volumes

- `../data/chromadb/` - Persistent storage for ChromaDB
