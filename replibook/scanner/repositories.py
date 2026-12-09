"""Third-party package repositories (apt sources + keyrings, dnf .repo files,
Homebrew taps, Flatpak remotes). Packages from these sources cannot be installed
on a fresh host until the repository exists there."""
from __future__ import annotations

import glob
import os
import re
from pathlib import Path

from replibook.models.scan_result import RepositoryInfo
from replibook.scanner.base import BaseScanner
from replibook.utils import detect_os, has_command, linux_package_manager
from replibook.utils.files import capture_file
from replibook.utils.pkgowner import package_owners

# Distribution default source files; they already exist on a fresh install.
_APT_DEFAULT_SOURCES = {"ubuntu.sources", "debian.sources", "raspi.list", "raspi.sources"}
_BREW_DEFAULT_TAPS = {"homebrew/core", "homebrew/cask", "homebrew/services", "homebrew/bundle"}
_DNF_BASE_REPO_OWNERS = re.compile(r"(-repos(-[a-z]+)?|^redhat-release.*|^fedora-.*|^centos-.*|^rocky-.*|^almalinux-.*|^oraclelinux-.*|^amazon-linux-.*)$")
FLATHUB_REPO_URL = "https://dl.flathub.org/repo/flathub.flatpakrepo"

_SIGNED_BY_LIST = re.compile(r"signed-by=([^\s\]]+)")
_SIGNED_BY_DEB822 = re.compile(r"^Signed-By:\s*(/\S+)\s*$", re.MULTILINE)
_URI_LIST = re.compile(r"^\s*deb(?:-src)?\s+(?:\[[^\]]*\]\s+)?(\S+)", re.MULTILINE)
_URI_DEB822 = re.compile(r"^URIs:\s*(\S+)", re.MULTILINE)
_GPGKEY_FILE = re.compile(r"file://(/\S+)")


def apt_source_keyrings(text: str) -> list[str]:
    keys = _SIGNED_BY_LIST.findall(text) + _SIGNED_BY_DEB822.findall(text)
    return sorted({key for key in keys if key.startswith("/")})


def apt_source_url(text: str) -> str:
    match = _URI_LIST.search(text) or _URI_DEB822.search(text)
    return match.group(1) if match else ""


def apt_source_is_active(path: str, text: str) -> bool:
    if path.endswith(".sources"):
        enabled = re.search(r"^Enabled:\s*(\S+)", text, re.MULTILINE)
        return not (enabled and enabled.group(1).lower() in {"no", "false"}) and bool(_URI_DEB822.search(text))
    return bool(_URI_LIST.search(text))


def dnf_repo_gpg_files(text: str) -> list[str]:
    return sorted(set(_GPGKEY_FILE.findall(text)))


class RepositoryScanner(BaseScanner):
    def scan(self) -> list[RepositoryInfo]:
        os_name = detect_os()
        repos: list[RepositoryInfo] = []
        if os_name == "linux":
            manager = linux_package_manager()
            if manager == "apt":
                repos.extend(self._scan_apt())
            elif manager == "dnf":
                repos.extend(self._scan_dnf())
            repos.extend(self._scan_flatpak())
        elif os_name == "macos":
            repos.extend(self._scan_brew_taps())
        return repos

    def _file(self, path: str, kind: str):
        return capture_file(path, kind=kind, include_secrets=True)  # repo files/keys are public

    def _scan_apt(self) -> list[RepositoryInfo]:
        repos = []
        source_files = sorted(
            glob.glob("/etc/apt/sources.list.d/*.list") + glob.glob("/etc/apt/sources.list.d/*.sources")
        )
        for path in source_files:
            if os.path.basename(path) in _APT_DEFAULT_SOURCES:
                continue
            try:
                text = Path(path).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if not apt_source_is_active(path, text):
                continue
            files = [self._file(path, "repo")]
            for keyring in apt_source_keyrings(text):
                files.append(self._file(keyring, "repo_key"))
            repos.append(RepositoryInfo(
                name=Path(path).stem,
                manager="apt",
                url=apt_source_url(text),
                files=[f for f in files if f],
            ))

        # Legacy keys in trusted.gpg.d and pinning rules that are not shipped by a package.
        extra = sorted(glob.glob("/etc/apt/trusted.gpg.d/*.gpg") + glob.glob("/etc/apt/trusted.gpg.d/*.asc"))
        prefs = sorted(glob.glob("/etc/apt/preferences.d/*"))
        owners = package_owners(extra + prefs, "apt")
        legacy = [self._file(p, "repo_key") for p in extra if p not in owners]
        pinning = [self._file(p, "repo") for p in prefs if p not in owners and os.path.isfile(p)]
        if any(legacy) or any(pinning):
            repos.append(RepositoryInfo(
                name="apt-keys-and-pinning",
                manager="apt",
                files=[f for f in legacy + pinning if f],
            ))
        return repos

    def _scan_dnf(self) -> list[RepositoryInfo]:
        repo_files = sorted(glob.glob("/etc/yum.repos.d/*.repo"))
        owners = package_owners(repo_files, "dnf")
        repos = []
        for path in repo_files:
            owner = owners.get(path, "")
            if owner and _DNF_BASE_REPO_OWNERS.search(owner):
                continue
            try:
                text = Path(path).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            url_match = re.search(r"^(?:baseurl|metalink|mirrorlist)\s*=\s*(\S+)", text, re.MULTILINE)
            if owner:
                repos.append(RepositoryInfo(name=Path(path).stem, manager="dnf",
                                            url=url_match.group(1) if url_match else "", package=owner))
                continue
            files = [self._file(path, "repo")] + [self._file(key, "repo_key") for key in dnf_repo_gpg_files(text)]
            repos.append(RepositoryInfo(
                name=Path(path).stem,
                manager="dnf",
                url=url_match.group(1) if url_match else "",
                files=[f for f in files if f],
            ))
        return repos

    def _scan_flatpak(self) -> list[RepositoryInfo]:
        if not has_command("flatpak"):
            return []
        repos = []
        seen = set()
        for line in self._run(["flatpak", "remotes", "--columns=name,url"]).splitlines():
            parts = line.split("\t")
            if not parts or not parts[0].strip() or parts[0] in seen:
                continue
            seen.add(parts[0])
            repos.append(RepositoryInfo(name=parts[0].strip(), manager="flatpak",
                                        url=parts[1].strip() if len(parts) > 1 else ""))
        return repos

    def _scan_brew_taps(self) -> list[RepositoryInfo]:
        if not has_command("brew"):
            return []
        return [
            RepositoryInfo(name=line.strip(), manager="homebrew_tap")
            for line in self._run(["brew", "tap"]).splitlines()
            if line.strip() and line.strip() not in _BREW_DEFAULT_TAPS
        ]
