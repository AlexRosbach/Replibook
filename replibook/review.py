from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

# Re-exported for backwards compatibility (older code imported these from review).
from replibook.models.serialization import (  # noqa: F401
    META_KEY,
    load_snapshot,
    save_snapshot,
    to_serializable,
)

SECTION_LABELS = {
    "system": "System Configuration",
    "repositories": "Package Repositories",
    "packages": "Packages / Programs",
    "config_files": "Configuration Files",
    "users": "Users",
    "groups": "Groups",
    "services": "Services",
    "scheduled_tasks": "Scheduled Tasks",
    "docker": "Docker Containers",
    "deployments": "Docker Compose Deployments",
    "network": "Network Configuration",
}

SECTION_SAFETY = {
    "system": ("medium", "Hostname/timezone changes may affect users or require a reboot."),
    "repositories": ("medium", "Third-party repositories must match the target distribution release."),
    "packages": ("high", "Package/program inventory is usually safe, but installers still need review."),
    "config_files": ("review", "Configuration files overwrite the target's files; review them before applying."),
    "users": ("review", "User accounts and SSH keys grant access to the target host."),
    "groups": ("medium", "Group memberships can grant admin rights (sudo, wheel, docker)."),
    "services": ("medium", "Service enable/start changes can affect availability."),
    "scheduled_tasks": ("review", "Scheduled tasks may contain user context, paths or credentials."),
    "docker": ("review", "Docker environment variables are moved to the secrets file and must be reviewed before sharing."),
    "deployments": ("review", "Compose projects are copied, but volumes and data need a separate backup plan."),
    "network": ("danger", "Network changes can break remote access and are disabled by default."),
}

# Generated sections that can be excluded with --exclude-sections.
EXCLUDABLE_SECTIONS = tuple(SECTION_LABELS)


def section_count(scan_results: dict[str, Any], section: str) -> int:
    value = scan_results.get(section, [])
    return len(value) if isinstance(value, list) else 0


def summarize_scan(scan_results: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for section, label in SECTION_LABELS.items():
        if section not in scan_results:
            continue
        safety, reason = SECTION_SAFETY[section]
        rows.append({
            "key": section,
            "label": label,
            "count": section_count(scan_results, section),
            "safety": safety,
            "reason": reason,
        })
    return rows


def _attr(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def not_reproducible(scan_results: dict[str, Any]) -> list[str]:
    """Items the generated playbook cannot recreate automatically."""
    items: list[str] = []
    for package in scan_results.get("packages") or []:
        if _attr(package, "source") == "local" and _attr(package, "manager") != "windows_registry":
            note = _attr(package, "note") or "installed from a local file or unknown source"
            items.append(f"Package {_attr(package, 'name')} ({_attr(package, 'manager')}): {note}")
    files = list(scan_results.get("config_files") or [])
    for deployment in scan_results.get("deployments") or []:
        files.extend(_attr(deployment, "files") or [])
    for repo in scan_results.get("repositories") or []:
        files.extend(_attr(repo, "files") or [])
    for info in files:
        reason = _attr(info, "skipped_reason")
        if reason:
            items.append(f"File {_attr(info, 'path')}: {reason}")
    for container in scan_results.get("docker") or []:
        if _attr(container, "local_image"):
            items.append(
                f"Container {_attr(container, 'name')}: image {_attr(container, 'image')} was built locally "
                "and is not in a registry; build or push it first (task is gated by replibook_apply_local_images)"
            )
    meta = scan_results.get(META_KEY) or {}
    for module, error in (meta.get("errors") or {}).items():
        items.append(f"Scanner {module} failed: {error}")
    return items


def backup_hints(scan_results: dict[str, Any]) -> list[str]:
    hints: list[str] = []
    if scan_results.get("docker"):
        hints.append("Docker containers were found. Back up named volumes, bind-mounted directories, uploads and databases separately before applying the generated playbook.")
    if scan_results.get("deployments"):
        hints.append("Docker Compose deployments were found. Replibook copies compose files and small configuration files, but not data directories, volumes or databases.")
    if scan_results.get("network"):
        hints.append("Network configuration was found. Test from console access or out-of-band access before enabling generated network tasks.")
    if scan_results.get("scheduled_tasks"):
        hints.append("Scheduled tasks were found. Review users, paths, shell environment and external dependencies before enabling recreation tasks.")
    if scan_results.get("users"):
        hints.append("User accounts were found. Home directory contents are not copied; use --include-path for dotfiles or application folders you need.")
    services = scan_results.get("services") or []
    if any(str(_attr(s, "name", "")).startswith(("postgresql", "mysql", "mariadb", "mongod", "redis")) for s in services):
        hints.append("Database services were found. Replibook recreates the configuration only; dump and restore the databases separately.")
    return hints


def build_review_report(scan_results: dict[str, Any]) -> dict[str, Any]:
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": {key: value for key, value in (scan_results.get(META_KEY) or {}).items() if key != "system"},
        "sections": summarize_scan(scan_results),
        "backup_hints": backup_hints(scan_results),
        "not_reproducible": not_reproducible(scan_results),
    }


def filter_scan_results(scan_results: dict[str, Any], excluded_sections: set[str]) -> dict[str, Any]:
    excluded = set(excluded_sections)
    if "users" in excluded:
        excluded.add("groups")
    return {key: value for key, value in scan_results.items() if key not in excluded}


def write_review_report(scan_results: dict[str, Any], output_dir: str | Path, filename: str = "replibook-review.json") -> Path:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / filename
    report_path.write_text(json.dumps(build_review_report(scan_results), indent=2, sort_keys=True), encoding="utf-8")
    return report_path


def _identity(item: Any) -> str:
    if not isinstance(item, dict):
        return json.dumps(item, sort_keys=True)
    for key in ("name", "path", "directory", "hostname", "source"):
        if item.get(key):
            return str(item[key])
    return json.dumps(item, sort_keys=True)


def diff_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for section in sorted(set(before) | set(after)):
        if section == META_KEY:
            continue
        before_items = before.get(section, [])
        after_items = after.get(section, [])
        if not isinstance(before_items, list) or not isinstance(after_items, list):
            continue
        before_map = {_identity(item): item for item in before_items}
        after_map = {_identity(item): item for item in after_items}
        added = sorted(set(after_map) - set(before_map))
        removed = sorted(set(before_map) - set(after_map))
        changed = sorted(key for key in set(before_map) & set(after_map) if before_map[key] != after_map[key])
        if added or removed or changed:
            result[section] = {"added": added, "removed": removed, "changed": changed}
    return result
