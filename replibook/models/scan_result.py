"""Data models produced by scanners and consumed by the playbook generator.

All models are plain dataclasses so they can be serialized to snapshot JSON and
restored again with :func:`replibook.models.serialization.section_from_dicts`.
This module only uses the standard library so it can run inside the remote
scan agent on hosts that do not have Replibook's CLI dependencies installed.
"""
from __future__ import annotations

import socket
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class PackageInfo:
    name: str
    version: str = ""
    # apt | dnf | pacman | homebrew | homebrew_cask | mas | snap | flatpak |
    # pipx | npm | winget | chocolatey | windows_registry
    manager: str = "apt"
    state: str = "present"
    # "repo" (installable from a repository), "local" (installed from a file or
    # foreign source; cannot be reinstalled automatically)
    source: str = "repo"
    channel: str = ""      # snap channel, flatpak remote
    classic: bool = False  # snap confinement
    user: str = ""         # per-user package managers (pipx)
    note: str = ""


@dataclass
class ServiceInfo:
    name: str
    enabled: bool
    state: str  # "started" | "stopped"
    manager: str = "systemd"  # "systemd" | "homebrew" | "windows"
    unit_path: str = ""
    package: str = ""
    custom: bool = False  # unit file lives in /etc/systemd/system (not from a package)


@dataclass
class ContainerInfo:
    name: str
    image: str
    ports: list = field(default_factory=list)
    volumes: list = field(default_factory=list)
    env_vars: dict = field(default_factory=dict)
    restart_policy: str = "unless-stopped"
    command: list = field(default_factory=list)
    entrypoint: list = field(default_factory=list)
    networks: list = field(default_factory=list)
    network_mode: str = ""
    user: str = ""
    privileged: bool = False
    capabilities: list = field(default_factory=list)
    devices: list = field(default_factory=list)
    compose_project: str = ""
    local_image: bool = False  # image has no registry digest (built locally)
    running: bool = True


@dataclass
class FileInfo:
    """A file captured from the source host so it can be recreated on the target."""

    path: str
    # config | unit | repo | repo_key | cron | launchd | firewall | network |
    # compose | include
    kind: str = "config"
    owner: str = "root"
    group: str = "root"
    mode: str = "0644"
    package: str = ""
    sha256: str = ""
    size: int = 0
    # Base64 encoded content. Empty when the file was skipped (see skipped_reason).
    content_b64: str = ""
    link_target: str = ""  # set for symlinks (e.g. nginx sites-enabled)
    sensitive: bool = False
    skipped_reason: str = ""
    notify: list = field(default_factory=list)  # handler names to notify on change

    @property
    def captured(self) -> bool:
        return bool(self.content_b64) or bool(self.link_target) or (self.size == 0 and not self.skipped_reason)


@dataclass
class ComposeDeployment:
    directory: str
    name: str
    files: list = field(default_factory=list)  # list[FileInfo] with kind="compose"


@dataclass
class RepositoryInfo:
    name: str
    manager: str  # apt | dnf | homebrew_tap | flatpak
    url: str = ""
    package: str = ""  # dnf: release package that ships the .repo file
    files: list = field(default_factory=list)  # list[FileInfo] (sources + keyrings)


@dataclass
class UserInfo:
    name: str
    uid: int = 0
    primary_group: str = ""
    groups: list = field(default_factory=list)
    home: str = ""
    shell: str = ""
    comment: str = ""
    authorized_keys: list = field(default_factory=list)
    password_hash: str = ""  # only captured with --include-secrets
    manager: str = "linux"  # linux | macos | windows


@dataclass
class GroupInfo:
    name: str
    gid: int = 0
    members: list = field(default_factory=list)
    system: bool = False


@dataclass
class NetworkInterfaceInfo:
    name: str
    manager: str
    addresses: list[str] = field(default_factory=list)
    gateway4: str = ""
    nameservers: list[str] = field(default_factory=list)
    connection_name: str = ""
    method: str = "manual"


@dataclass
class SystemConfigInfo:
    hostname: str = ""
    timezone: str = ""
    locale: str = ""
    distribution: str = ""      # e.g. ubuntu, debian, rocky, macos, windows
    distribution_version: str = ""
    distribution_release: str = ""  # codename, e.g. noble
    os_family: str = ""         # Ansible os_family: Debian, RedHat, Archlinux, Darwin, Windows
    architecture: str = ""


@dataclass
class ScheduledTaskInfo:
    name: str
    source: str
    schedule: str = ""
    command: str = ""
    user: str = ""
    manager: str = "cron"  # cron | cron-file | launchd | windows_task_scheduler
    package: str = ""      # set when the cron file is shipped by a package


@dataclass
class ScanResult:
    hostname: str = field(default_factory=socket.gethostname)
    timestamp: datetime = field(default_factory=datetime.now)
    host_os: str = "linux"
    packages: list = field(default_factory=list)
    services: list = field(default_factory=list)
    containers: list = field(default_factory=list)
    deployments: list = field(default_factory=list)
    network: list = field(default_factory=list)
    system: list = field(default_factory=list)
    scheduled_tasks: list = field(default_factory=list)
