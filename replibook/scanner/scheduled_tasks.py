from __future__ import annotations

import getpass
from pathlib import Path

from replibook.models.scan_result import ScheduledTaskInfo
from replibook.scanner.base import BaseScanner
from replibook.utils import detect_os, has_command, linux_package_manager
from replibook.utils.pkgowner import package_owners

USER_CRONTAB_DIRS = ("/var/spool/cron/crontabs", "/var/spool/cron")


CRON_PARTS = {"@reboot", "@hourly", "@daily", "@weekly", "@monthly", "@yearly", "@annually"}


class ScheduledTaskScanner(BaseScanner):
    def scan(self) -> list[ScheduledTaskInfo]:
        os_name = detect_os()
        if os_name == "macos":
            return self._scan_macos()
        if os_name == "windows":
            return self._scan_windows()
        return self._scan_linux()

    def _scan_linux(self) -> list[ScheduledTaskInfo]:
        tasks = []
        tasks.extend(self._scan_spool_crontabs() or self._scan_user_crontab())
        tasks.extend(self._scan_cron_file(Path("/etc/crontab"), system_crontab=True))
        for directory in ("/etc/cron.d", "/etc/cron.hourly", "/etc/cron.daily", "/etc/cron.weekly", "/etc/cron.monthly"):
            tasks.extend(self._scan_cron_directory(Path(directory)))
        self._mark_package_files(tasks)
        return sorted(tasks, key=lambda item: (item.source, item.name, item.command))

    def _mark_package_files(self, tasks: list[ScheduledTaskInfo]) -> None:
        sources = sorted({task.source for task in tasks if task.source.startswith("/etc/")})
        owners = package_owners(sources, linux_package_manager())
        for task in tasks:
            task.package = owners.get(task.source, "")

    def _scan_spool_crontabs(self) -> list[ScheduledTaskInfo]:
        """Read every user's crontab from the spool directory (requires root)."""
        tasks: list[ScheduledTaskInfo] = []
        for directory in USER_CRONTAB_DIRS:
            base = Path(directory)
            if not base.is_dir():
                continue
            try:
                entries = sorted(item for item in base.iterdir() if item.is_file())
            except OSError:
                continue
            for item in entries:
                try:
                    content = item.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                for task in self._parse_crontab(content, source=f"crontab:{item.name}", system_crontab=False):
                    task.user = item.name
                    tasks.append(task)
            if tasks:
                return tasks
        return tasks

    def _scan_macos(self) -> list[ScheduledTaskInfo]:
        tasks = []
        tasks.extend(self._scan_user_crontab())
        for directory in (
            Path.home() / "Library" / "LaunchAgents",
            Path("/Library/LaunchAgents"),
            Path("/Library/LaunchDaemons"),
        ):
            if not directory.is_dir():
                continue
            for item in sorted(directory.glob("*.plist")):
                tasks.append(ScheduledTaskInfo(
                    name=item.stem,
                    source=str(item),
                    manager="launchd",
                    command=f"Review launchd plist: {item}",
                ))
        return tasks

    def _scan_windows(self) -> list[ScheduledTaskInfo]:
        if not has_command("powershell"):
            return []

        script = r"""
Get-ScheduledTask |
  Where-Object { $_.TaskPath -notlike '\Microsoft\Windows\*' } |
  Select-Object TaskName, TaskPath, State |
  Sort-Object TaskPath, TaskName |
  ConvertTo-Json -Depth 3
"""
        output = self._powershell(script)
        tasks = []
        for item in self._json_list(output):
            name = str(item.get("TaskName", "")).strip()
            path = str(item.get("TaskPath", "") or "").strip()
            if not name:
                continue
            tasks.append(ScheduledTaskInfo(
                name=name,
                source=f"Task Scheduler: {path}",
                command=f"Review Windows scheduled task state: {item.get('State', '')}",
                manager="windows_task_scheduler",
            ))
        return tasks

    def _scan_user_crontab(self) -> list[ScheduledTaskInfo]:
        if not has_command("crontab"):
            return []
        output = self._run(["crontab", "-l"])
        user = getpass.getuser()
        tasks = self._parse_crontab(output, source=f"crontab:{user}", system_crontab=False)
        for task in tasks:
            task.user = user
        return tasks

    def _scan_cron_directory(self, directory: Path) -> list[ScheduledTaskInfo]:
        if not directory.is_dir():
            return []

        tasks = []
        for item in sorted(directory.iterdir()):
            if not item.is_file():
                continue
            if directory.name.startswith("cron.") and directory.name != "cron.d":
                tasks.append(ScheduledTaskInfo(
                    name=item.name,
                    source=str(item),
                    schedule=directory.name.replace("cron.", "@"),
                    command=str(item),
                    manager="cron-file",
                ))
            else:
                tasks.extend(self._scan_cron_file(item, system_crontab=True))
        return tasks

    def _scan_cron_file(self, path: Path, system_crontab: bool) -> list[ScheduledTaskInfo]:
        if not path.is_file():
            return []
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return []
        return self._parse_crontab(content, source=str(path), system_crontab=system_crontab)

    def _parse_crontab(self, content: str, source: str, system_crontab: bool) -> list[ScheduledTaskInfo]:
        tasks = []
        for index, line in enumerate(content.splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" in stripped.split(maxsplit=1)[0]:
                continue
            parsed = self._parse_cron_line(stripped, system_crontab=system_crontab)
            if not parsed:
                continue
            schedule, user, command = parsed
            tasks.append(ScheduledTaskInfo(
                name=f"{Path(source).name}:{index}",
                source=source,
                schedule=schedule,
                command=command,
                user=user,
                manager="cron",
            ))
        return tasks

    def _parse_cron_line(self, line: str, system_crontab: bool) -> tuple[str, str, str] | None:
        parts = line.split()
        if not parts:
            return None

        if parts[0] in CRON_PARTS:
            min_len = 3 if system_crontab else 2
            if len(parts) < min_len:
                return None
            if system_crontab:
                return parts[0], parts[1], " ".join(parts[2:])
            return parts[0], "", " ".join(parts[1:])

        min_len = 7 if system_crontab else 6
        if len(parts) < min_len:
            return None

        schedule = " ".join(parts[:5])
        if system_crontab:
            return schedule, parts[5], " ".join(parts[6:])
        return schedule, "", " ".join(parts[5:])
