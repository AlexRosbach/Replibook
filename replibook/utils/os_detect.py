from __future__ import annotations

import platform
import shutil
from pathlib import Path


def detect_os() -> str:
    """Return 'linux', 'macos', 'windows', or 'unknown'."""
    system = platform.system()
    if system == "Linux":
        return "linux"
    if system == "Darwin":
        return "macos"
    if system == "Windows":
        return "windows"
    return "unknown"


def has_command(name: str) -> bool:
    return shutil.which(name) is not None


def parse_os_release(text: str) -> dict[str, str]:
    data: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def os_release(path: str = "/etc/os-release") -> dict[str, str]:
    for candidate in (path, "/usr/lib/os-release"):
        try:
            return parse_os_release(Path(candidate).read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
    return {}


_FAMILY_BY_ID = {
    "debian": "Debian",
    "ubuntu": "Debian",
    "linuxmint": "Debian",
    "pop": "Debian",
    "raspbian": "Debian",
    "kali": "Debian",
    "rhel": "RedHat",
    "centos": "RedHat",
    "fedora": "RedHat",
    "rocky": "RedHat",
    "almalinux": "RedHat",
    "ol": "RedHat",
    "amzn": "RedHat",
    "arch": "Archlinux",
    "manjaro": "Archlinux",
    "endeavouros": "Archlinux",
    "opensuse": "Suse",
    "opensuse-leap": "Suse",
    "opensuse-tumbleweed": "Suse",
    "sles": "Suse",
    "alpine": "Alpine",
}


def ansible_os_family(release: dict[str, str]) -> str:
    """Map /etc/os-release data to Ansible's ``ansible_facts.os_family`` value."""
    candidates = [release.get("ID", "")] + release.get("ID_LIKE", "").split()
    for candidate in candidates:
        family = _FAMILY_BY_ID.get(candidate.lower())
        if family:
            return family
    return ""


def linux_package_manager() -> str:
    """Return the primary Linux package manager: apt, dnf, pacman or ''."""
    if has_command("apt-get") and has_command("dpkg-query"):
        return "apt"
    if has_command("dnf") or has_command("yum"):
        return "dnf"
    if has_command("pacman"):
        return "pacman"
    return ""
