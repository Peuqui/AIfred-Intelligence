"""
AIfred REST API Package

AIfred's HTTP API (FastAPI), mounted at /api by the server (aifred/server.py); documentation at /api/docs.

Endpoints (all prefixed with /api):
- GET  /health              - Health check
- GET  /settings            - Get all settings
- PATCH /settings           - Update settings
- GET  /models              - List available models
- GET  /sessions            - The logged-in user's sessions (sessions.py: open, create, delete,
                               configure, send, stop, events)
- POST /auth/login          - Login for the Vue app (sets the login cookie)
- GET  /agents/choices      - The agents' quick choices (model, persona, reasoning, thinking,
                               speed), PATCH /agents/{id}/choices changes one row
- POST /chat/inject         - A message into a session as the user's input (token)
- GET  /chat/status         - Get chat/generation status
- GET  /tts/entries         - The TTS escalation list in order, with live status (Bearer token)
- GET  /gpu/holders         - What AIfred holds on the GPUs (the items the plugins report), for GPU-Orc (Bearer token)
- POST /gpu/release         - Release it: end the item's process, proven by nvidia-smi (Bearer token)
- GET  /service-status     - Model, STT and TTS state with time left (login cookie)
- GET  /image-model        - This machine's image model: mode, reserve, what holds its space (PATCH changes)
- GET  /backend             - Backend in use, the ones the GPUs can run, cloud providers, GPUs
- PUT  /backend             - Switch the backend; PUT /backend/cloud-provider the cloud's provider
- GET  /calibration         - Calibration of the agents' models, matrix of AIfred's model
- POST /system/restart-backend  - Restart the backend's service (Ollama or llama-swap)
- POST /system/restart-aifred   - Restart AIfred service
- POST /system/reset-defaults   - Reset to default settings
- GET  /camera-speaker          - Whether somebody can speak at a device an address names (login cookie)
- POST /camera-speaker          - Speak into it, audio from the logged-in user's browser (login cookie)

Package layout: app.py holds the FastAPI app + middleware; the router
modules below register their endpoints on import (same registration
order as the former single-file api.py). The endpoints of a plugin are the
plugin's (``api``): ``build_api`` mounts them, not the import, so a plugin may
import from this package like any other module.
"""

from fastapi import FastAPI

from .app import API_VERSION, api_app, mount_plugin_routers, plugin_routers_mounted

# Router modules — importing them registers their routes on api_app.
# Order matters: it mirrors the original single-file section order.
from . import core
from . import chat
from . import system
from . import about
from . import agents
from . import tts
from . import documents
from . import service_status
from . import sessions
from . import login
from . import agent_choices
from . import memory
from . import jobs
from . import speech
from . import describers
from . import image_model
from . import plugins
from . import housekeeping
from . import backend
from . import files
from . import gpu
from . import camera_speaker

from . import app_shell  # its /app mount follows every route, in build_api


def build_api() -> FastAPI:
    """The API as it is served and described: the core's routes (registered on import) plus the endpoints every plugin
    reports (``mount_plugin_routers``), then the app shell's mount, which has to follow every route under /app. Called
    by whoever serves or describes the API: ``server.create_app``, ``scripts/export_openapi.py``, the tests' conftest.

    Building is not done on import because the plugins are asked here: a plugin that imports from this package (its
    endpoint module does) must find it importable before its own import ends. ``api_app`` is one per process: the
    first call builds it, a later one (a second server app in the same process, as in the tests of aifred/server.py)
    finds it built and returns it as it is; ``mount_plugin_routers`` itself refuses a second mount."""
    if not plugin_routers_mounted(api_app):
        mount_plugin_routers(api_app)
        app_shell.mount_app_shell(api_app)
    return api_app


__all__ = [
    "API_VERSION",
    "agents",
    "api_app",
    "build_api",
    "chat",
    "core",
    "documents",
    "service_status",
    "system",
    "tts",
]
