"""Real hardware readings only: nvidia-smi for the GPU, the OS for system RAM."""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys

FIELDS = ["utilization.gpu", "memory.used", "memory.total", "temperature.gpu", "power.draw", "name"]


def _smi_path() -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    for p in (os.path.expandvars(r"%SystemRoot%\System32\nvidia-smi.exe"),
              os.path.expandvars(r"%ProgramFiles%\NVIDIA Corporation\NVSMI\nvidia-smi.exe")):
        if os.path.isfile(p):
            return p
    return None


def parse_smi(line: str) -> dict:
    parts = [p.strip() for p in line.split(",", len(FIELDS) - 1)]
    if len(parts) != len(FIELDS):
        return {}

    def num(s):
        try:
            return float(s)
        except ValueError:
            return None  # "[N/A]" on fields the driver does not expose

    return {"gpu_util": num(parts[0]), "gpu_mem_used": num(parts[1]), "gpu_mem_total": num(parts[2]),
            "gpu_temp": num(parts[3]), "gpu_power": num(parts[4]), "gpu_name": parts[5]}


def ram() -> dict:
    try:
        if sys.platform == "win32":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in
                    ("total", "avail", "tp", "ap", "tv", "av", "ext")]

            s = Status()
            s.length = ctypes.sizeof(s)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
                return {}
            total, avail = s.total, s.avail
        else:
            info = dict(l.split(":", 1) for l in open("/proc/meminfo"))
            total = int(info["MemTotal"].split()[0]) * 1024
            avail = int(info["MemAvailable"].split()[0]) * 1024
        return {"ram_used": (total - avail) / 1048576, "ram_total": total / 1048576}
    except (OSError, KeyError, ValueError):
        return {}


def _read_gpu() -> dict:
    exe = _smi_path()
    if not exe:
        return {}
    try:
        out = subprocess.run([exe, f"--query-gpu={','.join(FIELDS)}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=3,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = out.stdout.strip().splitlines()
        return parse_smi(lines[0]) if out.returncode == 0 and lines else {}
    except (OSError, subprocess.SubprocessError):
        return {}


async def sample() -> dict:
    return {**await asyncio.to_thread(_read_gpu), **ram()}


class Sampler:
    """Samples only while a generation is running, so idle overhead is zero."""

    def __init__(self, interval=2.0):
        self.interval = interval
        self.rows: list[dict] = []
        self.task: asyncio.Task | None = None

    def start(self):
        self.task = asyncio.create_task(self._loop())

    async def _loop(self):
        while True:
            self.rows.append(await sample())
            await asyncio.sleep(self.interval)

    def stop(self) -> dict:
        if self.task:
            self.task.cancel()

        def vals(k):
            return [r[k] for r in self.rows if r.get(k) is not None]

        def agg(k, fn):
            v = vals(k)
            return round(fn(v), 1) if v else None

        mean = lambda v: sum(v) / len(v)
        return {"gpu_util_avg": agg("gpu_util", mean), "gpu_mem_used_max": agg("gpu_mem_used", max),
                "gpu_temp_max": agg("gpu_temp", max), "gpu_power_avg": agg("gpu_power", mean),
                "ram_used_max": agg("ram_used", max), "hw_samples": len(self.rows)}
