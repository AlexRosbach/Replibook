"""Compare a source snapshot with the current host after applying a playbook."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from replibook.models.serialization import META_KEY


@dataclass
class Finding:
    section: str
    item: str
    problem: str
    severity: str = "missing"  # missing | different | info


def _get(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _index(items: list | None, key: str = "name") -> dict[str, Any]:
    return {str(_get(item, key)): item for item in items or [] if _get(item, key)}


def _files(results: dict) -> list:
    files = list(results.get("config_files") or [])
    for repo in results.get("repositories") or []:
        files.extend(_get(repo, "files") or [])
    for deployment in results.get("deployments") or []:
        files.extend(_get(deployment, "files") or [])
    return files


def verify_results(source: dict, current: dict, ignore_versions: bool = True) -> list[Finding]:
    findings: list[Finding] = []

    if "system" in source:
        src = next(iter(source.get("system") or []), None)
        cur = next(iter(current.get("system") or []), None)
        if src is not None and cur is not None:
            for field in ("timezone", "locale"):
                if _get(src, field) and _get(src, field) != _get(cur, field):
                    findings.append(Finding("system", field, f"source={_get(src, field)} target={_get(cur, field)}", "different"))
            if _get(src, "hostname") != _get(cur, "hostname"):
                findings.append(Finding("system", "hostname", f"source={_get(src, 'hostname')} target={_get(cur, 'hostname')}", "info"))

    if "packages" in source:
        current_packages = {(str(_get(p, "manager")), str(_get(p, "name"))) for p in current.get("packages") or []}
        current_versions = {(str(_get(p, "manager")), str(_get(p, "name"))): _get(p, "version") for p in current.get("packages") or []}
        for package in source.get("packages") or []:
            key = (str(_get(package, "manager")), str(_get(package, "name")))
            if _get(package, "source") == "local" or key[0] == "windows_registry":
                continue
            if key not in current_packages:
                findings.append(Finding("packages", f"{key[1]} ({key[0]})", "not installed"))
            elif not ignore_versions and _get(package, "version") and current_versions.get(key) != _get(package, "version"):
                findings.append(Finding("packages", f"{key[1]} ({key[0]})", f"version {current_versions.get(key)} != {_get(package, 'version')}", "different"))

    if "repositories" in source:
        current_repos = _index(current.get("repositories"))
        for name in _index(source.get("repositories")):
            if name not in current_repos:
                findings.append(Finding("repositories", name, "repository not configured"))

    if "config_files" in source or "repositories" in source or "deployments" in source:
        current_files = _index(_files(current), "path")
        for info in _files(source):
            path = _get(info, "path")
            if _get(info, "skipped_reason"):
                continue
            target = current_files.get(path)
            if target is None:
                findings.append(Finding("config_files", path, "file missing"))
            elif _get(info, "link_target") and _get(info, "link_target") != _get(target, "link_target"):
                findings.append(Finding("config_files", path, f"symlink points to {_get(target, 'link_target')}", "different"))
            elif _get(info, "sha256") and _get(target, "sha256") and _get(info, "sha256") != _get(target, "sha256"):
                findings.append(Finding("config_files", path, "content differs", "different"))

    if "users" in source:
        current_users = _index(current.get("users"))
        for name, user in _index(source.get("users")).items():
            target = current_users.get(name)
            if target is None:
                findings.append(Finding("users", name, "user missing"))
                continue
            missing_groups = sorted(set(_get(user, "groups") or []) - set(_get(target, "groups") or []))
            if missing_groups:
                findings.append(Finding("users", name, f"not in group(s): {', '.join(missing_groups)}", "different"))
            missing_keys = set(_get(user, "authorized_keys") or []) - set(_get(target, "authorized_keys") or [])
            if missing_keys:
                findings.append(Finding("users", name, f"{len(missing_keys)} SSH key(s) missing", "different"))
    if "groups" in source:
        current_groups = _index(current.get("groups"))
        for name, group in _index(source.get("groups")).items():
            if not _get(group, "system") and name not in current_groups:
                findings.append(Finding("groups", name, "group missing"))

    if "services" in source:
        current_services = _index(current.get("services"))
        for name, svc in _index(source.get("services")).items():
            target = current_services.get(name)
            if target is None:
                if _get(svc, "enabled") or _get(svc, "state") == "started":
                    findings.append(Finding("services", name, "not enabled/running on the target"))
                continue
            if _get(svc, "enabled") and not _get(target, "enabled"):
                findings.append(Finding("services", name, f"enabled={_get(target, 'enabled')} (source: {_get(svc, 'enabled')})", "different"))
            if _get(svc, "state") and _get(target, "state") and _get(svc, "state") != _get(target, "state"):
                findings.append(Finding("services", name, f"state={_get(target, 'state')} (source: {_get(svc, 'state')})", "different"))

    if "scheduled_tasks" in source:
        def signature(task: Any) -> tuple:
            return (_get(task, "user") or "", _get(task, "schedule") or "", _get(task, "command") or "")
        current_tasks = {signature(t) for t in current.get("scheduled_tasks") or []}
        for task in source.get("scheduled_tasks") or []:
            if _get(task, "manager") == "cron" and not _get(task, "package") and signature(task) not in current_tasks:
                findings.append(Finding("scheduled_tasks", f"{_get(task, 'user') or 'root'}: {_get(task, 'schedule')} {_get(task, 'command')}", "cron job missing"))

    if "docker" in source:
        current_containers = _index(current.get("docker"))
        for name, container in _index(source.get("docker")).items():
            target = current_containers.get(name)
            if target is None:
                findings.append(Finding("docker", name, "container missing"))
            elif _get(container, "image") != _get(target, "image"):
                findings.append(Finding("docker", name, f"image {_get(target, 'image')} (source: {_get(container, 'image')})", "different"))

    if "deployments" in source:
        current_dirs = _index(current.get("deployments"), "directory")
        for directory in _index(source.get("deployments"), "directory"):
            if directory not in current_dirs:
                findings.append(Finding("deployments", directory, "Compose project missing"))

    return findings


def modules_from_snapshot(snapshot: dict) -> list[str]:
    meta = snapshot.get(META_KEY) or {}
    modules = list(meta.get("modules") or [])
    if modules:
        return modules
    keys = ["users" if key == "groups" else key for key in snapshot if key != META_KEY]
    return list(dict.fromkeys(keys))


def include_paths_from_snapshot(snapshot: dict) -> list[str]:
    """Paths captured with --include-path, so verify scans them again."""
    return sorted({
        str(_get(info, "path")) for info in snapshot.get("config_files") or []
        if _get(info, "kind") == "include" and _get(info, "path")
    })
