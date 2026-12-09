from __future__ import annotations

import getpass
import glob
import json
import os
import re
import tempfile

from replibook.models.scan_result import PackageInfo
from replibook.scanner.base import BaseScanner
from replibook.utils import detect_os, has_command, linux_package_manager

# Versioned kernel packages are tied to the source kernel build and are usually not
# installable on another release. The meta packages (linux-image-generic, ...) are kept.
_VERSIONED_KERNEL = re.compile(r"^linux-[a-z0-9-]*?\d+\.\d+")
_RPM_PSEUDO = {"gpg-pubkey"}
_SNAP_SKIP_NOTES = {"base", "snapd", "core"}
_SNAP_SKIP_PREFIXES = ("gtk-common-themes", "gnome-", "kde-frameworks", "mesa-", "core")
_NPM_SKIP = {"npm", "corepack"}


def is_versioned_kernel(name: str) -> bool:
    return bool(_VERSIONED_KERNEL.match(name))


def parse_apt_list_local(output: str) -> set[str]:
    """Return packages that `apt list --installed` marks as [installed,local]."""
    local = set()
    for line in output.splitlines():
        if "/" not in line or "[" not in line:
            continue
        name = line.split("/", 1)[0].strip()
        flags = line.rsplit("[", 1)[1]
        if "local" in flags.split("]")[0].split(","):
            local.add(name)
    return local


def parse_snap_list(output: str) -> list[PackageInfo]:
    packages = []
    lines = output.splitlines()
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        name, version, rev, tracking = parts[0], parts[1], parts[2], parts[3]
        notes = parts[5] if len(parts) > 5 else ""
        note_set = set(notes.split(","))
        if note_set & _SNAP_SKIP_NOTES or name.startswith(_SNAP_SKIP_PREFIXES) or name == "snapd":
            continue
        local = rev.startswith("x") or tracking in {"-", ""}
        packages.append(PackageInfo(
            name=name,
            version=version,
            manager="snap",
            source="local" if local else "repo",
            channel="" if tracking in {"-", ""} else tracking.rstrip("…").rstrip("/"),
            classic="classic" in note_set,
        ))
    return packages


def parse_flatpak_list(output: str) -> list[PackageInfo]:
    packages = []
    for line in output.splitlines():
        parts = line.split("\t")
        if not parts or not parts[0].strip():
            continue
        application = parts[0].strip()
        origin = parts[1].strip() if len(parts) > 1 else ""
        installation = parts[2].strip() if len(parts) > 2 else "system"
        packages.append(PackageInfo(
            name=application,
            manager="flatpak",
            channel=origin,
            user=getpass.getuser() if installation == "user" else "",
        ))
    return packages


def parse_pipx_json(output: str, user: str) -> list[PackageInfo]:
    try:
        data = json.loads(output)
    except (json.JSONDecodeError, TypeError):
        return []
    packages = []
    for name, venv in sorted((data.get("venvs") or {}).items()):
        main = (venv.get("metadata") or {}).get("main_package") or {}
        spec = main.get("package_or_url") or main.get("package") or name
        local = os.sep in spec or spec.startswith(".")
        packages.append(PackageInfo(
            name=spec if not local else name,
            version=main.get("package_version", ""),
            manager="pipx",
            user=user,
            source="local" if local else "repo",
        ))
    return packages


def parse_npm_global(output: str) -> list[PackageInfo]:
    try:
        data = json.loads(output)
    except (json.JSONDecodeError, TypeError):
        return []
    packages = []
    for name, details in sorted((data.get("dependencies") or {}).items()):
        if name in _NPM_SKIP:
            continue
        resolved = str((details or {}).get("resolved", ""))
        packages.append(PackageInfo(
            name=name,
            version=str((details or {}).get("version", "")),
            manager="npm",
            source="local" if resolved.startswith("file:") else "repo",
        ))
    return packages


def parse_mas_list(output: str) -> list[PackageInfo]:
    packages = []
    for line in output.splitlines():
        match = re.match(r"^\s*(\d+)\s+(.+?)\s+\(([^)]*)\)\s*$", line)
        if match:
            packages.append(PackageInfo(name=match.group(1), version=match.group(3), manager="mas", note=match.group(2)))
    return packages


def parse_winget_export(data: dict) -> list[PackageInfo]:
    packages = []
    for source in data.get("Sources") or []:
        source_name = ((source.get("SourceDetails") or {}).get("Name")) or "winget"
        for package in source.get("Packages") or []:
            identifier = package.get("PackageIdentifier")
            if identifier:
                packages.append(PackageInfo(name=identifier, manager="winget", channel=source_name))
    return packages


def parse_choco_list(output: str) -> list[PackageInfo]:
    packages = []
    for line in output.splitlines():
        if "|" not in line:
            continue
        name, version = line.split("|", 1)
        name = name.strip()
        if name and name.lower() not in {"chocolatey"}:
            packages.append(PackageInfo(name=name, version=version.strip(), manager="chocolatey"))
    return packages


class PackageScanner(BaseScanner):
    def scan(self) -> list[PackageInfo]:
        os_name = detect_os()
        if os_name == "macos":
            packages = self._scan_macos()
        elif os_name == "windows":
            packages = self._scan_windows()
        else:
            packages = self._scan_linux()
        packages.extend(self._scan_language_managers())
        return sorted(packages, key=lambda p: (p.manager, p.name.lower()))

    # ── Linux ─────────────────────────────────────────────────────────────

    def _scan_linux(self) -> list[PackageInfo]:
        manager = linux_package_manager()
        if manager == "apt":
            packages = self._scan_apt()
        elif manager == "dnf":
            packages = self._scan_dnf()
        elif manager == "pacman":
            packages = self._scan_pacman()
        else:
            packages = []
        packages.extend(self._scan_snap())
        packages.extend(self._scan_flatpak())
        return packages

    def _scan_apt(self) -> list[PackageInfo]:
        names: list[str] = []
        if has_command("apt-mark"):
            names = [line.strip() for line in self._run(["apt-mark", "showmanual"], timeout=120).splitlines() if line.strip()]

        versions = self._dpkg_versions(names) if names else self._dpkg_all_versions()
        if not names:
            names = sorted(versions)

        local = set()
        # Without downloaded package lists every package looks "local"; only trust the
        # flag when apt has index files (they are often deleted in container images).
        if has_command("apt") and glob.glob("/var/lib/apt/lists/*_Packages*"):
            local = parse_apt_list_local(self._run(["apt", "list", "--installed"], timeout=120))

        packages = []
        for name in names:
            base = name.split(":")[0]
            if is_versioned_kernel(base):
                packages.append(PackageInfo(
                    name=name,
                    version=versions.get(name, ""),
                    manager="apt",
                    source="local",
                    note="versioned kernel package; the target installs its own kernel",
                ))
                continue
            packages.append(PackageInfo(
                name=name,
                version=versions.get(name, ""),
                manager="apt",
                source="local" if base in local else "repo",
                note="installed from a local .deb or a removed repository" if base in local else "",
            ))
        return packages

    def _dpkg_versions(self, names: list[str]) -> dict[str, str]:
        if not names or not has_command("dpkg-query"):
            return {}
        output = self._run(["dpkg-query", "-W", "-f=${Package}\t${Version}\n", *names], timeout=120)
        return self._tab_pairs(output)

    def _dpkg_all_versions(self) -> dict[str, str]:
        if not has_command("dpkg-query"):
            return {}
        return self._tab_pairs(self._run(["dpkg-query", "-W", "-f=${Package}\t${Version}\n"], timeout=120))

    def _tab_pairs(self, output: str) -> dict[str, str]:
        pairs = {}
        for line in output.splitlines():
            parts = line.split("\t", 1)
            if len(parts) == 2 and parts[0].strip():
                pairs[parts[0].strip()] = parts[1].strip()
        return pairs

    def _scan_dnf(self) -> list[PackageInfo]:
        tool = "dnf" if has_command("dnf") else "yum"
        output = self._run([tool, "repoquery", "--userinstalled", "--qf", "%{name}\n"], timeout=180)
        names = sorted({line.strip() for line in output.splitlines() if line.strip()} - _RPM_PSEUDO)
        if not names and has_command("rpm"):
            names = sorted({line.strip() for line in self._run(["rpm", "-qa", "--qf", "%{NAME}\n"]).splitlines() if line.strip()} - _RPM_PSEUDO)
        versions = {}
        if names and has_command("rpm"):
            versions = self._tab_pairs(self._run(["rpm", "-q", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\n", *names], timeout=120))
        return [PackageInfo(name=name, version=versions.get(name, ""), manager="dnf") for name in names]

    def _scan_pacman(self) -> list[PackageInfo]:
        explicit: dict[str, str] = {}
        for line in self._run(["pacman", "-Qe"]).splitlines():
            parts = line.split()
            if len(parts) >= 2:
                explicit[parts[0]] = parts[1]
        foreign = {line.split()[0] for line in self._run(["pacman", "-Qm"]).splitlines() if line.split()}
        return [
            PackageInfo(
                name=name,
                version=version,
                manager="pacman",
                source="local" if name in foreign else "repo",
                note="foreign/AUR package; rebuild it with your AUR helper" if name in foreign else "",
            )
            for name, version in sorted(explicit.items())
        ]

    def _scan_snap(self) -> list[PackageInfo]:
        if not has_command("snap"):
            return []
        return parse_snap_list(self._run(["snap", "list"]))

    def _scan_flatpak(self) -> list[PackageInfo]:
        if not has_command("flatpak"):
            return []
        return parse_flatpak_list(self._run(["flatpak", "list", "--app", "--columns=application,origin,installation"]))

    def _scan_language_managers(self) -> list[PackageInfo]:
        packages: list[PackageInfo] = []
        if has_command("pipx"):
            packages.extend(parse_pipx_json(self._run(["pipx", "list", "--json"], timeout=60), getpass.getuser()))
        if has_command("npm"):
            packages.extend(parse_npm_global(self._run(["npm", "ls", "-g", "--depth=0", "--json"], timeout=60)))
        return packages

    # ── macOS (Homebrew, Mac App Store) ───────────────────────────────────

    def _scan_macos(self) -> list[PackageInfo]:
        packages: list[PackageInfo] = []
        if has_command("brew"):
            for name in self._run(["brew", "list", "--installed-on-request", "--formula"]).splitlines():
                if name.strip():
                    packages.append(PackageInfo(name=name.strip(), manager="homebrew"))
            for name in self._run(["brew", "list", "--cask"]).splitlines():
                if name.strip():
                    packages.append(PackageInfo(name=name.strip(), manager="homebrew_cask"))
        if has_command("mas"):
            packages.extend(parse_mas_list(self._run(["mas", "list"])))
        return packages

    # ── Windows ───────────────────────────────────────────────────────────

    def _scan_windows(self) -> list[PackageInfo]:
        packages: list[PackageInfo] = []
        packages.extend(self._scan_winget())
        packages.extend(self._scan_chocolatey())
        packages.extend(self._scan_windows_registry())
        return packages

    def _scan_winget(self) -> list[PackageInfo]:
        if not has_command("winget"):
            return []
        fd, path = tempfile.mkstemp(suffix=".json", prefix="replibook-winget-")
        os.close(fd)
        try:
            self._run(["winget", "export", "-o", path, "--accept-source-agreements"], timeout=180)
            try:
                with open(path, encoding="utf-8-sig") as handle:
                    data = json.load(handle)
            except (OSError, json.JSONDecodeError):
                return []
            return parse_winget_export(data)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def _scan_chocolatey(self) -> list[PackageInfo]:
        if not has_command("choco"):
            return []
        version = self._run(["choco", "--version"])
        if version.startswith(("0.", "1.")):
            output = self._run(["choco", "list", "--local-only", "-r"], timeout=120)
        else:
            output = self._run(["choco", "list", "-r"], timeout=120)
        return parse_choco_list(output)

    def _scan_windows_registry(self) -> list[PackageInfo]:
        if not has_command("powershell"):
            return []

        script = r"""
$paths = @(
  'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
  'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
  'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
)
Get-ItemProperty $paths -ErrorAction SilentlyContinue |
  Where-Object { $_.DisplayName -and -not $_.SystemComponent } |
  Select-Object DisplayName, DisplayVersion |
  Sort-Object DisplayName -Unique |
  ConvertTo-Json -Depth 3
"""
        items = self._json_list(self._powershell(script))
        return [
            PackageInfo(
                name=str(item.get("DisplayName", "")).strip(),
                version=str(item.get("DisplayVersion", "") or "").strip(),
                manager="windows_registry",
                source="local",
            )
            for item in items
            if str(item.get("DisplayName", "")).strip()
        ]
