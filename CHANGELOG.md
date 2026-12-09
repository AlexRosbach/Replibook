# Changelog

All notable changes to Replibook are documented here.

---

## [1.2.0] — Unreleased

Focus: scan a machine and set it up again on another one.

### Added
- **Configuration files** module: changed package config files (dpkg conffiles, `rpm -Va`, pacman `MODIFIED`), local systemd units and drop-ins, admin-written files in well-known `/etc` locations, LaunchAgents/LaunchDaemons on macOS, and `--include-path` files and folders. Files are copied with owner, group and mode; sudoers and `sshd_config` are validated before writing; services whose config changed are restarted through handlers.
- **Repositories** module: third-party apt sources with their keyrings and pinning, dnf `.repo` files and GPG keys (release packages installed first), Flatpak remotes, Homebrew taps.
- **Users** module: regular users and groups, shells, supplementary groups, SSH `authorized_keys` (added, never replaced) and — with `--include-secrets` — password hashes. UID/GID numbers are kept only when free on the target.
- Package scanning for **dnf/rpm, pacman, snap, flatpak, pipx, global npm, Mac App Store, winget and Chocolatey**.
- **systemd timers** are scanned alongside services; units missing on the target are skipped and reported.
- Docker scanning falls back to the `docker` CLI, captures named volumes, networks, command/entrypoint overrides, user, privileged mode, capabilities and devices, and drops environment values set by the image.
- Compose projects are discovered via `docker compose ls` as well and their directories (compose files, small config files) are copied; data folders are skipped.
- `replibook remote-scan HOST`: scans a host over SSH with a stdlib-only agent (nothing installed there, `sudo` supported), fetches the snapshot and generates the bundle locally.
- `replibook generate SNAPSHOT`: builds a bundle from a saved snapshot.
- `replibook verify SNAPSHOT`: scans the new host and reports what is missing or different.
- `rebuild` scan profile with every module.
- Bundle extras: `requirements.yml`, `<host>_README.md` checklist, `<host>_scan.json` snapshot, `<host>_secrets.yml` for secret values, `.gitignore`.
- Playbook pre-flight check (OS family, release warning), tagged sections, and switches as play variables (`replibook_apply_network`, `_firewall`, `_scheduled_tasks`, `_local_images`, `_windows_changes`, `replibook_set_hostname`, `_set_passwords`, `_preserve_ids`).
- `apply`: `--tags`, `--skip-tags`, `--limit`, `--diff`, `--ask-become-pass/-K`, `--ask-vault-pass`, `--vault-password-file`, `--enable`, `--disable`, `--extra-vars`, `-v`; installs missing collections from `requirements.yml`; finds `inventory.ini` next to the playbook; detects vault-encrypted secrets files.
- `--include-secrets`, `--include-path` and `--target-hostname` scan options; wizard asks for secrets, extra paths and optional apply parts, and can start a remote scan.
- Desktop app: extra paths, include-secrets option, sudo password prompt and optional apply switches.
- `python -m replibook`, test suite, GitHub Actions CI with Ansible syntax checks and a self-apply dry run.

### Changed
- Playbooks are generated from data structures with a YAML dumper instead of string templates, so quoting is always valid.
- Docker environment values that look like secrets are moved from the playbook into `<host>_secrets.yml`; tasks using them run with `no_log`.
- Package installation falls back to one-by-one installs and reports failures instead of aborting the run.
- Cron and network tasks are switched on with `--enable` instead of editing `when: false`.
- Snapshots carry metadata (source hostname, OS, modules) and are written with mode 600.
- `customtkinter` is now the optional extra `replibook[gui]`.

### Fixed
- Snapshots taken on another machine produced playbooks with the hostname and OS of the generating machine.
- Compose-managed containers were generated twice (as container and as Compose project).
- Docker `restart_policy: no` was rendered as YAML boolean `false`; image default environment variables were copied into containers; named volumes were rendered as host paths.
- User crontabs were recreated as root's crontab.
- Versioned kernel packages and packages from local `.deb` files made the whole apt task fail.
- Scanning without a running systemd recorded every service as stopped.
- Declared `click` as an explicit runtime dependency so fresh installations can import and start the CLI reliably.
- Added an install smoke test script that builds the wheel, installs it into a clean virtual environment and runs the installed CLI entry points.

---

## [1.1.0] — 2026-05-19

### Added
- Hardened Windows EXE build script validation so `scripts/build-windows.ps1` fails when `dist/Replibook.exe` is not created.
- Windows EXE packaging now includes generator templates so `Replibook.exe` can generate playbooks without missing `site.yml.j2`.
- Role-oriented scan profiles (`role`, `workstation`, `web_server`, `database_server`, `terminal_server`, `automation_node`, `container_host`, `full`) for useful reproduction scans without default Docker/Compose noise.
- GitHub and bug-report links in the desktop app, plus CLI output hints for Linux/macOS/Windows users.
- CustomTkinter desktop UI with modern sidebar profile selection, cleaner cards, rounded controls and improved log view.
- Review preview and safety classification for generated playbook sections, including a `replibook-review.json` sidecar report.
- Optional section exclusion after scanning via interactive prompts or `--exclude-sections`.
- Scan snapshot export via `--save-snapshot` and `replibook diff` for drift comparison between two snapshots.
- Remote scan recipe command that prints an SSH/SCP workflow for collecting scan snapshots from another machine.
- Backup and migration hints for Docker, Compose, network and scheduled-task findings.
- Startup wizard that asks whether to scan or apply when `replibook` is run without explicit command-line options.
- Network scanner for interface addresses, default gateway, DNS and NetworkManager connection details where available.
- System configuration scanner for hostname, timezone and locale.
- Scheduled task scanner for cron, `/etc/cron.*` and macOS launchd plist locations.
- Generated playbooks now include reviewed network and system configuration sections.
- Generated playbooks now include reviewed scheduled task sections, with cron recreation tasks disabled by default.
- Windows desktop app frontend with Replibook branding, shared generator backend, playbook apply support and a PowerShell build script for EXE packaging.
- Native Windows scanners for installed programs, services, network configuration and scheduled tasks.
- `replibook modules`, `replibook gui`, and `replibook scan --modules ...` for commander-friendly automation.

### Fixed
- Addressed Copilot review findings for Windows service `StartMode`, Tkinter availability, Ansible runner error reporting, scan-module validation, OS docstrings and generic no-result messages.
- Fixed Windows `charmap` failures while generating playbooks by writing generated playbook and inventory files as UTF-8.

---

## [1.0.1] — 2026-05-19

### Added
- Guided scan wizard with per-module explanations instead of one dense multi-select list.
- Local/SSH target inventory configuration, including host/IP, inventory name, SSH user, port, key path and become override.
- `replibook apply` command that validates generated files, shows the selected playbook/inventory and then calls `ansible-playbook` after confirmation.
- `replibook apply --install-deps` support to install Ansible and common required collections when missing.
- Extra confirmation guard for network-sensitive playbooks, with `--confirm-network-changes` for non-interactive runs.

### Changed
- Interactive generation now asks for target inventory details before writing `inventory.ini`.
- Documentation now explicitly states that Replibook does not back up Docker volumes, bind-mounted files, databases, uploads or application data.

---

## [1.0.0] — 2026-05-18

### Added
- Cross-platform support: auto-detects **Linux** and **macOS**
- Interactive CLI with checkbox module selection (questionary + Rich)
- Package scanner
  - Linux: `apt-mark showmanual` / `dpkg-query` fallback
  - macOS: `brew list --installed-on-request` (formulas) + `brew list --cask` (apps)
- Service scanner
  - Linux: enabled + active `systemd` services
  - macOS: `brew services` managed services
- Docker scanner: containers, images, ports, volumes, env vars, restart policies via Docker SDK
- Deployment scanner: locates `docker-compose.yml` files
  - Linux roots: `/opt`, `/srv`, `/home`, `/root`, `/docker`, `/var/lib`
  - macOS roots: `/Users`, `/opt`, `/usr/local`
  - Skips noise directories (`.git`, `node_modules`, `venv`, `build`, `dist`, etc.)
- Ansible playbook generator with OS-aware Jinja2 template
  - Uses `ansible.builtin.apt`, `ansible.builtin.service`
  - Uses `community.general.homebrew`, `community.general.homebrew_cask`, `community.general.homebrew_services`
  - Uses `community.docker.docker_container`, `community.docker.docker_compose_v2`
  - `become: true` on Linux, `become: false` on macOS (Homebrew refuses root)
- Inventory file generation (`inventory.ini`)
- `--all` flag for non-interactive runs
- `--output` flag for custom output directory
- `--version` flag
- `replibook` console-script entry point via `pipx install`
