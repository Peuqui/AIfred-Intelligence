"""FastAPI app core: app instance, login-cookie middleware, global state access."""


import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from ..user_error import UserError

if TYPE_CHECKING:
    from ..plugin_base import PluginApi

API_VERSION = "3.1.0"


# ============================================================
# FastAPI App
# ============================================================

api_app = FastAPI(
    title="AIfred Intelligence API",
    description="REST API for remote control of AIfred Intelligence",
    version=API_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json"
)

# ============================================================
# Refusals in the UI language
# ============================================================
# Every text the API answers with is one the user may read: a UserError carries its i18n key, the handler words it in
# the language the UI is set to; a request FastAPI cannot read names its fields the same way.


def _ui_language() -> str:
    from ..prompt_loader import get_language

    return get_language()


# The language the page has its texts in, sent with every request (frontend/src/api/client.ts, UI_LANGUAGE_HEADER).
UI_LANGUAGE_HEADER = "X-UI-Language"


def _language_of_caller(request: Request) -> str:
    """The language of the caller's header when it is one of the UI languages (those of ``/app/i18n/{lang}``). A caller
    without a UI (Agent-Orc, scripts) sends none, and an unknown one is no language: both get the default language of
    config.py."""
    from ..i18n import TranslationManager

    return TranslationManager.known_or_default(request.headers.get(UI_LANGUAGE_HEADER))


def _answer(request: Request, error: UserError) -> JSONResponse:
    """The answer to a refusal: its text in the UI language and its status. The UI language is in the file a
    SettingsFileError says cannot be read: that one is worded in the caller's (``_language_of_caller``)."""
    from ..settings import SettingsFileError

    lang = _language_of_caller(request) if isinstance(error, SettingsFileError) else _ui_language()
    return JSONResponse({"detail": error.message(lang)}, status_code=error.status)


@api_app.exception_handler(UserError)
async def _user_error(request: Request, error: UserError) -> JSONResponse:
    return _answer(request, error)


@api_app.exception_handler(RequestValidationError)
async def _unreadable_request(request: Request, error: RequestValidationError) -> JSONResponse:
    from ..i18n import t
    from ..settings import SettingsFileError

    fields = sorted({".".join(str(part) for part in problem["loc"] if part not in ("body", "query", "path")) or "?"
                     for problem in error.errors()})
    try:
        lang = _ui_language()
    except SettingsFileError as unreadable:   # the settings are the more important thing to say
        return _answer(request, unreadable)
    return JSONResponse({"detail": t("error_unreadable_request", lang=lang, fields=", ".join(fields))}, status_code=422)


# ============================================================
# Endpoints that belong to one plugin
# ============================================================
# Off means off: what only a plugin uses answers with its refusal (409, in the UI language) while it is switched off.
# A plugin reports its endpoints itself (``api``: a ``PluginApi``, a property of every channel, an optional attribute
# of a tool plugin); ``mount_plugin_routers`` (called by ``build_api`` in api/__init__.py, the step that makes the API
# servable, never at an import) mounts each behind the caller's check and the check of its plugin's switch, except the
# plugin's ``privacy`` endpoints (seeing and deleting its stored data), which only the login cookie guards. The routers
# below hold the endpoints of a tool plugin whose code still lives in the core; the plugin reports them as its ``api``.

vision_api = APIRouter()
vision_privacy_api = APIRouter()

@dataclass(frozen=True)
class _TokenRoute:
    """One plugin endpoint that takes its plugin's service token instead of the login cookie: its path AND its methods.
    The path alone would let through every other endpoint on the same path (another method, e.g. a privacy endpoint
    of the plugin) without cookie and without token."""

    path: re.Pattern[str]
    methods: frozenset[str]

    def admits(self, path: str, method: str) -> bool:
        return method in self.methods and self.path.match(path) is not None


# The plugin endpoints that take their plugin's service token instead of the login cookie, as the plugins report them
# (``PluginApi.service_token``): the cookie gate below lets exactly these through, their token check is theirs.
_plugin_token_routes: list[_TokenRoute] = []
# The mark on an app's state that its plugins' endpoints are mounted (``mount_plugin_routers``).
_PLUGIN_ROUTERS_MOUNTED = "plugin_routers_mounted"


def _switch_check(require_on: Callable[[str], None], name: str) -> Callable[[], None]:
    def check() -> None:
        require_on(name)

    return check


def _token_check(service: str) -> Callable[[str | None], None]:
    def check(authorization: str | None = Header(None)) -> None:
        from ..auth import require_bearer_token

        require_bearer_token(service, authorization)

    return check


def _mount(app: FastAPI, name: str, plugin: object, switch: Callable[[], None]) -> None:
    """Mount the endpoints ``plugin`` reports, if any (``api``: a channel's property, a tool plugin's optional
    attribute). Its token check (if it has one) runs before the switch, so a caller without the token learns nothing,
    not even whether the plugin is on. Its ``privacy`` endpoints come first and without the switch: only the login
    cookie (the gate below) guards them. A report that fails is logged and the plugin's endpoints are left out: one
    broken plugin must not keep the API from starting (plugin atomicity)."""
    from ..logging_utils import log_exception

    try:
        api: PluginApi | None = getattr(plugin, "api", None)
    except Exception as exc:  # noqa: BLE001 — see the docstring: the others and the core start, logged
        log_exception(f"API: the endpoints of plugin '{name}' are not mounted", exc)
        return
    if api is None:
        return
    if api.privacy is not None:
        app.include_router(api.privacy)
    checks = [Depends(switch)]
    if api.service_token is not None:
        checks.insert(0, Depends(_token_check(api.service_token)))
        _plugin_token_routes.extend(_TokenRoute(route.path_regex, frozenset(route.methods or ()))
                                    for route in api.router.routes if isinstance(route, APIRoute))
    app.include_router(api.router, dependencies=checks)


def plugin_routers_mounted(app: FastAPI) -> bool:
    """Whether ``mount_plugin_routers`` has mounted the plugins' endpoints on ``app``."""
    return bool(getattr(app.state, _PLUGIN_ROUTERS_MOUNTED, False))


def mount_plugin_routers(app: FastAPI) -> None:
    """Mount on ``app`` the endpoints every plugin reports (on or off: switched on later, they serve at once), each
    behind the caller's check (``PluginApi``) and then the check that its plugin is on: a channel's main switch
    (``require_channel_on``), a tool plugin's marker (``require_plugin_enabled``); a plugin's ``privacy`` endpoints
    without that check. Once per app (``build_api`` in api/__init__.py does it for the served one).

    Raises:
        RuntimeError: the endpoints are mounted on ``app`` already; a second mount would serve each of them twice.
    """
    from ..plugin_registry import (
        all_channels,
        require_channel_on,
        require_plugin_enabled,
        tool_plugins_on_or_off,
    )

    if plugin_routers_mounted(app):
        raise RuntimeError("the plugins' endpoints are mounted on this app already")
    for name, channel in all_channels().items():
        _mount(app, name, channel, _switch_check(require_channel_on, name))
    for plugin in tool_plugins_on_or_off():
        _mount(app, plugin.name, plugin, _switch_check(require_plugin_enabled, plugin.name))
    setattr(app.state, _PLUGIN_ROUTERS_MOUNTED, True)


# NOTE: CORS middleware is NOT added here (the page and the API share one origin).


# ============================================================
# App-Level Auth (login cookie required)
# ============================================================
# Defense in depth below the reverse proxy's login: the server listens on all
# interfaces (LAN clients reach port 8002 directly, AIFRED_SERVER_HOST), so
# without this gate anyone on the network (or an SSRF from a scraped page)
# could hit /system/restart-*, /vigilantia/snapshot, /sessions etc. Same
# cookie the web login sets (see AuthenticatedStaticFiles for the static
# twin) — browser calls are same-origin and carry it automatically.
#
# Exempt: inject + webhook + tts + gpu (enforce their own service token via require_service_token), the plugin
# endpoints that take their plugin's service token (_plugin_token_routes: path and method), the OAuth callback (arrives as a redirect
# from the provider, cookie not guaranteed), the Vue login and registration (they set the cookie; /auth/me
# answers null without one) and the
# Vue app shell under /app/ (code, colours, UI texts; no user data, the login form is part of it).

_COOKIE_EXEMPT_PATHS = (
    "/chat/inject", "/agent/trigger",
    "/tts/entries", "/gpu/holders", "/gpu/release", "/auth/login", "/auth/register", "/auth/me",
)


@api_app.middleware("http")
async def _require_login_cookie(request: Request, call_next):
    from ..auth import USERNAME_COOKIE_NAME, verify_signed_username
    from ..settings import SettingsFileError

    # Mounted under /api (aifred/server.py) — scope path is mount-relative, but be
    # tolerant if the app ever runs unmounted (tests, standalone).
    path = request.scope.get("path", "")
    if path.startswith("/api/"):
        path = path[4:]

    exempt = (
        path in _COOKIE_EXEMPT_PATHS
        or any(route.admits(path, request.method) for route in _plugin_token_routes)
        or (path.startswith("/oauth/") and path.endswith("/callback"))
        or path.startswith("/app/")  # Vue app shell, loads before the login (app_shell.py)
    )
    if not exempt:
        cookie = request.cookies.get(USERNAME_COOKIE_NAME, "")
        if verify_signed_username(cookie) is None:
            from ..i18n import t

            try:
                lang = _ui_language()
            except SettingsFileError as error:   # a middleware is outside the exception handlers
                return _answer(request, error)
            return JSONResponse({"detail": t("error_login_required", lang=lang)}, status_code=403)
    return await call_next(request)

