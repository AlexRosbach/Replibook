"""Find which package owns a file (dpkg, rpm, pacman). Standard library only."""
from __future__ import annotations

import subprocess

from replibook.utils.os_detect import has_command


def _run(cmd: list[str], timeout: int = 120) -> str:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return ""
    return result.stdout


def _usrmerge_variants(path: str) -> list[str]:
    variants = [path]
    for short, long in (("/lib/", "/usr/lib/"), ("/bin/", "/usr/bin/"), ("/sbin/", "/usr/sbin/")):
        if path.startswith(long):
            variants.append(short + path[len(long):])
        elif path.startswith(short):
            variants.append(long + path[len(short):])
    return variants


def parse_dpkg_search(output: str) -> dict[str, str]:
    owners: dict[str, str] = {}
    for line in output.splitlines():
        if ": " not in line or line.startswith("diversion "):
            continue
        packages, path = line.split(": ", 1)
        package = packages.split(",")[0].strip().split(":")[0]
        owners[path.strip()] = package
    return owners


def parse_rpm_qf(paths: list[str], output: str) -> dict[str, str]:
    owners: dict[str, str] = {}
    lines = output.splitlines()
    for path, line in zip(paths, lines):
        line = line.strip()
        if not line or "not owned" in line or "No such file" in line:
            continue
        owners[path] = line
    return owners


def parse_pacman_qo(output: str) -> dict[str, str]:
    owners: dict[str, str] = {}
    for line in output.splitlines():
        # "/etc/pacman.conf is owned by pacman 6.0.2-9"
        if " is owned by " not in line:
            continue
        path, rest = line.split(" is owned by ", 1)
        owners[path.strip()] = rest.split()[0]
    return owners


def package_owners(paths: list[str], manager: str) -> dict[str, str]:
    """Return {path: package} for every path owned by a package."""
    if not paths:
        return {}
    owners: dict[str, str] = {}
    chunk = 200
    if manager == "apt" and has_command("dpkg"):
        expanded: dict[str, str] = {}
        for path in paths:
            for variant in _usrmerge_variants(path):
                expanded[variant] = path
        variants = list(expanded)
        for start in range(0, len(variants), chunk):
            found = parse_dpkg_search(_run(["dpkg", "-S", *variants[start:start + chunk]]))
            for variant, package in found.items():
                if variant in expanded:
                    owners[expanded[variant]] = package
        return owners
    if manager == "dnf" and has_command("rpm"):
        for start in range(0, len(paths), chunk):
            part = paths[start:start + chunk]
            owners.update(parse_rpm_qf(part, _run(["rpm", "-qf", "--qf", "%{NAME}\\n", *part])))
        return owners
    if manager == "pacman" and has_command("pacman"):
        for start in range(0, len(paths), chunk):
            owners.update(parse_pacman_qo(_run(["pacman", "-Qo", *paths[start:start + chunk]])))
        return owners
    return owners
