import json
import platform
import subprocess

from app.services import system_info


def test_host_info_uses_linux_distribution_name(monkeypatch):
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "freedesktop_os_release", lambda: {
        "PRETTY_NAME": "Fedora Linux 44",
    })
    monkeypatch.setattr(platform, "release", lambda: "6.14.0")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(platform, "processor", lambda: "Test CPU")

    host = system_info.get_host_info()

    assert host["os"] == "Fedora Linux 44"
    assert host["kernel"] == "6.14.0"
    assert host["architecture"] == "x86_64"
    assert host["processor"] == "Test CPU"


def test_nvidia_gpu_info_includes_live_utilization_and_memory(monkeypatch):
    monkeypatch.setattr(system_info.shutil, "which", lambda name: "/usr/bin/nvidia-smi" if name == "nvidia-smi" else None)
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        system_info.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0],
            0,
            "GeForce RTX 4070, 27, 2048, 8192\n",
            "",
        ),
    )

    gpu = system_info.get_gpu_info()

    assert gpu["detected"] is True
    assert gpu["devices"] == [
        {
            "name": "GeForce RTX 4070",
            "utilization_percent": 27.0,
            "memory_used_bytes": 2048 * 1024 * 1024,
            "memory_total_bytes": 8192 * 1024 * 1024,
            "telemetry_available": True,
        },
    ]


def test_linux_gpu_inventory_falls_back_to_pci_devices(monkeypatch):
    monkeypatch.setattr(
        system_info.shutil,
        "which",
        lambda name: "/usr/bin/lspci" if name == "lspci" else None,
    )
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        system_info.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0],
            0,
            '00:02.0 "VGA compatible controller" "Intel Corporation" "UHD Graphics 770"\n',
            "",
        ),
    )

    gpu = system_info.get_gpu_info()

    assert gpu["detected"] is True
    assert gpu["devices"][0]["name"] == "Intel Corporation UHD Graphics 770"
    assert gpu["devices"][0]["telemetry_available"] is False


def test_windows_gpu_inventory_reads_video_controller_names(monkeypatch):
    monkeypatch.setattr(
        system_info.shutil,
        "which",
        lambda name: "powershell.exe" if name == "powershell.exe" else None,
    )
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        system_info.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0],
            0,
            json.dumps({"Name": "NVIDIA GeForce RTX 4070", "AdapterRAM": 2147483648}),
            "",
        ),
    )

    gpu = system_info.get_gpu_info()

    assert gpu["detected"] is True
    assert gpu["devices"][0]["name"] == "NVIDIA GeForce RTX 4070"
    assert gpu["devices"][0]["memory_total_bytes"] == 2147483648
    assert gpu["devices"][0]["telemetry_available"] is False
