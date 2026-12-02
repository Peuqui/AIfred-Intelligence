"""What the installer and the Docker notes start exists in the compose file (Paket 8a, 02.12.2026): step 2f of
install-all.sh and docker/README.md started SearXNG with ``--profile full``, a profile docker-compose.yml no longer has
(it starts ChromaDB and SearXNG together, step 2c)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
MENTIONS = (ROOT / "scripts" / "install-all.sh", ROOT / "docker" / "README.md")


def _profiles() -> set[str]:
    compose = yaml.safe_load((ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8"))
    return {profile for service in compose["services"].values() for profile in service.get("profiles", [])}


def test_every_profile_named_exists() -> None:
    named = {f"{path.name}: {profile}" for path in MENTIONS
             for profile in re.findall(r"--profile\s+(\w+)", path.read_text(encoding="utf-8"))
             if profile not in _profiles()}
    assert named == set()
