"""Convert scan results to and from snapshot JSON (standard library only)."""
from __future__ import annotations

import json
import os
import platform
import socket
from dataclasses import asdict, fields, is_dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from replibook.models.scan_result import (
    ComposeDeployment,
    ContainerInfo,
    FileInfo,
    GroupInfo,
    NetworkInterfaceInfo,
    PackageInfo,
    RepositoryInfo,
    ScheduledTaskInfo,
    ServiceInfo,
    SystemConfigInfo,
    UserInfo,
)

SNAPSHOT_FORMAT = 2
META_KEY = "_meta"

SECTION_TYPES: dict[str, type] = {
    "system": SystemConfigInfo,
    "packages": PackageInfo,
    "repositories": RepositoryInfo,
    "services": ServiceInfo,
    "config_files": FileInfo,
    "users": UserInfo,
    "groups": GroupInfo,
    "scheduled_tasks": ScheduledTaskInfo,
    "docker": ContainerInfo,
    "deployments": ComposeDeployment,
    "network": NetworkInterfaceInfo,
}

# Nested dataclass lists that need to be restored as well.
_NESTED_FILE_LISTS = {RepositoryInfo: "files", ComposeDeployment: "files"}


def to_serializable(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {key: to_serializable(item) for key, item in asdict(value).items()}
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): to_serializable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_serializable(item) for item in value]
    return value


def _from_dict(cls: type, data: Any) -> Any:
    if is_dataclass(data) or not isinstance(data, dict):
        return data
    known = {f.name for f in fields(cls)}
    kwargs = {key: value for key, value in data.items() if key in known}
    nested = _NESTED_FILE_LISTS.get(cls)
    if nested and isinstance(kwargs.get(nested), list):
        kwargs[nested] = [_from_dict(FileInfo, item) for item in kwargs[nested]]
    return cls(**kwargs)


def section_from_dicts(section: str, items: Any) -> Any:
    cls = SECTION_TYPES.get(section)
    if cls is None or not isinstance(items, list):
        return items
    return [_from_dict(cls, item) for item in items]


def scan_results_from_snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """Restore dataclass objects from snapshot JSON. Unknown sections are kept as-is."""
    results: dict[str, Any] = {}
    for key, value in data.items():
        if key == META_KEY:
            results[key] = value
        else:
            results[key] = section_from_dicts(key, value)
    return results


def build_meta(scan_results: dict[str, Any], host_os: str, modules: list[str], include_secrets: bool) -> dict[str, Any]:
    from replibook.version import __version__

    system = next(iter(scan_results.get("system") or []), None)
    hostname = getattr(system, "hostname", "") or socket.gethostname()
    meta: dict[str, Any] = {
        "format": SNAPSHOT_FORMAT,
        "replibook_version": __version__,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "hostname": hostname,
        "host_os": host_os,
        "architecture": platform.machine(),
        "modules": list(modules),
        "include_secrets": include_secrets,
    }
    if system is not None:
        meta["system"] = to_serializable(system)
    return meta


def get_meta(scan_results: dict[str, Any]) -> dict[str, Any]:
    meta = scan_results.get(META_KEY)
    return meta if isinstance(meta, dict) else {}


def save_snapshot(scan_results: dict[str, Any], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(to_serializable(scan_results), indent=2, sort_keys=True)
    # Snapshots can contain environment values, file contents and password hashes.
    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(payload)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target


def load_snapshot(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
