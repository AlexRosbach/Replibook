from __future__ import annotations

import json
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ScanOptions:
    """Options shared by all scanners."""

    include_secrets: bool = False
    include_paths: list[str] = field(default_factory=list)
    # Capture compose project directories (compose files, .env, small config files).
    capture_compose_files: bool = True


class BaseScanner(ABC):
    def __init__(self, options: ScanOptions | None = None) -> None:
        self.options = options or ScanOptions()

    @abstractmethod
    def scan(self) -> list:
        pass

    def _run(self, cmd: list[str], timeout: int = 30) -> str:
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            return result.stdout.strip()
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            return ""

    def _json_list(self, output: str) -> list[dict]:
        if not output:
            return []
        try:
            data = json.loads(output)
        except json.JSONDecodeError:
            return []
        if isinstance(data, dict):
            return [data]
        return data if isinstance(data, list) else []

    def _powershell(self, script: str, timeout: int = 60) -> str:
        return self._run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], timeout=timeout)
