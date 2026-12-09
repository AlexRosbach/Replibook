from __future__ import annotations

import json
import os

from replibook.models.scan_result import ComposeDeployment
from replibook.scanner.base import BaseScanner
from replibook.utils import detect_os, has_command
from replibook.utils.files import CaptureBudget, capture_file

_LINUX_ROOTS = ["/opt", "/srv", "/home", "/root", "/docker", "/var/lib"]
_MACOS_ROOTS = ["/Users", "/opt", "/usr/local"]
_WINDOWS_ROOTS = ["C:\\Docker", "C:\\Projects", os.path.expanduser("~")]
_COMPOSE_NAMES = {"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml",
                  "docker-compose.override.yml", "docker-compose.override.yaml",
                  "compose.override.yml", "compose.override.yaml"}
_SKIP_DIRS = {
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__",
    ".cache", "target", "build", "dist", ".tox", ".pytest_cache",
    ".mypy_cache", "Library", ".Trash",
}
# Directories inside a compose project that usually hold runtime data, not configuration.
_DATA_DIRS = {
    "data", "db", "database", "volumes", "mysql", "mariadb", "postgres", "postgresql", "pgdata",
    "redis", "redis-data", "mongo", "mongodb", "logs", "log", "backups", "backup", "uploads",
    "cache", "tmp", ".git", "node_modules", "__pycache__", "certs-data", "letsencrypt",
}
_PROJECT_MAX_FILE = 2 * 1024 * 1024
_PROJECT_MAX_TOTAL = 25 * 1024 * 1024
_PROJECT_MAX_FILES = 500


def parse_compose_ls(output: str) -> dict[str, str]:
    """Return {project_name: working_dir} from `docker compose ls --all --format json`."""
    try:
        data = json.loads(output or "[]")
    except json.JSONDecodeError:
        return {}
    projects = {}
    for item in data if isinstance(data, list) else []:
        config_files = str(item.get("ConfigFiles", "")).split(",")[0].strip()
        if item.get("Name") and config_files:
            projects[item["Name"]] = os.path.dirname(config_files)
    return projects


class DeploymentScanner(BaseScanner):
    def scan(self) -> list[ComposeDeployment]:
        directories: dict[str, str] = {}
        for name, directory in self._running_projects().items():
            if os.path.isdir(directory):
                directories[directory] = name
        for directory in self._walk_roots():
            directories.setdefault(directory, os.path.basename(directory))

        deployments = []
        for directory, name in sorted(directories.items()):
            deployment = ComposeDeployment(directory=directory, name=name)
            if self.options.capture_compose_files:
                deployment.files = self._capture_project(directory)
            deployments.append(deployment)
        return deployments

    def _running_projects(self) -> dict[str, str]:
        if not has_command("docker"):
            return {}
        return parse_compose_ls(self._run(["docker", "compose", "ls", "--all", "--format", "json"]))

    def _walk_roots(self) -> list[str]:
        os_name = detect_os()
        if os_name == "macos":
            roots = _MACOS_ROOTS
        elif os_name == "windows":
            roots = _WINDOWS_ROOTS
        else:
            roots = _LINUX_ROOTS
        found: list[str] = []
        for root in roots:
            if not os.path.isdir(root):
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
                if dirpath.startswith("/var/lib/docker"):
                    dirnames[:] = []
                    continue
                if _COMPOSE_NAMES & set(filenames):
                    found.append(dirpath)
        return found

    def _capture_project(self, directory: str) -> list:
        budget = CaptureBudget(_PROJECT_MAX_TOTAL)
        files = []
        for dirpath, dirnames, filenames in os.walk(directory):
            dirnames[:] = sorted(d for d in dirnames if d.lower() not in _DATA_DIRS)
            for filename in sorted(filenames):
                if len(files) >= _PROJECT_MAX_FILES:
                    return files
                info = capture_file(
                    os.path.join(dirpath, filename),
                    kind="compose",
                    include_secrets=self.options.include_secrets,
                    max_size=_PROJECT_MAX_FILE,
                    budget=budget,
                )
                if info:
                    files.append(info)
        return files
