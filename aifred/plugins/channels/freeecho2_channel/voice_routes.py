"""Sprach-Weichen des FreeEcho.2-Kanals: ein Wake-Wort, dessen Äußerung an einen
externen Dienst geht, statt durch AIfreds LLM-Pipeline (z. B. Agent-Orc).

Konfiguriert in ``voice_routes.json`` neben diesem Modul (maschinenlokal, siehe
``voice_routes.example.json``): Schlüssel = der Agentenname aus dem Wake-Frame des Pucks.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from ....lib.atomic_write import write_text_atomic
from ....lib.routing_table import VoiceRoute
from ....lib.user_error import Invalid
from ._shared import PLUGIN_DIR
from .intercom import INTERCOM_AGENT

ROUTES_FILE = Path(__file__).parent / "voice_routes.json"
REQUIRED_ROUTE_KEYS = ("label", "url", "token_file", "timeout_seconds")
URL_SCHEMES = ("http", "https")


def validate_voice_route(name: object, route: dict[str, Any]) -> str:
    """Die eine Prüfung einer Weiche, fürs Lesen der Datei wie fürs Speichern aus der Oberfläche; ``Invalid``
    nennt Weiche und Feld. Der Name muss genau dem Agentennamen des Pucks entsprechen: Leerzeichen am Rand
    ergäben eine Weiche, die nie trifft. ``label``: der lesbare Name des Dienstes, Titel des Chats der Weiche
    (der Name bleibt deren Schlüssel). Der Agentenname der Durchsagen gehört keiner Weiche: Die Pipeline nimmt ihn
    vor den Weichen, eine solche Weiche träfe nie. Liefert den geprüften Namen."""
    if not isinstance(name, str) or not name or name != name.strip():
        raise Invalid("voice_route_name_invalid", catalog=PLUGIN_DIR)
    if name == INTERCOM_AGENT:
        raise Invalid("voice_route_name_reserved", catalog=PLUGIN_DIR, route=name)
    missing = [key for key in REQUIRED_ROUTE_KEYS if key not in route]
    if missing:
        raise Invalid("voice_route_missing_keys", catalog=PLUGIN_DIR, route=name, keys=", ".join(missing))
    label = route["label"]
    if not isinstance(label, str) or not label or label != label.strip():
        raise Invalid("voice_route_label", catalog=PLUGIN_DIR, route=name)
    url = route["url"]
    if not isinstance(url, str) or urlparse(url).scheme not in URL_SCHEMES or not urlparse(url).netloc:
        raise Invalid("voice_route_url", catalog=PLUGIN_DIR, route=name)
    token_file = route["token_file"]
    if not isinstance(token_file, str) or not token_file.strip():
        raise Invalid("voice_route_token_file", catalog=PLUGIN_DIR, route=name)
    timeout = route["timeout_seconds"]
    if isinstance(timeout, bool) or not isinstance(timeout, int | float) or timeout <= 0:
        raise Invalid("voice_route_timeout", catalog=PLUGIN_DIR, route=name)
    return name


def load_voice_routes(path: Path = ROUTES_FILE) -> dict[str, dict[str, Any]]:
    """Die Routentabelle (Agentenname → Ziel). Fail-loud bei einem fehlerhaften
    Eintrag: ein Tippfehler darf keine Route still verschwinden lassen."""
    if not path.exists():
        return {}
    routes: dict[str, dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    for name, route in routes.items():
        validate_voice_route(name, route)
    return routes


def voice_route(route_name: str, routes: dict[str, dict[str, Any]]) -> VoiceRoute:
    """Die Weiche ``route_name`` der Tabelle ``routes`` (``load_voice_routes``) für den Kern: ihr Schlüssel (der
    Agentenname am Puck) und der lesbare Name ihres Dienstes (Spalte „Dienst“), unter dem der Nutzer sie überall
    sieht (Chat-Titel, Absender, Betreff)."""
    return VoiceRoute(route_name, routes[route_name]["label"])


def save_voice_routes(rows: list[dict[str, Any]], path: Path = ROUTES_FILE) -> None:
    """Die Tabelle der Oberfläche (eine Zeile je Weiche: ``name`` plus die Felder der Weiche) prüfen und als
    Routendatei schreiben, atomar: ``load_voice_routes`` liest sie danach so, wie sie hier steht."""
    routes: dict[str, dict[str, Any]] = {}
    for row in rows:
        route = {key: row[key] for key in REQUIRED_ROUTE_KEYS if key in row}
        name = validate_voice_route(row.get("name"), route)
        if name in routes:
            raise Invalid("voice_route_name_duplicate", catalog=PLUGIN_DIR, route=name)
        routes[name] = route
    write_text_atomic(path, json.dumps(routes, indent=2, ensure_ascii=False) + "\n")


def voice_route_rows() -> list[dict[str, Any]]:
    """Die Weichen als Tabellenzeilen für die Oberfläche (``ROUTES_FILE`` erst beim Aufruf gelesen, damit Tests
    die Datei umlenken können, ohne die echte zu berühren)."""
    return [{"name": name, **{key: route[key] for key in REQUIRED_ROUTE_KEYS}} for name, route in load_voice_routes(ROUTES_FILE).items()]


def save_voice_route_rows(rows: list[dict[str, Any]]) -> None:
    save_voice_routes(rows, ROUTES_FILE)


async def forward_voice(
    route_name: str, route: dict[str, Any], room: str, text: str, wav_path: str, wake: str,
) -> dict[str, Any]:
    """Die erkannte Äußerung samt Aufnahme an das Ziel schicken und dessen JSON-Antwort
    liefern: multipart/form-data mit den Feldern ``room``, ``text``, ``route`` (der Name der Route, damit das
    Ziel ihn bei seinen Ansagen zurückmelden kann), ``wake`` (die Wake-Phrase, die der Nutzer am Puck
    gesprochen hat, damit das Ziel sie in seinen Ansagen nennen kann) und der Datei ``audio`` (die
    WAV des Pucks unverändert, 16 kHz, mono, 16 Bit), Bearer-Token aus der Token-Datei der
    Route. Raises bei Netzwerkfehler, fehlendem Token und jedem Status außer 2xx."""
    token = Path(route["token_file"]).expanduser().read_text(encoding="utf-8").strip()
    if not token:
        raise ValueError(f"token file {route['token_file']} is empty")
    async with httpx.AsyncClient(timeout=route["timeout_seconds"]) as client:
        response = await client.post(
            route["url"],
            headers={"Authorization": f"Bearer {token}"},
            data={"room": room, "text": text, "route": route_name, "wake": wake},
            files={"audio": ("aufnahme.wav", Path(wav_path).read_bytes(), "audio/wav")},
        )
    response.raise_for_status()
    outcome: dict[str, Any] = response.json()
    return outcome
