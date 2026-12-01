"""Vision-Model Pre-Warmup Helper.

Sicherstellt, dass das konfigurierte VLM **vor** einem GPU-Memory-Probe
(z.B. durch Calibration) im VRAM geladen ist. Dadurch sieht der
``nvidia-smi --query-gpu=memory.free``-Read in der Calibration den
echten VRAM-Footprint des VLM, und der Haupt-LLM-Plan respektiert das
automatisch — keine doppelten Reservierungs-Tabellen nötig.

Wird genutzt von:

* Calibration-Hooks (vor der eigentlichen GPU-Probe)
* Serverstart bei ``image_model.mode = live`` (Kern-Einstellung, ``lib/image_model.py``)
* Tests (zum manuellen Anwerfen)

Ohne freigehaltenen Platz (``image_model.space_held``) ist der Pre-Warmup ein
No-Op — die Calibration sieht dann alle GPUs frei, was korrekt ist, weil dann
kein dauernder VLM-Bedarf besteht.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .image_model import image_model, space_held
from .ollama_models import OLLAMA_ERRORS

logger = logging.getLogger(__name__)


def get_active_vlm_model() -> str | None:
    """The image model of this machine: the Vision-LLM of the main settings (``settings.json``,
    ``backend_models[<backend>]["vision"]``), the one source of every reader (describer list, chat images, and a
    plugin's cameras). ``None`` if no Vision-LLM is set. Whether its space on the cards is held is a question of its
    own (``image_model.space_held``): the chat's describer needs no plugin."""
    from .vision_routing import settings_model
    return settings_model("vision") or None


def get_active_vlm_key() -> str:
    """Return the short calibration key for the currently active VLM
    (e.g. ``qwen3vl4b``), or empty string when no Vision-LLM is set / the
    active model has no ``-visiond``-Profil (siehe
    :func:`vision_routing.vlm_calibration_choices`).

    Used by :func:`resolve_variant_suffix` to decide whether a
    ``-vlm-<key>`` (or ``-tts-<engine>-vlm-<key>``) variant should be
    preferred over the base/TTS profile at runtime. A missing key here
    just means "no VLM variant in YAML matches this model" — the
    resolver then falls through to the existing TTS/Speed rules, which
    is the safe default.
    """
    active = get_active_vlm_model()
    if not active:
        return ""
    # Normalisiertes Matching (SSOT vlm_key_for_model): erkennt sowohl die
    # Ollama-Schreibweise (qwen3-vl:4b-instruct-q8_0) als auch die
    # llama-swap-Schreibweise (Qwen3VL-4B-Instruct-Q8_0) desselben Modells.
    from .vision_routing import vlm_key_for_model
    return vlm_key_for_model(active)


async def prewarm_vlm(
    *,
    timeout_seconds: float = 180.0,
    host: str | None = None,
    keep_alive_override: str | None = None,
) -> bool:
    """Trigger Ollama to load the configured VLM into VRAM, then wait until
    it's actually loaded (or timeout). Returns True on success, False otherwise.

    No-op + ``True`` return when no space is held for the image model
    (``image_model.space_held``) OR the mode is on-demand: only ``live`` with
    the space held actually preloads the VLM into VRAM. On-demand keeps the
    reserved slot free and loads the VLM lazily on the first real request, so
    there's nothing to prewarm.

    The "load" call is an empty ``/api/generate`` with ``prompt=""`` — Ollama
    treats this as a model-load request and the response carries ``"done": true``
    as soon as the weights are mapped. We use this as a synchronization point.

    ``keep_alive_override`` is useful in tests where the caller wants a
    specific keep_alive regardless of mode.
    """
    if not space_held():
        logger.info("prewarm_vlm: no space held for the image model, skipping")
        return True

    setting = image_model()
    if setting.mode != "live" and keep_alive_override is None:
        logger.info("prewarm_vlm: on-demand → reserved slot stays empty, VLM loads on demand")
        return True

    model = get_active_vlm_model()
    if not model:
        logger.warning("prewarm_vlm: no Vision-LLM set in the main settings")
        return False

    # Both ways (llama-swap profile, Ollama) put the model onto the cards: not while somebody holds them.
    from . import gpu_hold
    held = await asyncio.to_thread(gpu_hold.hold_refusal, gpu_hold.resolve_client())
    if held is not None:
        logger.warning("prewarm_vlm: not loading the VLM, the cards are held: %s", held)
        return False

    # llama.cpp-Describer-Pfad: Existiert ein -visiond-Profil, läuft die
    # Bildanalyse über llama-swap (SSOT-Umleitung in analyze_sequence).
    # Dann warmlaufen lassen heißt: das Profil per Mini-Request laden.
    # keep_alive/num_ctx sind Ollama-Konzepte — Residenz regelt die
    # persistente vision-Gruppe, den Kontext die YAML (-c = VLM_NUM_CTX).
    from .vision_routing import fitting_visiond
    visiond, fit = await asyncio.to_thread(fitting_visiond, str(model))
    if fit is not None and visiond is None:
        logger.info("prewarm_vlm: describer does not fit next to the loaded models: %s", fit.message)
        return False
    if visiond is not None:
        import httpx

        from .vision_routing import release_side_channels_for_describer
        await asyncio.to_thread(release_side_channels_for_describer, visiond)

        from .config import BACKEND_URLS
        url = BACKEND_URLS["llamacpp"].rstrip("/") + "/chat/completions"
        logger.info(
            "prewarm_vlm: loading describer profile %s via llama-swap "
            "(timeout=%.0fs)", visiond, timeout_seconds,
        )
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as hc:
                resp = await hc.post(url, json={
                    "model": visiond,
                    "messages": [{"role": "user", "content": "OK"}],
                    "max_tokens": 1,
                })
                resp.raise_for_status()
        except httpx.HTTPError as e:
            logger.warning("prewarm_vlm: llama-swap load failed: %s", e)
            return False
        return True

    # Ollama's keep_alive accepts a string with unit ("30m", "1h") OR an
    # integer (negative = permanent, positive = seconds). Plain "-1" as
    # a string fails with "missing unit in duration". For "live" we want
    # permanent residency, so pass the integer -1.
    keep_alive: Any = keep_alive_override if keep_alive_override is not None else setting.call_keep_alive()

    try:
        from ollama import AsyncClient
    except ImportError as e:
        logger.error("prewarm_vlm: ollama python client missing: %s", e)
        return False

    # Resolve the Ollama endpoint dynamically: pinned VLM daemon if chat
    # uses a non-ollama backend, default daemon otherwise. Explicit
    # ``host=`` arg wins for tests, then the core setting ``image_model.host``,
    # then the AIfred-orchestrated default.
    from .config import resolve_vlm_host
    effective_host = host or setting.host or resolve_vlm_host()
    client = AsyncClient(host=effective_host)

    # Pass num_ctx explicitly — without it Ollama loads the model with
    # its MAX context, which for qwen3-vl:4b is 262144 tokens. That
    # eats ~26 GB of KV-cache on top of 4 GB weights = ~30 GB VRAM.
    # Image analysis doesn't need that — 4-8K tokens fits a picture
    # plus prompt and response with room to spare.
    # The context of the core setting image_model, the same as every Ollama call of the analysis (at most VLM_NUM_CTX).
    num_ctx = setting.ollama_num_ctx()
    logger.info(
        "prewarm_vlm: loading model=%s keep_alive=%s num_ctx=%d timeout=%.0fs",
        model, keep_alive, num_ctx, timeout_seconds,
    )
    try:
        # Empty prompt + keep_alive → Ollama loads the model and immediately
        # returns done=true. This is the documented warm-up pattern.
        await asyncio.wait_for(
            client.generate(
                model=str(model),
                prompt="",
                keep_alive=keep_alive,
                options={"num_ctx": num_ctx},
                stream=False,
            ),
            timeout=timeout_seconds,
        )
    except TimeoutError:
        logger.warning("prewarm_vlm: load took longer than %.0fs", timeout_seconds)
        return False
    except OLLAMA_ERRORS as e:
        logger.warning("prewarm_vlm: ollama call failed: %s", e)
        return False
    return True


async def is_vlm_loaded(model: str | None = None, host: str | None = None) -> bool:
    """Liegt das Modell gerade im VRAM? Ein Modell mit ``-visiond``-Profil läuft als Describer von
    llama-swap (dorthin lädt es :func:`prewarm_vlm`): geladen, wenn eine seiner Platzierungen geladen ist;
    jedes andere fragt Ollama (``/api/ps``). Ohne ``model`` das konfigurierte VLM.

    Wird vom Load/Unload-Toggle in der UI gerufen, um den Initial-
    Status zu setzen — sonst weiß die UI nicht, ob das Modell vor
    dem Page-Load schon (z.B. durch ein anderes Tool) geladen war."""
    target = model or get_active_vlm_model()
    if not target:
        return False
    from .vision_routing import loaded_describer_placements
    placements = await asyncio.to_thread(loaded_describer_placements, target)
    if placements is not None:
        return bool(placements)
    try:
        from ollama import AsyncClient
    except ImportError as e:
        logger.warning("is_vlm_loaded: ollama python client missing: %s", e)
        return False
    from .config import resolve_vlm_host
    effective_host = host or image_model().host or resolve_vlm_host()
    client = AsyncClient(host=effective_host)
    try:
        # ollama-python AsyncClient.ps() liefert die laufenden Modelle.
        result = await client.ps()
    except OLLAMA_ERRORS as e:
        logger.debug("is_vlm_loaded: ps() failed: %s", e)
        return False
    models = getattr(result, "models", None) or result.get("models", [])
    for m in models:
        name = getattr(m, "name", None) or (m.get("name") if isinstance(m, dict) else None)
        if name == target:
            return True
    return False


async def unload_vlm_model(model: str, host: str | None = None) -> bool:
    """Aus dem VRAM entfernen: ein Modell mit ``-visiond``-Profil, indem llama-swap jede geladene Platzierung
    stoppt; jedes andere über Ollama (gleicher generate-Call wie beim Pre-Warm, aber mit ``keep_alive=0``).
    Wird vom Power-Knopf und beim Modell-Wechsel gerufen, damit das alte Modell nicht parallel zum neuen
    geladen bleibt.

    Raises:
        ServiceControlRefused: llama-swap kennt eine Platzierung nicht, lehnt ab oder antwortet nicht.
    """
    if not model:
        return False
    from .vision_routing import loaded_describer_placements
    placements = await asyncio.to_thread(loaded_describer_placements, model)
    if placements is not None:
        from .service_control import unload_llamaswap_model
        for profile in placements:
            logger.info("unload_vlm_model: llama-swap stops describer %s", profile)
            await asyncio.to_thread(unload_llamaswap_model, profile)
        return True
    try:
        from ollama import AsyncClient
    except ImportError as e:
        logger.error("unload_vlm_model: ollama python client missing: %s", e)
        return False
    from .config import resolve_vlm_host
    effective_host = host or resolve_vlm_host()
    client = AsyncClient(host=effective_host)
    logger.info("unload_vlm_model: dropping model=%s from VRAM", model)
    try:
        await asyncio.wait_for(
            client.generate(
                model=str(model),
                prompt="",
                keep_alive=0,
                stream=False,
            ),
            timeout=10.0,
        )
    except TimeoutError:
        logger.warning("unload_vlm_model: timeout while unloading %s", model)
        return False
    except OLLAMA_ERRORS as e:
        logger.warning("unload_vlm_model: ollama call failed: %s", e)
        return False
    return True
