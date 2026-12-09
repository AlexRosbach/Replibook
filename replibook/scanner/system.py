from __future__ import annotations

import locale
import os
import platform
import socket
from pathlib import Path

from replibook.models.scan_result import SystemConfigInfo
from replibook.scanner.base import BaseScanner
from replibook.utils import ansible_os_family, detect_os, has_command, os_release, parse_os_release


class SystemScanner(BaseScanner):
    def scan(self) -> list[SystemConfigInfo]:
        os_name = detect_os()
        info = SystemConfigInfo(
            hostname=socket.gethostname().split(".")[0],
            timezone=self._timezone(os_name),
            locale=self._locale(os_name),
            architecture=platform.machine(),
        )
        self._fill_distribution(info, os_name)
        return [info]

    def _fill_distribution(self, info: SystemConfigInfo, os_name: str) -> None:
        if os_name == "linux":
            release = os_release()
            info.distribution = release.get("ID", "")
            info.distribution_version = release.get("VERSION_ID", "")
            info.distribution_release = release.get("VERSION_CODENAME", "") or release.get("UBUNTU_CODENAME", "")
            info.os_family = ansible_os_family(release)
        elif os_name == "macos":
            info.distribution = "macos"
            info.distribution_version = platform.mac_ver()[0]
            info.os_family = "Darwin"
        elif os_name == "windows":
            info.distribution = "windows"
            info.distribution_version = platform.version()
            info.distribution_release = platform.release()
            info.os_family = "Windows"

    def _timezone(self, os_name: str) -> str:
        if os_name == "macos":
            # /etc/localtime -> /var/db/timezone/zoneinfo/Europe/Berlin (no admin rights needed)
            target = self._localtime_zone()
            if target:
                return target
            if has_command("systemsetup"):
                output = self._run(["systemsetup", "-gettimezone"])
                if ":" in output:
                    return output.split(":", 1)[1].strip()
            return ""

        if os_name == "windows":
            return self._run(["tzutil", "/g"]).strip() if has_command("tzutil") else ""

        if has_command("timedatectl"):
            output = self._run(["timedatectl", "show", "-p", "Timezone", "--value"])
            if output:
                return output.strip()
        try:
            value = Path("/etc/timezone").read_text(encoding="utf-8").strip()
            if value:
                return value
        except OSError:
            pass
        return self._localtime_zone()

    def _localtime_zone(self) -> str:
        try:
            target = os.path.realpath("/etc/localtime")
        except OSError:
            return ""
        marker = "zoneinfo/"
        if marker in target:
            return target.split(marker, 1)[1]
        return ""

    def _locale(self, os_name: str) -> str:
        if os_name == "linux":
            for path in ("/etc/default/locale", "/etc/locale.conf"):
                try:
                    data = parse_os_release(Path(path).read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    continue
                if data.get("LANG"):
                    return data["LANG"]
            if has_command("localectl"):
                for line in self._run(["localectl", "status"]).splitlines():
                    if "LANG=" in line:
                        return line.split("LANG=", 1)[1].strip()

        if os_name == "windows" and has_command("powershell"):
            output = self._powershell("(Get-Culture).Name")
            if output:
                return output.strip()

        lang = os.environ.get("LANG", "")
        if lang and lang not in {"C", "POSIX"}:
            return lang

        current = locale.getlocale()
        if current[0]:
            return ".".join(part for part in current if part)
        return ""
