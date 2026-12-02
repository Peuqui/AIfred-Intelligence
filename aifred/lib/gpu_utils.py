"""
GPU Utilities - VRAM and RAM detection

Provides functions to query free VRAM and RAM, wait until VRAM settles, compute a context size from memory
(``calculate_context_from_memory``) and tell MoE from dense models.
"""

import asyncio
import logging
from pathlib import Path

import requests

from . import nvidia_smi
from .config import (
    DEFAULT_OLLAMA_URL,
)
from .gguf_utils import read_gguf_field
from .timer import Timer

logger = logging.getLogger(__name__)




def total_actual_vram_gb(gpu_info) -> float:
    """Calculate total actual VRAM from GPU info (not nominal/marketing).

    Single source of truth for VRAM total display.
    """
    if gpu_info.all_gpu_vram_mb:
        return float(round(sum(gpu_info.all_gpu_vram_mb) / 1024, 1))
    return float(round(gpu_info.vram_mb / 1024, 1))


def get_free_vram_mb() -> int | None:
    """
    Query free VRAM via nvidia-smi.

    For multi-GPU systems, returns the SUM of free VRAM across ALL GPUs.

    Returns:
        int: Total free VRAM in MB (summed across all GPUs), or None if GPU unavailable
    """
    rows = nvidia_smi.query("index,name,memory.free")
    if not rows:
        return None

    total_free = 0
    for i, row in enumerate(rows):
        free = int(row["memory.free"])
        total_free += free
        if len(rows) > 1:
            logger.debug(f"   GPU {i} ({row['name']}): {free} MB free")

    if len(rows) > 1:
        logger.debug(f"   Total free VRAM (sum of {len(rows)} GPUs): {total_free} MB")

    return total_free


async def wait_for_vram_stable(
    max_wait_seconds: float = 10.0,
    stability_threshold_mb: int = 100,
    check_interval: float = 0.5
) -> tuple[bool, float, int]:
    """
    Wait for VRAM to stabilize after model unloading.

    Instead of a fixed sleep, this polls VRAM until it stops changing.
    This handles slower GPUs (like P40) and large models that take
    longer to release memory.

    Args:
        max_wait_seconds: Maximum time to wait (default 10s)
        stability_threshold_mb: VRAM change below this = stable (default 100MB)
        check_interval: Time between checks (default 0.5s)

    Returns:
        tuple: (stabilized: bool, wait_time: float, final_vram_mb: int)
    """
    timer = Timer()
    last_vram = get_free_vram_mb()
    stable_count = 0
    required_stable_checks = 4  # Need 4 consecutive stable readings (was 2)

    if last_vram is None:
        # No VRAM info available, just wait a bit
        await asyncio.sleep(2.0)
        return (True, 2.0, 0)

    while timer.elapsed() < max_wait_seconds:
        await asyncio.sleep(check_interval)
        current_vram = get_free_vram_mb()

        if current_vram is None:
            continue

        vram_change = abs(current_vram - last_vram)

        if vram_change < stability_threshold_mb:
            stable_count += 1
            if stable_count >= required_stable_checks:
                # VRAM is stable after 4 consecutive readings
                return (True, timer.elapsed(), current_vram)
        else:
            # VRAM still changing, reset counter
            stable_count = 0

        last_vram = current_vram

    # Timeout - return current state
    final_vram = get_free_vram_mb() or 0
    return (False, timer.elapsed(), final_vram)


def get_gpu_model_name(gpu_index: int = 0) -> str | None:
    """
    Get GPU model name (e.g., "NVIDIA GeForce RTX 3090 Ti")

    Args:
        gpu_index: GPU index (default: 0 for primary GPU)

    Returns:
        GPU model name string, or None if unavailable
    """
    rows = nvidia_smi.query("name", gpu_index=gpu_index)
    if not rows:
        return None
    return rows[0]["name"]


def get_all_gpus_memory_info() -> dict | None:
    """
    Query memory info for ALL GPUs in the system via nvidia-smi.

    Returns aggregated stats plus per-GPU details.

    Returns:
        Dict with keys:
        - gpu_count: Number of GPUs
        - total_mb: Total VRAM summed across all GPUs
        - free_mb: Free VRAM summed across all GPUs
        - used_mb: Used VRAM summed across all GPUs
        - gpu_models: List of GPU model names
        - per_gpu: List of dicts with per-GPU info
        Or None if unavailable
    """
    rows = nvidia_smi.query(
        fields="uuid,index,name,memory.total,memory.used,memory.free",
    )
    if not rows:
        return None

    total_mb = 0
    free_mb = 0
    used_mb = 0
    gpu_models: list[str] = []
    per_gpu: list[dict] = []

    for i, row in enumerate(rows):
        gt = int(row["memory.total"])
        gf = int(row["memory.free"])
        gu = int(row["memory.used"])
        total_mb += gt
        free_mb += gf
        used_mb += gu
        gpu_models.append(row["name"])
        per_gpu.append({
            "uuid": row.get("uuid", ""),
            "index": i,
            "gpu_model": row["name"],
            "total_mb": gt,
            "free_mb": gf,
            "used_mb": gu
        })

    return {
        "gpu_count": len(rows),
        "total_mb": total_mb,
        "free_mb": free_mb,
        "used_mb": used_mb,
        "gpu_models": gpu_models,
        "per_gpu": per_gpu
    }


def get_free_ram_mb() -> int | None:
    """
    Query free system RAM using psutil.

    Returns:
        int: Available RAM in MB, or None if unavailable
    """
    try:
        import psutil
        mem = psutil.virtual_memory()
        return int(mem.available / (1024 * 1024))
    except ImportError:
        logger.warning("psutil not installed - install via: pip install psutil")
        return None
    except (OSError, AttributeError) as e:
        logger.debug(f"Could not query RAM via psutil: {e}")
        return None


def get_swap_used_mb() -> int | None:
    """
    Query current swap usage using psutil.

    Returns:
        int: Used swap in MB, or None if unavailable
    """
    try:
        import psutil
        swap = psutil.swap_memory()
        return int(swap.used / (1024 * 1024))
    except ImportError:
        return None
    except (OSError, AttributeError) as e:
        logger.debug(f"Could not query swap via psutil: {e}")
        return None


def calculate_context_from_memory(
    available_mb: float,
    reserve_mb: float,
    ratio_mb_per_token: float,
    max_context: int | None = None
) -> int:
    """
    Calculate maximum context tokens based on available memory.

    Universal function for both VRAM and RAM (Hybrid mode) calculations.
    Uses the formula: max_tokens = (available_mb - reserve_mb) / ratio_mb_per_token

    Args:
        available_mb: Available memory in MB (from get_free_vram_mb or get_free_ram_mb)
        reserve_mb: Memory to keep free in MB (headroom)
        ratio_mb_per_token: MB per token (0.10 for MoE, 0.15 for Dense models)
        max_context: Optional upper limit (e.g., native context limit)

    Returns:
        int: Maximum context tokens, or 0 if not enough memory
    """
    usable_mb = available_mb - reserve_mb
    if usable_mb <= 0:
        return 0

    calculated_tokens = int(usable_mb / ratio_mb_per_token)

    if max_context is not None:
        return min(calculated_tokens, max_context)
    return calculated_tokens


def is_moe_model(model_name: str, ollama_url: str = DEFAULT_OLLAMA_URL) -> bool:
    """
    Detect if model is MoE (Mixture of Experts) architecture.

    Detection priority:
    1. Cached expert_count in model_vram_cache.json (instant)
    2. GGUF metadata: {arch}.expert_count field (for llama-swap models with gguf_path)
    3. Name-based: "-A{N}B" pattern (e.g. A3B, A22B) → MoE active parameter indicator
    4. Ollama API family field (for Ollama-only models)

    Results are cached in model_vram_cache.json for future calls.

    Args:
        model_name: Model name (Ollama tag or llama-swap model ID)
        ollama_url: Ollama API base URL

    Returns:
        True if MoE, False if Dense or unknown
    """
    from .model_vram_cache import get_expert_counts, load_cache, set_expert_counts

    # Method 1: Check cached expert_count (fastest path)
    cached = get_expert_counts(model_name)
    if cached is not None:
        is_moe = cached["expert_count"] > 1
        logger.debug(
            f"{'✅ MoE' if is_moe else '📊 Dense'} (cached): {model_name} "
            f"(experts: {cached['expert_count']}, active: {cached['expert_used_count']})"
        )
        return is_moe

    # Method 2: Read from GGUF metadata (llama-swap models have gguf_path in cache)
    cache = load_cache()
    entry = cache.get(model_name, {})
    gguf_path_str = entry.get("gguf_path")

    if gguf_path_str:
        gguf_path = Path(gguf_path_str)
        if gguf_path.exists():
            expert_count = read_gguf_field(gguf_path, ".expert_count")
            if expert_count is not None and expert_count > 1:
                expert_used = read_gguf_field(gguf_path, ".expert_used_count") or 0
                set_expert_counts(model_name, expert_count, expert_used)
                logger.debug(
                    f"✅ MoE detected (GGUF): {model_name} "
                    f"(experts: {expert_count}, active: {expert_used})"
                )
                return True
            elif expert_count is not None:
                # expert_count == 0 or 1 → Dense, cache it
                set_expert_counts(model_name, expert_count, 0)
                logger.debug(f"📊 Dense model (GGUF): {model_name}")
                return False

    # Method 3: Name-based detection — "-A{N}B" pattern (e.g. A3B, A22B, A32B)
    # This is a strong MoE indicator used by Qwen, GLM, and other model families
    import re as _re
    active_match = _re.search(r'-[Aa](\d+)[Bb]', model_name)
    if active_match:
        active_params = int(active_match.group(1))
        logger.debug(
            f"✅ MoE detected (name pattern): {model_name} "
            f"(active: {active_params}B)"
        )
        return True

    # Method 4: Query Ollama API for family field
    try:
        response = requests.post(
            f"{ollama_url}/api/show",
            json={"name": model_name},
            timeout=5.0
        )

        if response.status_code == 200:
            data = response.json()
            family = data.get("details", {}).get("family", "")
            moe_families = ["moe", "mixtral", "qwen3moe", "deepseek-moe"]
            is_moe = any(indicator in family.lower() for indicator in moe_families)

            if is_moe:
                logger.debug(f"✅ MoE detected (Ollama API): {model_name} (family: {family})")
            else:
                logger.debug(f"📊 Dense model (Ollama API): {model_name} (family: {family})")

            return is_moe

    except (requests.RequestException, ValueError) as e:  # Ollama unreachable or no JSON
        logger.debug(f"Ollama API query failed for {model_name}: {e}")

    logger.debug(f"📊 MoE detection inconclusive, defaulting to Dense: {model_name}")
    return False


# ============================================================
# GPU UTILIZATION MONITORING (für InactivityMonitor)
# ============================================================
