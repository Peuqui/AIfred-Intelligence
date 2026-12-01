"""The two routers of Vigilantia's endpoints (``/api/vigilantia/…``). The plugin reports them as its ``api``
(``PLUGIN_API`` in ``api/__init__.py``); the core mounts them (``api/app.mount_plugin_routers``)."""

from fastapi import APIRouter

# Behind the login cookie and the plugin's switch: 409 while the plugin is off.
router = APIRouter()
# Only seeing and deleting what it stored about people (events, persons, their pictures): mounted without the switch,
# so it answers while the plugin is off too (privacy goes before "off means off", Peuqui 01.12.2026).
privacy_router = APIRouter()
