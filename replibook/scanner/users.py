"""Local user accounts, groups and SSH authorized keys."""
from __future__ import annotations

import os
from pathlib import Path

from replibook.models.scan_result import GroupInfo, UserInfo
from replibook.scanner.base import BaseScanner
from replibook.utils import detect_os, has_command

_DEFAULT_UID_MIN = 1000
_DEFAULT_UID_MAX = 60000
# Groups that grant admin rights or are created by common packages; memberships are kept.
_NOLOGIN_SHELLS = ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false", "/usr/bin/false")


def parse_login_defs(text: str) -> dict[str, int]:
    values = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in {"UID_MIN", "UID_MAX", "GID_MIN", "GID_MAX"}:
            try:
                values[parts[0]] = int(parts[1])
            except ValueError:
                continue
    return values


def parse_passwd(text: str) -> list[dict]:
    entries = []
    for line in text.splitlines():
        parts = line.split(":")
        if len(parts) < 7 or line.startswith("#"):
            continue
        try:
            uid, gid = int(parts[2]), int(parts[3])
        except ValueError:
            continue
        entries.append({
            "name": parts[0], "uid": uid, "gid": gid,
            "comment": parts[4].split(",")[0], "home": parts[5], "shell": parts[6],
        })
    return entries


def parse_group(text: str) -> list[dict]:
    entries = []
    for line in text.splitlines():
        parts = line.split(":")
        if len(parts) < 4 or line.startswith("#"):
            continue
        try:
            gid = int(parts[2])
        except ValueError:
            continue
        members = [member for member in parts[3].strip().split(",") if member]
        entries.append({"name": parts[0], "gid": gid, "members": members})
    return entries


def parse_shadow(text: str) -> dict[str, str]:
    hashes = {}
    for line in text.splitlines():
        parts = line.split(":")
        if len(parts) >= 2 and parts[1] and parts[1][0] == "$":
            hashes[parts[0]] = parts[1]
    return hashes


def read_authorized_keys(home: str) -> list[str]:
    path = Path(home) / ".ssh" / "authorized_keys"
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def build_linux_accounts(
    passwd_text: str,
    group_text: str,
    login_defs_text: str = "",
    shadow_text: str = "",
    key_reader=read_authorized_keys,
) -> tuple[list[UserInfo], list[GroupInfo]]:
    limits = parse_login_defs(login_defs_text)
    uid_min = limits.get("UID_MIN", _DEFAULT_UID_MIN)
    uid_max = limits.get("UID_MAX", _DEFAULT_UID_MAX)
    gid_min = limits.get("GID_MIN", uid_min)
    gid_max = limits.get("GID_MAX", uid_max)

    groups = parse_group(group_text)
    gid_to_name = {group["gid"]: group["name"] for group in groups}
    hashes = parse_shadow(shadow_text)

    users: list[UserInfo] = []
    for entry in parse_passwd(passwd_text):
        if not uid_min <= entry["uid"] <= uid_max:
            continue
        name = entry["name"]
        supplementary = sorted(group["name"] for group in groups if name in group["members"])
        users.append(UserInfo(
            name=name,
            uid=entry["uid"],
            primary_group=gid_to_name.get(entry["gid"], ""),
            groups=supplementary,
            home=entry["home"],
            shell=entry["shell"],
            comment=entry["comment"],
            authorized_keys=key_reader(entry["home"]),
            password_hash=hashes.get(name, ""),
            manager="linux",
        ))

    user_names = {user.name for user in users}
    referenced = {group for user in users for group in user.groups} | {user.primary_group for user in users}
    result_groups: list[GroupInfo] = []
    for group in groups:
        regular = gid_min <= group["gid"] <= gid_max
        if regular or group["name"] in referenced:
            result_groups.append(GroupInfo(
                name=group["name"],
                gid=group["gid"],
                members=[m for m in group["members"] if m in user_names],
                system=not regular,
            ))
    return users, sorted(result_groups, key=lambda g: (g.system, g.gid))


class UserScanner(BaseScanner):
    """Returns UserInfo and GroupInfo records; runtime splits them into two sections."""

    def scan(self) -> list:
        os_name = detect_os()
        if os_name == "linux":
            users, groups = self._scan_linux()
            return [*groups, *users]
        if os_name == "macos":
            return self._scan_macos()
        if os_name == "windows":
            return self._scan_windows()
        return []

    def _read(self, path: str) -> str:
        try:
            return Path(path).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return ""

    def _scan_linux(self) -> tuple[list[UserInfo], list[GroupInfo]]:
        shadow = self._read("/etc/shadow") if self.options.include_secrets else ""
        return build_linux_accounts(
            self._read("/etc/passwd"),
            self._read("/etc/group"),
            self._read("/etc/login.defs"),
            shadow,
        )

    def _scan_macos(self) -> list:
        if not has_command("dscl"):
            return []
        users = []
        for line in self._run(["dscl", ".", "-list", "/Users", "UniqueID"]).splitlines():
            parts = line.split()
            if len(parts) != 2 or parts[0].startswith("_"):
                continue
            try:
                uid = int(parts[1])
            except ValueError:
                continue
            if uid < 501:
                continue
            home = os.path.join("/Users", parts[0])
            users.append(UserInfo(name=parts[0], uid=uid, home=home, manager="macos",
                                  authorized_keys=read_authorized_keys(home)))
        return users

    def _scan_windows(self) -> list:
        if not has_command("powershell"):
            return []
        script = r"""
Get-LocalUser | Where-Object { $_.Enabled } |
  Select-Object Name, FullName, Description |
  ConvertTo-Json -Depth 2
"""
        users = []
        for item in self._json_list(self._powershell(script)):
            name = str(item.get("Name", "")).strip()
            if name:
                users.append(UserInfo(name=name, comment=str(item.get("FullName") or ""), manager="windows"))
        return users
