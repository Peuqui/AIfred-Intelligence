"""Vigilantia's endpoints, one module per part of its page: the events (``casus``), the pictures, faces and zone
masks (``vision``), the live view and the cameras (``cameras``), the page's settings (``vigilantia``) and learning a
person from several poses (``enrollment``). Importing a module registers its routes on the routers
(``routers.py``); the order below is the order they were registered in when they lived in the core."""

from .....lib.plugin_base import PluginApi
from . import casus
from . import vision
from . import cameras
from . import vigilantia
from . import enrollment
from .routers import privacy_router, router

PLUGIN_API = PluginApi(router, privacy=privacy_router)
