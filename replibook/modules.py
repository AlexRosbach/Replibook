from __future__ import annotations

from replibook.scanner import (
    ConfigFileScanner,
    DeploymentScanner,
    DockerScanner,
    NetworkScanner,
    PackageScanner,
    RepositoryScanner,
    ScheduledTaskScanner,
    ServiceScanner,
    SystemScanner,
    UserScanner,
)

# Module order is also the order in which sections are generated and displayed.
MODULE_ORDER = (
    "system",
    "repositories",
    "packages",
    "config_files",
    "users",
    "services",
    "scheduled_tasks",
    "docker",
    "deployments",
    "network",
)

_SCANNERS = {
    "system": SystemScanner,
    "repositories": RepositoryScanner,
    "packages": PackageScanner,
    "config_files": ConfigFileScanner,
    "users": UserScanner,
    "services": ServiceScanner,
    "scheduled_tasks": ScheduledTaskScanner,
    "docker": DockerScanner,
    "deployments": DeploymentScanner,
    "network": NetworkScanner,
}

_LABELS = {
    "linux": {
        "system": ("System Configuration", "Reads hostname, timezone, locale and the distribution release."),
        "repositories": ("Package Repositories", "Reads third-party apt sources with keyrings, dnf .repo files and Flatpak remotes."),
        "packages": ("Installed Packages", "Reads manually installed apt/dnf/pacman packages plus snap, flatpak, pipx and global npm packages."),
        "config_files": ("Configuration Files", "Captures changed package config files, local systemd units and admin-written files in /etc."),
        "users": ("Users & Groups", "Reads regular users, their groups, shells and SSH authorized_keys."),
        "services": ("Systemd Services & Timers", "Reads enabled and active systemd services and timers."),
        "scheduled_tasks": ("Scheduled Tasks", "Reads user crontabs, /etc/crontab, /etc/cron.d and periodic cron directories."),
        "docker": ("Docker Containers", "Reads Docker containers with image, ports, volumes, networks and environment."),
        "deployments": ("Docker Compose Deployments", "Finds Compose projects and captures their compose files and configuration."),
        "network": ("Network Configuration", "Reads interface addresses, default gateway, DNS and NetworkManager details when available."),
    },
    "macos": {
        "system": ("System Configuration", "Reads hostname, timezone, locale and the macOS version."),
        "repositories": ("Homebrew Taps", "Reads third-party Homebrew taps needed by installed formulas."),
        "packages": ("Installed Packages", "Reads Homebrew formulas and casks, Mac App Store apps, pipx and global npm packages."),
        "config_files": ("Configuration Files", "Captures third-party LaunchAgents/LaunchDaemons and paths given with --include-path."),
        "users": ("Users", "Reads local user accounts and SSH authorized_keys for review."),
        "services": ("Homebrew Services", "Reads services managed through brew services."),
        "scheduled_tasks": ("Scheduled Tasks", "Reads user cron entries and LaunchAgents/LaunchDaemons as reviewable scheduled tasks."),
        "docker": ("Docker Containers", "Reads Docker Desktop containers with image, ports, volumes, networks and environment."),
        "deployments": ("Docker Compose Deployments", "Finds Compose projects and captures their compose files and configuration."),
        "network": ("Network Configuration", "Reads IP details from macOS network services."),
    },
    "windows": {
        "system": ("System Configuration", "Reads hostname, timezone, locale and the Windows version."),
        "repositories": ("Package Repositories", "Not used on Windows; winget and Chocolatey sources are built in."),
        "packages": ("Installed Programs", "Reads winget and Chocolatey packages plus the installed-program registry for review."),
        "config_files": ("Configuration Files", "Captures paths given with --include-path."),
        "users": ("Local Users", "Reads enabled local user accounts for review."),
        "services": ("Windows Services", "Reads running and automatically started Windows services."),
        "scheduled_tasks": ("Scheduled Tasks", "Reads non-Microsoft Windows Task Scheduler entries for review."),
        "docker": ("Docker Containers", "Reads Docker Desktop containers with image, ports, volumes, networks and environment."),
        "deployments": ("Docker Compose Deployments", "Searches common Windows project folders for Compose files."),
        "network": ("Network Configuration", "Reads Windows interface addresses, gateways and DNS through PowerShell."),
    },
}


def module_labels(host_os: str) -> dict:
    """Return {key: (label, description, scanner_class)} for the current platform."""
    labels = _LABELS.get(host_os, _LABELS["linux"])
    return {key: (labels[key][0], labels[key][1], _SCANNERS[key]) for key in MODULE_ORDER}
