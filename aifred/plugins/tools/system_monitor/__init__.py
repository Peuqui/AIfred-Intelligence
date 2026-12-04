"""System Monitor Plugin — CPU, RAM, GPU, Disk, Uptime, loaded model, STT and TTS state."""

import asyncio
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ....lib.function_calling import Tool
from ....lib.security import TIER_READONLY
from ....lib.plugin_base import PluginContext, load_tool_description, load_tool_parameters
from ....lib.logging_utils import log_message
from ....lib.service_status import get_monitor


# A command that does not start, times out or fails, or output in an unexpected shape.
_READ_FAILED = (OSError, subprocess.SubprocessError, IndexError)


async def _command_output(*command: str) -> str:
    """Output of a short system command, run in a thread so it does not block the event loop."""
    return await asyncio.to_thread(subprocess.check_output, list(command), text=True, timeout=5)


@dataclass
class SystemMonitorPlugin:
    name: str = "system_monitor"

    def is_available(self) -> bool:
        return True

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        tools: list[Tool] = []

        async def _system_status(components: str = "all") -> str:
            """Get system status: CPU, RAM, GPU, Disk, Uptime, model, STT, TTS."""
            result: dict[str, Any] = {}
            parts = [c.strip().lower() for c in components.split(",")]
            check_all = "all" in parts

            # Uptime + Load
            if check_all or "cpu" in parts or "uptime" in parts:
                try:
                    uptime_out = (await _command_output("uptime", "-p")).strip()
                    loads = Path("/proc/loadavg").read_text().split()
                    result["uptime"] = uptime_out
                    result["cpu"] = {
                        "cores": os.cpu_count(),
                        "load_1m": loads[0],
                        "load_5m": loads[1],
                        "load_15m": loads[2],
                    }
                except _READ_FAILED as e:
                    result["cpu"] = {"error": str(e)}

            # RAM
            if check_all or "ram" in parts or "memory" in parts:
                try:
                    mem_out = (await _command_output("free", "-h", "--si")).strip()
                    lines = mem_out.split("\n")
                    if len(lines) >= 2:
                        values = lines[1].split()
                        result["ram"] = {
                            "total": values[1],
                            "used": values[2],
                            "free": values[3],
                            "available": values[6] if len(values) > 6 else "",
                        }
                    if len(lines) >= 3:
                        swap = lines[2].split()
                        result["swap"] = {
                            "total": swap[1],
                            "used": swap[2],
                            "free": swap[3],
                        }
                except _READ_FAILED as e:
                    result["ram"] = {"error": str(e)}

            # GPU (nvidia-smi)
            if check_all or "gpu" in parts:
                from ....lib.nvidia_smi import query
                # nvidia-smi is a subprocess: in a thread, the event loop does not wait for it.
                rows = await asyncio.to_thread(
                    query,
                    "index,name,memory.total,memory.used,"
                    "memory.free,temperature.gpu,utilization.gpu",
                )
                if rows is None:
                    result["gpus"] = {"error": "nvidia-smi unavailable"}
                else:
                    result["gpus"] = [
                        {
                            "index": r["index"],
                            "name": r["name"],
                            "vram_total_mb": r["memory.total"],
                            "vram_used_mb": r["memory.used"],
                            "vram_free_mb": r["memory.free"],
                            "temp_c": r["temperature.gpu"],
                            "utilization_pct": r["utilization.gpu"],
                        }
                        for r in rows
                    ]

            # Disk
            if check_all or "disk" in parts:
                try:
                    disk_out = (await _command_output(
                        "df", "-h", "--output=target,size,used,avail,pcent", "/", "/home",
                    )).strip()
                    disks = []
                    for line in disk_out.split("\n")[1:]:
                        cols = line.split()
                        if len(cols) >= 5:
                            disks.append({
                                "mount": cols[0],
                                "size": cols[1],
                                "used": cols[2],
                                "available": cols[3],
                                "usage_pct": cols[4],
                            })
                    result["disks"] = disks
                except _READ_FAILED as e:
                    result["disks"] = {"error": str(e)}

            # Temperatures (optional) — extract key values only
            if check_all or "temp" in parts:
                try:
                    sensors_out = await _command_output("sensors", "-j")
                    raw = json.loads(sensors_out)
                    temps: dict[str, str] = {}
                    for chip, data in raw.items():
                        if not isinstance(data, dict):
                            continue
                        for label, values in data.items():
                            if not isinstance(values, dict):
                                continue
                            for key, val in values.items():
                                if "input" in key and isinstance(val, (int, float)) and val > 0:
                                    temps[f"{chip}/{label}"] = f"{val:.0f}°C"
                    if temps:
                        result["temps"] = temps
                except FileNotFoundError:
                    # lm-sensors nicht installiert — Temperaturen sind optional,
                    # kein Fehler (bewusst kein Eintrag im Resultat)
                    pass
                except (*_READ_FAILED, ValueError) as e:  # ValueError: sensors gave no valid JSON
                    # Kaputtes sensors-Output o.ä. NICHT still verschlucken —
                    # sichtbar machen wie bei CPU/RAM/Disk
                    result["temps"] = {"error": str(e)}

            # Loaded model, speech recognition, speech output (SSOT: lib/service_status)
            if check_all or {"model", "stt", "tts"} & set(parts):
                snapshot = (await get_monitor().refreshed_snapshot()).as_json()
                if check_all or "model" in parts:
                    result["model"] = (
                        {"models": snapshot["models"]} if snapshot["llm_reachable"] else {"error": "llama-swap not reachable"}
                    )
                if check_all or "stt" in parts:
                    result["stt"] = {"loaded": snapshot["stt"]} if snapshot["stt_reachable"] else {"error": "STT service not reachable"}
                if check_all or "tts" in parts:
                    result["tts"] = {"running": snapshot["tts"]} if snapshot["tts_reachable"] else {"error": "TTS service not reachable"}

            log_message(f"📊 system_status: {list(result.keys())}")
            return json.dumps(result, ensure_ascii=False)

        tools.append(Tool(
            name="system_status",
            tier=TIER_READONLY,
            description=(
                load_tool_description(__file__, "system_status")
            ),
            parameters=load_tool_parameters(__file__, "system_status"),
            executor=_system_status,
        ))

        return tools

    def get_prompt_instructions(self, lang: str, granted_tools: set[str]) -> str:
        # Kein Hardcoding — atomare Fragmente in prompts/<de|en>/ beim Plugin.
        from ....lib.plugin_base import load_plugin_instructions
        return load_plugin_instructions(self, lang, granted_tools)

    def get_ui_status(self, tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
        if tool_name == "system_status":
            return "📊 System Status"
        return ""


plugin = SystemMonitorPlugin()
