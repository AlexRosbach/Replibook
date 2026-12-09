"""Capture files from the source host into :class:`FileInfo` records (stdlib only)."""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import os
import re
import stat
from pathlib import Path

from replibook.models.scan_result import FileInfo

DEFAULT_MAX_FILE_SIZE = 1024 * 1024          # 1 MiB for discovered config files
DEFAULT_MAX_INCLUDE_FILE_SIZE = 20 * 1024 * 1024
DEFAULT_MAX_TOTAL_SIZE = 200 * 1024 * 1024

# Files that must never be copied to another host, even with --include-secrets.
NEVER_CAPTURE = (
    "/etc/machine-id",
    "/var/lib/dbus/machine-id",
    "/etc/shadow",
    "/etc/shadow-",
    "/etc/gshadow",
    "/etc/gshadow-",
    "/etc/passwd",
    "/etc/passwd-",
    "/etc/group",
    "/etc/group-",
    "/etc/subuid",
    "/etc/subgid",
    "/etc/hostname",
    "/etc/fstab",
    "/etc/crypttab",
    "/etc/adjtime",
    "/etc/ld.so.cache",
    "/etc/mtab",
)

# Name patterns that indicate secrets. These files are only captured with --include-secrets.
SENSITIVE_NAME_PATTERNS = (
    "*.key",
    "*.pem",
    "*.p12",
    "*.pfx",
    "*.keytab",
    "*.kdbx",
    "*_rsa",
    "*_dsa",
    "*_ecdsa",
    "*_ed25519",
    "ssh_host_*_key",
    ".env",
    ".env.*",
    "*.env",
    "*secret*",
    "*password*",
    "*credential*",
    "*token*",
    ".pgpass",
    ".my.cnf",
    ".netrc",
    "htpasswd",
    ".htpasswd",
    "*.htpasswd",
)

SENSITIVE_PATH_PREFIXES = (
    "/etc/ssl/private/",
    "/etc/NetworkManager/system-connections/",
    "/etc/wpa_supplicant/",
    "/etc/letsencrypt/archive/",
    "/etc/letsencrypt/live/",
    "/etc/letsencrypt/accounts/",
    "/root/.ssh/",
)

_SENSITIVE_CONTENT = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    rb"|^[ \t]*[A-Za-z0-9_.-]*(?:password|passwd|secret|api[_-]?key|token)[A-Za-z0-9_.-]*[ \t]*[=:][ \t]*\S{4,}",
    re.IGNORECASE | re.MULTILINE,
)


def is_sensitive_path(path: str) -> bool:
    name = os.path.basename(path)
    lowered = name.lower()
    if any(fnmatch.fnmatch(lowered, pattern) for pattern in SENSITIVE_NAME_PATTERNS):
        return True
    return any(path.startswith(prefix) for prefix in SENSITIVE_PATH_PREFIXES)


def has_sensitive_content(data: bytes) -> bool:
    # Only inspect the first 256 KiB; secrets in config files are near the top in practice.
    return bool(_SENSITIVE_CONTENT.search(data[: 256 * 1024]))


def _owner_group(st: os.stat_result) -> tuple[str, str]:
    try:
        import grp
        import pwd

        try:
            owner = pwd.getpwuid(st.st_uid).pw_name
        except KeyError:
            owner = str(st.st_uid)
        try:
            group = grp.getgrgid(st.st_gid).gr_name
        except KeyError:
            group = str(st.st_gid)
        return owner, group
    except ImportError:  # Windows
        return "", ""


class CaptureBudget:
    """Keeps the total size of captured content bounded."""

    def __init__(self, max_total: int = DEFAULT_MAX_TOTAL_SIZE) -> None:
        self.max_total = max_total
        self.used = 0

    def take(self, size: int) -> bool:
        if self.used + size > self.max_total:
            return False
        self.used += size
        return True


def capture_file(
    path: str | Path,
    kind: str = "config",
    include_secrets: bool = False,
    max_size: int = DEFAULT_MAX_FILE_SIZE,
    budget: CaptureBudget | None = None,
    package: str = "",
    force_sensitive: bool = False,
) -> FileInfo | None:
    """Read a single file into a FileInfo. Returns None for paths that do not exist
    or must never be copied (machine-id, shadow, ...)."""
    path_str = str(path)
    if path_str in NEVER_CAPTURE:
        return None
    try:
        st = os.lstat(path_str)
    except OSError:
        return None

    owner, group = _owner_group(st)
    info = FileInfo(
        path=path_str,
        kind=kind,
        owner=owner or "root",
        group=group or "root",
        mode=format(stat.S_IMODE(st.st_mode), "04o"),
        package=package,
    )

    if stat.S_ISLNK(st.st_mode):
        try:
            info.link_target = os.readlink(path_str)
        except OSError as exc:
            info.skipped_reason = f"unreadable symlink: {exc.strerror or exc}"
        return info

    if not stat.S_ISREG(st.st_mode):
        return None

    info.size = st.st_size
    info.sensitive = force_sensitive or is_sensitive_path(path_str)
    if st.st_size > max_size:
        info.skipped_reason = f"larger than {max_size // 1024} KiB"
        return info

    try:
        with open(path_str, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        info.skipped_reason = f"not readable ({exc.strerror or exc}); rerun the scan with sudo"
        return info

    info.sha256 = hashlib.sha256(data).hexdigest()
    if not info.sensitive and has_sensitive_content(data):
        info.sensitive = True
    if info.sensitive and not include_secrets:
        info.skipped_reason = "contains secrets; rerun with --include-secrets to capture it"
        return info
    if budget is not None and not budget.take(len(data)):
        info.skipped_reason = "total capture size limit reached"
        return info

    info.content_b64 = base64.b64encode(data).decode("ascii")
    return info


def capture_tree(
    root: str | Path,
    kind: str = "include",
    include_secrets: bool = False,
    max_size: int = DEFAULT_MAX_INCLUDE_FILE_SIZE,
    budget: CaptureBudget | None = None,
    skip_dirs: set[str] | None = None,
    max_files: int = 5000,
) -> list[FileInfo]:
    """Capture a file or a directory tree."""
    root_path = Path(root)
    if root_path.is_file() or root_path.is_symlink():
        info = capture_file(root_path, kind=kind, include_secrets=include_secrets, max_size=max_size, budget=budget)
        return [info] if info else []
    if not root_path.is_dir():
        return []

    captured: list[FileInfo] = []
    skip = skip_dirs or set()
    for dirpath, dirnames, filenames in os.walk(root_path):
        dirnames[:] = sorted(d for d in dirnames if d not in skip)
        for filename in sorted(filenames):
            if len(captured) >= max_files:
                return captured
            info = capture_file(
                Path(dirpath) / filename,
                kind=kind,
                include_secrets=include_secrets,
                max_size=max_size,
                budget=budget,
            )
            if info:
                captured.append(info)
    return captured


def decode_content(info: FileInfo) -> bytes:
    return base64.b64decode(info.content_b64) if info.content_b64 else b""


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def file_md5(path: str | Path) -> str:
    try:
        digest = hashlib.md5(usedforsecurity=False)
    except TypeError:  # pragma: no cover - Python < 3.9
        digest = hashlib.md5()  # noqa: S324
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()
