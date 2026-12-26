"""System & AI process monitor using psutil."""

from __future__ import annotations

import os
import socket
import time

import psutil

from ..models import ProcessInfo, SystemStats

_AI_KEYWORDS: list[tuple[str, str]] = [
    ("antigravity", "agy"),
    ("agy", "agy"),
    ("claude", "claude"),
    ("codex", "codex"),
]


def match_ai_process(name: str, cmdline: str) -> str:
    """Return provider id if a process belongs to an AI CLI/daemon, else ''."""
    lower_cmd = cmdline.lower()
    lower_name = name.lower()
    if "aitop" in lower_cmd or "aitop" in lower_name:
        return ""

    # Match Antigravity language servers specifically (avoid tagging unrelated LSPs)
    if "language_server" in lower_name or "language_server" in lower_cmd:
        if "antigravity" in lower_cmd or "/agy" in lower_cmd:
            return "agy"
        return ""

    padded_cmd = f" {lower_cmd} "
    for kw, prov in _AI_KEYWORDS:
        if kw == "agy":
            if (
                lower_name == "agy"
                or lower_name.startswith("agy-")
                or "/agy " in padded_cmd
                or lower_cmd.endswith("/agy")
                or " agy " in padded_cmd
            ):
                return prov
        elif kw in lower_name or f"/{kw}" in lower_cmd or f" {kw} " in padded_cmd:
            return prov
    return ""


class SystemCollector:
    """Collects server CPU/RAM/load and running AI CLI/daemon processes."""

    def __init__(self) -> None:
        # Prime psutil cpu_percent
        psutil.cpu_percent(interval=None)
        self._hostname = socket.gethostname()
        self._own_pid = os.getpid()

    def collect(self) -> SystemStats:
        now = time.time()
        cpu_pct = psutil.cpu_percent(interval=None)
        cpu_cnt = psutil.cpu_count(logical=True) or 1
        vm = psutil.virtual_memory()
        try:
            load = os.getloadavg()
        except OSError:
            load = (0.0, 0.0, 0.0)
        uptime = max(0.0, now - psutil.boot_time())

        procs: list[ProcessInfo] = []
        for proc in psutil.process_iter(
            ["pid", "name", "cmdline", "cpu_percent", "memory_info", "create_time", "status"]
        ):
            try:
                info = proc.info
                pid = int(info["pid"])
                if pid == self._own_pid:
                    continue
                name = str(info.get("name") or "")
                cmd_list = info.get("cmdline") or []
                cmdline = " ".join(cmd_list) if cmd_list else name

                matched_provider = match_ai_process(name, cmdline)
                if not matched_provider:
                    continue

                mem_info = info.get("memory_info")
                mem_mb = (mem_info.rss / 1_048_576.0) if mem_info else 0.0
                ctime = float(info.get("create_time") or now)
                procs.append(
                    ProcessInfo(
                        pid=pid,
                        provider=matched_provider,
                        name=name[:24],
                        cmdline=cmdline[:110],
                        cpu_percent=float(info.get("cpu_percent") or 0.0),
                        memory_mb=mem_mb,
                        uptime_seconds=max(0.0, now - ctime),
                        status=str(info.get("status") or ""),
                    )
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        procs.sort(key=lambda p: p.memory_mb, reverse=True)
        return SystemStats(
            hostname=self._hostname,
            cpu_percent=cpu_pct,
            cpu_count=cpu_cnt,
            mem_used_gb=vm.used / 1_073_741_824.0,
            mem_total_gb=vm.total / 1_073_741_824.0,
            mem_percent=vm.percent,
            load_avg=(round(load[0], 2), round(load[1], 2), round(load[2], 2)),
            uptime_seconds=uptime,
            ai_processes=procs[:25],
        )
