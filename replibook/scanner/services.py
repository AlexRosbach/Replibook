from __future__ import annotations

import os

from replibook.models.scan_result import ServiceInfo
from replibook.scanner.base import BaseScanner
from replibook.utils import detect_os, has_command, linux_package_manager
from replibook.utils.pkgowner import package_owners

_LINUX_SKIP_PREFIXES = (
    "systemd-", "dbus", "getty", "serial-getty", "user@", "user-runtime-dir@", "session-",
    "init.scope", "-.mount", "-.slice", "snap.", "autovt@", "container-getty@",
)
# Units created by the init system or the kernel; never managed by a playbook.
_LINUX_SKIP_NAMES = {
    "emergency", "rescue", "console-getty", "kmod-static-nodes", "ldconfig",
    "plymouth-quit", "plymouth-quit-wait", "plymouth-read-write", "plymouth-start",
}
_UNIT_DIRS = ("/etc/systemd/system", "/usr/local/lib/systemd/system", "/usr/lib/systemd/system", "/lib/systemd/system")


def parse_systemctl_show(output: str) -> dict[str, dict[str, str]]:
    """Parse `systemctl show -p Id -p FragmentPath ...` output into {unit_id: props}."""
    units: dict[str, dict[str, str]] = {}
    current: dict[str, str] = {}
    for line in output.splitlines() + [""]:
        if not line.strip():
            if current.get("Id"):
                units[current["Id"]] = current
            current = {}
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            current[key] = value
    return units


def display_name(unit: str) -> str:
    return unit.removesuffix(".service")


def unit_name(name: str) -> str:
    """Inverse of display_name: plain names are services, others keep their suffix."""
    return name if name.endswith((".timer", ".socket", ".path")) else f"{name}.service"


class ServiceScanner(BaseScanner):
    def scan(self) -> list[ServiceInfo]:
        os_name = detect_os()
        if os_name == "macos":
            return self._scan_macos()
        if os_name == "windows":
            return self._scan_windows()
        return self._scan_linux()

    # ── Linux (systemd) ───────────────────────────────────────────────────

    def _scan_linux(self) -> list[ServiceInfo]:
        if not has_command("systemctl"):
            return []

        enabled = self._systemctl_set("list-unit-files", "service", ["--state=enabled"])
        enabled |= self._systemctl_set("list-unit-files", "timer", ["--state=enabled"])
        enabled |= self._systemctl_set("list-unit-files", "socket", ["--state=enabled"])
        active = self._systemctl_set("list-units", "service", ["--state=active"])
        active |= self._systemctl_set("list-units", "timer", ["--state=active"])

        units = sorted(
            unit for unit in enabled | active
            if not unit.startswith(_LINUX_SKIP_PREFIXES)
            and display_name(unit) not in _LINUX_SKIP_NAMES
            and not display_name(unit).endswith("@")
        )
        paths = self._unit_paths(units)
        # Units generated at runtime (/run) are not reproducible configuration.
        units = [unit for unit in units if not paths.get(unit, "").startswith("/run/")]
        owners = package_owners(sorted({p for p in paths.values() if p}), linux_package_manager())

        # Without a running systemd (containers, chroots) the active state is unknown.
        # Leave it empty so the playbook only manages enablement instead of stopping everything.
        booted = os.path.isdir("/run/systemd/system")
        services = []
        for unit in units:
            unit_path = paths.get(unit, "")
            services.append(ServiceInfo(
                name=display_name(unit),
                enabled=unit in enabled,
                state=("started" if unit in active else "stopped") if booted else "",
                manager="systemd",
                unit_path=unit_path,
                package=owners.get(unit_path, ""),
                custom=unit_path.startswith("/etc/systemd/system/") and unit_path not in owners,
            ))
        return services

    def _systemctl_set(self, subcommand: str, unit_type: str, extra_args: list[str]) -> set[str]:
        output = self._run([
            "systemctl", subcommand, f"--type={unit_type}",
            "--no-pager", "--no-legend", "--plain", *extra_args,
        ])
        names = set()
        for line in output.splitlines():
            parts = line.split()
            if parts and parts[0].endswith(f".{unit_type}"):
                names.add(parts[0])
        return names

    def _unit_paths(self, units: list[str]) -> dict[str, str]:
        paths: dict[str, str] = {}
        if units:
            output = self._run(["systemctl", "show", "-p", "Id", "-p", "FragmentPath", *units], timeout=60)
            for unit_id, props in parse_systemctl_show(output).items():
                if props.get("FragmentPath"):
                    paths[unit_id] = props["FragmentPath"]
        for unit in units:
            if unit in paths:
                continue
            lookup = unit
            if "@" in unit and not unit.endswith("@.service"):
                prefix, suffix = unit.split("@", 1)
                lookup = f"{prefix}@.{suffix.rsplit('.', 1)[-1]}"
            for directory in _UNIT_DIRS:
                candidate = os.path.join(directory, lookup)
                if os.path.isfile(candidate):
                    paths[unit] = os.path.realpath(candidate) if not candidate.startswith("/etc/") else candidate
                    break
        return paths

    # ── macOS (Homebrew services) ─────────────────────────────────────────

    def _scan_macos(self) -> list[ServiceInfo]:
        if not has_command("brew"):
            return []

        output = self._run(["brew", "services", "list"])
        services = []

        for line in output.splitlines()[1:]:  # skip header
            parts = line.split()
            if len(parts) < 2:
                continue
            name = parts[0]
            status = parts[1].lower()
            if status == "none":
                continue
            services.append(ServiceInfo(
                name=name,
                enabled=status == "started",
                state="started" if status == "started" else "stopped",
                manager="homebrew",
            ))
        return sorted(services, key=lambda s: s.name)

    # ── Windows services ──────────────────────────────────────────────────

    def _scan_windows(self) -> list[ServiceInfo]:
        if not has_command("powershell"):
            return []

        script = r"""
Get-CimInstance Win32_Service |
  Where-Object { $_.State -eq 'Running' -or $_.StartMode -in @('Auto', 'Automatic') } |
  Select-Object Name, State, StartMode, PathName |
  Sort-Object Name |
  ConvertTo-Json -Depth 3
"""
        services = []
        for item in self._json_list(self._powershell(script)):
            name = str(item.get("Name", "")).strip()
            if not name:
                continue
            state = str(item.get("State", "")).lower()
            start_mode = str(item.get("StartMode", "")).lower()
            services.append(ServiceInfo(
                name=name,
                enabled=start_mode in {"auto", "automatic"},
                state="started" if state == "running" else "stopped",
                manager="windows",
                unit_path=str(item.get("PathName", "") or ""),
            ))
        return services
