"""Capture configuration files that a package reinstall would not recreate.

Linux:
  * package config files that were changed after installation (dpkg conffiles,
    rpm %config files, pacman backup files)
  * local systemd units and drop-ins in /etc/systemd/system
  * well-known configuration locations that are not owned by any package
    (sudoers.d, nginx/apache sites, sysctl.d, logrotate.d, cron scripts, ...)
macOS:
  * third-party LaunchAgents / LaunchDaemons
All platforms:
  * paths passed with --include-path
"""
from __future__ import annotations

import glob
import os
from pathlib import Path

from replibook.models.scan_result import FileInfo
from replibook.scanner.base import BaseScanner
from replibook.utils import detect_os, has_command, linux_package_manager
from replibook.utils.files import (
    DEFAULT_MAX_INCLUDE_FILE_SIZE,
    CaptureBudget,
    capture_file,
    capture_tree,
    file_md5,
)
from replibook.utils.pkgowner import package_owners

# Well-known locations whose unowned files are configuration written by an admin
# or an installer script. Package-owned files below these paths are covered by
# the "modified package config" detection instead.
WELL_KNOWN_GLOBS = (
    "/etc/sudoers.d/*",
    "/etc/ssh/sshd_config.d/*",
    "/etc/ssh/ssh_config.d/*",
    "/etc/nginx/nginx.conf",
    "/etc/nginx/sites-available/*",
    "/etc/nginx/sites-enabled/*",
    "/etc/nginx/conf.d/*",
    "/etc/nginx/snippets/*",
    "/etc/apache2/sites-available/*",
    "/etc/apache2/sites-enabled/*",
    "/etc/apache2/conf-available/*",
    "/etc/apache2/conf-enabled/*",
    "/etc/apache2/mods-enabled/*",
    "/etc/httpd/conf.d/*",
    "/etc/caddy/Caddyfile",
    "/etc/haproxy/haproxy.cfg",
    "/etc/logrotate.d/*",
    "/etc/sysctl.conf",
    "/etc/sysctl.d/*",
    "/etc/modules-load.d/*",
    "/etc/modprobe.d/*",
    "/etc/security/limits.d/*",
    "/etc/profile.d/*",
    "/etc/environment",
    "/etc/apt/apt.conf.d/*",
    "/etc/docker/daemon.json",
    "/etc/containerd/config.toml",
    "/etc/systemd/journald.conf.d/*",
    "/etc/systemd/logind.conf.d/*",
    "/etc/systemd/timesyncd.conf.d/*",
    "/etc/fail2ban/jail.local",
    "/etc/fail2ban/jail.d/*",
    "/etc/fail2ban/filter.d/*.local",
    "/etc/postfix/main.cf",
    "/etc/postfix/master.cf",
    "/etc/mysql/conf.d/*",
    "/etc/mysql/mysql.conf.d/*",
    "/etc/mysql/mariadb.conf.d/*",
    "/etc/postgresql/*/main/postgresql.conf",
    "/etc/postgresql/*/main/pg_hba.conf",
    "/etc/postgresql/*/main/conf.d/*",
    "/etc/php/*/fpm/pool.d/*",
    "/etc/php/*/*/conf.d/*",
    "/etc/redis/*.conf",
    "/etc/samba/smb.conf",
    "/etc/exports",
    "/etc/exports.d/*",
    "/etc/chrony/chrony.conf",
    "/etc/chrony.conf",
    "/etc/ntp.conf",
    "/etc/rsyslog.d/*",
    "/etc/motd",
    "/etc/issue.net",
    "/etc/cron.hourly/*",
    "/etc/cron.daily/*",
    "/etc/cron.weekly/*",
    "/etc/cron.monthly/*",
    "/etc/ufw/user.rules",
    "/etc/ufw/user6.rules",
    "/etc/nftables.conf",
    "/etc/iptables/rules.v4",
    "/etc/iptables/rules.v6",
    "/etc/firewalld/zones/*",
    "/etc/netplan/*.yaml",
    "/etc/network/interfaces",
    "/etc/network/interfaces.d/*",
    "/etc/systemd/network/*",
    "/etc/NetworkManager/system-connections/*",
    "/etc/hosts",
    "/etc/wireguard/*.conf",
)

# Classification by path prefix. Order matters: first match wins.
KIND_PREFIXES = (
    ("/etc/systemd/system/", "unit"),
    ("/etc/cron.hourly/", "cron"),
    ("/etc/cron.daily/", "cron"),
    ("/etc/cron.weekly/", "cron"),
    ("/etc/cron.monthly/", "cron"),
    ("/etc/cron.d/", "cron"),
    ("/etc/crontab", "cron"),
    ("/etc/ufw/", "firewall"),
    ("/etc/nftables.conf", "firewall"),
    ("/etc/iptables/", "firewall"),
    ("/etc/firewalld/", "firewall"),
    ("/etc/netplan/", "network"),
    ("/etc/network/", "network"),
    ("/etc/systemd/network/", "network"),
    ("/etc/NetworkManager/", "network"),
    ("/etc/systemd/resolved.conf", "network"),
    ("/etc/hosts", "network"),
    ("/etc/wireguard/", "network"),
)

# Repositories are captured by the repositories scanner; files below are skipped here.
SKIP_PREFIXES = (
    "/etc/apt/sources.list",
    "/etc/apt/trusted.gpg",
    "/etc/apt/keyrings/",
    "/etc/yum.repos.d/",
    "/etc/pki/rpm-gpg/",
    "/etc/ssh/ssh_host_",
    "/etc/ssl/certs/",
    "/etc/alternatives/",
    "/etc/systemd/system/multi-user.target.wants/",
)

UNIT_SUFFIXES = (".service", ".timer", ".socket", ".path", ".mount", ".automount", ".target", ".slice")

_INCLUDE_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".cache", ".venv", "venv"}


def classify(path: str, default: str = "config") -> str:
    for prefix, kind in KIND_PREFIXES:
        if path.startswith(prefix):
            return kind
    return default


def should_skip(path: str) -> bool:
    if path.endswith((".dpkg-old", ".dpkg-dist", ".dpkg-new", ".rpmnew", ".rpmsave", ".pacnew", ".pacsave", "~", ".bak", ".swp")):
        return True
    if os.path.basename(path) in {".placeholder", "README", "README.md"}:
        return True
    return path.startswith(SKIP_PREFIXES)


def parse_dpkg_conffiles(output: str) -> list[tuple[str, str, str]]:
    """Parse dpkg-query Conffiles output into (package, path, md5) tuples."""
    entries = []
    package = ""
    for line in output.splitlines():
        if not line.strip():
            continue
        if not line.startswith(" "):
            package = line.split("\t", 1)[0].strip().split(":")[0]
            rest = line.split("\t", 1)[1] if "\t" in line else ""
            if rest.strip():
                parts = rest.split()
                if len(parts) >= 2 and parts[0].startswith("/"):
                    entries.append((package, parts[0], parts[1]))
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith("/") and "obsolete" not in parts[2:]:
            entries.append((package, parts[0], parts[1]))
    return entries


def parse_rpm_verify(output: str) -> list[str]:
    """Return config files reported as changed by `rpm -Va` (digest/size flag set)."""
    paths = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[1] == "c" and parts[2].startswith("/"):
            flags = parts[0]
            if "5" in flags or "S" in flags:
                paths.append(parts[2])
    return paths


def parse_pacman_modified(output: str) -> list[tuple[str, str]]:
    entries = []
    package = ""
    for line in output.splitlines():
        if line.startswith("Name") and ":" in line:
            package = line.split(":", 1)[1].strip()
        elif line.startswith("MODIFIED"):
            path = line.split(None, 1)[1].strip() if len(line.split(None, 1)) > 1 else ""
            if path.startswith("/"):
                entries.append((package, path))
    return entries


class ConfigFileScanner(BaseScanner):
    def scan(self) -> list[FileInfo]:
        os_name = detect_os()
        budget = CaptureBudget()
        files: dict[str, FileInfo] = {}

        if os_name == "linux":
            self._scan_linux(files, budget)
        elif os_name == "macos":
            self._scan_launchd(files, budget)

        for include in self.options.include_paths:
            for info in capture_tree(
                os.path.expanduser(include),
                kind="include",
                include_secrets=self.options.include_secrets,
                max_size=DEFAULT_MAX_INCLUDE_FILE_SIZE,
                budget=budget,
                skip_dirs=_INCLUDE_SKIP_DIRS,
            ):
                files.setdefault(info.path, info)

        # Regular files before symlinks so that link targets exist first.
        return sorted(files.values(), key=lambda f: (bool(f.link_target), f.path))

    # ── Linux ─────────────────────────────────────────────────────────────

    def _scan_linux(self, files: dict[str, FileInfo], budget: CaptureBudget) -> None:
        manager = linux_package_manager()

        for package, path in self._modified_package_configs(manager):
            if should_skip(path) or path in files:
                continue
            info = self._capture(path, classify(path), budget, package=package)
            if info:
                files[path] = info

        candidates = sorted(set(self._unit_files()) | set(self._well_known_files()))
        candidates = [path for path in candidates if path not in files and not should_skip(path)]
        owners = package_owners(candidates, manager)
        for path in candidates:
            if path in owners:
                continue  # unchanged package files are reinstalled by the package
            default = "unit" if path.startswith("/etc/systemd/system/") else "config"
            info = self._capture(path, classify(path, default), budget)
            if info:
                files[path] = info

    def _capture(self, path: str, kind: str, budget: CaptureBudget, package: str = "") -> FileInfo | None:
        return capture_file(
            path,
            kind=kind,
            include_secrets=self.options.include_secrets,
            budget=budget,
            package=package,
        )

    def _modified_package_configs(self, manager: str) -> list[tuple[str, str]]:
        if manager == "apt" and has_command("dpkg-query"):
            output = self._run(["dpkg-query", "-W", "-f=${Package}\t${Conffiles}\n"], timeout=120)
            modified = []
            for package, path, md5 in parse_dpkg_conffiles(output):
                if md5 in {"newconffile", ""} or not os.path.isfile(path):
                    continue
                current = file_md5(path)
                if current and current != md5:
                    modified.append((package, path))
            return modified
        if manager == "dnf" and has_command("rpm"):
            paths = parse_rpm_verify(self._run(["rpm", "-Va", "--nomtime", "--nodeps", "--noscripts"], timeout=900))
            owners = package_owners(paths, manager)
            return [(owners.get(path, ""), path) for path in paths]
        if manager == "pacman" and has_command("pacman"):
            return parse_pacman_modified(self._run(["pacman", "-Qii"], timeout=300))
        return []

    def _unit_files(self) -> list[str]:
        base = Path("/etc/systemd/system")
        if not base.is_dir():
            return []
        paths = []
        for item in base.iterdir():
            if item.is_symlink():
                continue  # enablement symlinks are recreated by `systemctl enable`
            if item.is_file() and item.name.endswith(UNIT_SUFFIXES):
                paths.append(str(item))
            elif item.is_dir() and item.name.endswith(".d"):
                for dropin in item.glob("*.conf"):
                    if dropin.is_file() and not dropin.is_symlink():
                        paths.append(str(dropin))
        return paths

    def _well_known_files(self) -> list[str]:
        paths = []
        for pattern in WELL_KNOWN_GLOBS:
            for match in glob.glob(pattern):
                if os.path.isfile(match) or os.path.islink(match):
                    paths.append(match)
        return paths

    # ── macOS ─────────────────────────────────────────────────────────────

    def _scan_launchd(self, files: dict[str, FileInfo], budget: CaptureBudget) -> None:
        for directory in (
            Path.home() / "Library" / "LaunchAgents",
            Path("/Library/LaunchAgents"),
            Path("/Library/LaunchDaemons"),
        ):
            if not directory.is_dir():
                continue
            for item in sorted(directory.glob("*.plist")):
                if item.name.startswith("com.apple."):
                    continue
                info = self._capture(str(item), "launchd", budget)
                if info:
                    files[info.path] = info
