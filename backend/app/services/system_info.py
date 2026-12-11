"""Portable host and GPU information for the system health endpoint."""

import csv
import json
import logging
import os
import platform
import shlex
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)


def _processor_name() -> str | None:
    processor = platform.processor().strip()
    if processor:
        return processor

    if platform.system() == "Linux":
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.lower().startswith(("model name", "hardware")):
                    _, _, value = line.partition(":")
                    if value.strip():
                        return value.strip()
        except OSError:
            logger.debug("Could not read Linux CPU model information")

    return None


def get_host_info() -> dict:
    """Return OS and processor identifiers without assuming a Linux distro."""
    system = platform.system()
    os_name = system
    kernel = platform.release()

    if system == "Linux":
        try:
            release = platform.freedesktop_os_release()
            os_name = release.get("PRETTY_NAME") or release.get("NAME") or system
        except (AttributeError, OSError):
            pass
    elif system == "Windows":
        os_name = f"Windows {platform.release()}"
        kernel = platform.version()

    return {
        "os": os_name,
        "kernel": kernel,
        "architecture": platform.machine() or "Unknown",
        "processor": _processor_name(),
        "logical_processors": os.cpu_count(),
    }


def _number_or_none(value: str) -> float | None:
    value = value.strip()
    if not value or value.upper() in {"N/A", "[N/A]", "NOT SUPPORTED"}:
        return None

    try:
        return float(value)
    except ValueError:
        return None


def _nvidia_gpus() -> list[dict] | None:
    executable = shutil.which("nvidia-smi")
    if executable is None:
        return None

    try:
        result = subprocess.run(
            [
                executable,
                "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.warning("Could not query NVIDIA GPU telemetry")
        return None

    if result.returncode != 0:
        logger.warning("NVIDIA GPU telemetry query failed")
        return None

    devices = []
    for row in csv.reader(result.stdout.splitlines()):
        if len(row) != 4 or not row[0].strip():
            continue

        used_mib = _number_or_none(row[2])
        total_mib = _number_or_none(row[3])
        devices.append(
            {
                "name": row[0].strip(),
                "utilization_percent": _number_or_none(row[1]),
                "memory_used_bytes": int(used_mib * 1024 * 1024)
                if used_mib is not None
                else None,
                "memory_total_bytes": int(total_mib * 1024 * 1024)
                if total_mib is not None
                else None,
                "telemetry_available": True,
            }
        )

    return devices or None


def _windows_gpus() -> list[dict] | None:
    executable = shutil.which("powershell.exe") or shutil.which("pwsh")
    if executable is None:
        return None

    try:
        result = subprocess.run(
            [
                executable,
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-CimInstance Win32_VideoController | "
                "Select-Object Name,AdapterRAM | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.warning("Could not query Windows GPU inventory")
        return None

    if result.returncode != 0:
        logger.warning("Windows GPU inventory query failed")
        return None

    try:
        records = json.loads(result.stdout)
    except json.JSONDecodeError:
        logger.warning("Windows GPU inventory returned invalid JSON")
        return None

    if isinstance(records, dict):
        records = [records]
    if not isinstance(records, list):
        return None

    devices = []
    for record in records:
        if not isinstance(record, dict) or not record.get("Name"):
            continue
        memory = record.get("AdapterRAM")
        if not isinstance(memory, int) or memory <= 0 or memory >= 0xFFFFFFFF:
            memory = None
        devices.append(
            {
                "name": str(record["Name"]),
                "utilization_percent": None,
                "memory_used_bytes": None,
                "memory_total_bytes": memory,
                "telemetry_available": False,
            }
        )

    return devices or None


def _linux_gpus() -> list[dict] | None:
    executable = shutil.which("lspci")
    if executable is None:
        return _linux_sysfs_gpus()

    try:
        result = subprocess.run(
            [executable, "-mm"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.warning("Could not query Linux GPU inventory")
        return _linux_sysfs_gpus()

    if result.returncode != 0:
        logger.warning("Linux GPU inventory query failed")
        return _linux_sysfs_gpus()

    devices = []
    for line in result.stdout.splitlines():
        try:
            fields = shlex.split(line)
        except ValueError:
            continue
        if len(fields) < 4 or not any(
            kind in fields[1].lower()
            for kind in ("vga", "3d controller", "display controller")
        ):
            continue

        devices.append(
            {
                "name": f"{fields[2]} {fields[3]}",
                "utilization_percent": None,
                "memory_used_bytes": None,
                "memory_total_bytes": None,
                "telemetry_available": False,
            }
        )

    return devices or _linux_sysfs_gpus()


def _linux_sysfs_gpus() -> list[dict] | None:
    vendor_names = {
        "0x1002": "AMD",
        "0x10de": "NVIDIA",
        "0x8086": "Intel",
    }
    devices = []
    try:
        cards = Path("/sys/class/drm").iterdir()
        for card in cards:
            if not card.name.startswith("card") or not card.name[4:].isdigit():
                continue
            device_path = card / "device"
            vendor_id = (device_path / "vendor").read_text().strip().lower()
            device_id = (device_path / "device").read_text().strip().lower()
            vendor_name = vendor_names.get(vendor_id)
            if vendor_name:
                devices.append(
                    {
                        "name": (
                            f"{vendor_name} graphics device "
                            f"({vendor_id[2:]}:{device_id.removeprefix('0x')})"
                        ),
                        "utilization_percent": None,
                        "memory_used_bytes": None,
                        "memory_total_bytes": None,
                        "telemetry_available": False,
                    }
                )
    except OSError:
        logger.debug("Could not read Linux GPU inventory from sysfs")

    return devices or None


def get_gpu_info() -> dict:
    """Prefer live NVIDIA telemetry and fall back to OS GPU inventory."""
    devices = _nvidia_gpus()
    if devices is None and platform.system() == "Windows":
        devices = _windows_gpus()
    elif devices is None and platform.system() == "Linux":
        devices = _linux_gpus()

    if devices:
        return {
            "detected": True,
            "devices": devices,
            "message": None,
        }

    return {
        "detected": False,
        "devices": [],
        "message": "No GPU was reported by the available system tools.",
    }
