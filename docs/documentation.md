# Replibook — Documentation

![Replibook logo](../replibook/assets/replibook-logo.svg)

## Table of Contents

1. [Overview](#overview)
2. [Requirements](#requirements)
3. [Installation](#installation)
4. [Rebuilding a machine step by step](#rebuilding-a-machine-step-by-step)
5. [Usage](#usage)
6. [Scan Profiles](#scan-profiles)
7. [Scanner Modules](#scanner-modules)
8. [Generated Output](#generated-output)
9. [Applying the Playbook](#applying-the-playbook)
10. [Verify and Drift](#verify-and-drift)
11. [Secrets](#secrets)
12. [Windows Desktop App](#windows-desktop-app)
13. [Operational Boundaries](#operational-boundaries)
14. [Troubleshooting](#troubleshooting)

---

## Overview

Replibook scans a running Linux, macOS or Windows machine and produces a self-contained Ansible bundle that sets the same configuration up on another machine (or documents the host). It auto-detects the operating system and uses the right toolchain:

- **Linux** — apt/dpkg, dnf/rpm or pacman for packages and changed config files; snap, flatpak, pipx and npm; systemd services and timers; cron
- **macOS** — Homebrew formulas, casks and taps, Mac App Store (`mas`), `brew services`, LaunchAgents/LaunchDaemons
- **Windows** — winget, Chocolatey and registry inventory, services, network settings and Task Scheduler (review-first)

Docker containers and Compose projects are scanned on every platform when Docker is available.

For quick setup and common failure cases, also see the [Knowledge Base / FAQ](knowledgebase.md).

---

## Requirements

- **OS**: Linux (Debian/Ubuntu, RHEL/Fedora/Rocky/Alma, Arch), macOS or Windows
- **Python**: 3.10 or higher on the machine running Replibook; **3.9 or higher** on hosts scanned with `remote-scan`
- **Ansible** (for applying): `ansible-core` 2.15 or newer plus the collections in `requirements.yml` — `replibook apply --install-deps` installs them
- **Optional**: Docker (container scanning; the Docker SDK is used when installed, otherwise the `docker` CLI)
- **Optional**: Homebrew (macOS)
- **Optional on Windows app**: WSL or another Ansible-capable command for applying playbooks

---

## Installation

### Recommended: pipx from GitHub

```bash
# macOS
brew install pipx
# Debian/Ubuntu
sudo apt install pipx

pipx install git+https://github.com/AlexRosbach/Replibook.git@v1.2.0
# replace @v1.2.0 with another tag, or omit @<tag> for the latest development version
```

Desktop app dependencies are an optional extra:

```bash
pipx install "replibook[gui] @ git+https://github.com/AlexRosbach/Replibook.git@v1.2.0"
```

### Alternative: pip

```bash
python3 -m pip install --user git+https://github.com/AlexRosbach/Replibook.git@v1.2.0
```

### From source

```bash
git clone https://github.com/AlexRosbach/Replibook.git
cd Replibook
pip install -e ".[dev]"      # add ,gui for the desktop app
pytest
```

### Windows executable

`Replibook.exe` is built with `scripts/build-windows.ps1` (it installs `.[gui]` and PyInstaller). The output is written to `dist\Replibook.exe`; the script fails if the file is not created.

---

## Rebuilding a machine step by step

1. **Back up data** — databases (`pg_dump`, `mysqldump`), Docker volumes, uploads, home directories. Replibook only recreates configuration.
2. **Scan the source** — locally with `sudo replibook scan --profile rebuild`, or from your workstation with `replibook remote-scan old-host --user admin --target-host new-host`.
3. **Review** — read `<host>_README.md`, the *needs manual work* list and `replibook-review.json`. Remove what you do not want (edit the playbook, use `--exclude-sections`, or skip tags when applying).
4. **Prepare the new host** — install the same OS family and release, make sure you can SSH in with sudo rights.
5. **Dry run** — `replibook apply <host>_playbook.yml --check`.
6. **Apply** — `replibook apply <host>_playbook.yml -K` (add `--enable scheduled_tasks,firewall,network` when wanted).
7. **Restore data** — databases, volumes, files.
8. **Verify** — copy `<host>_scan.json` to the new host and run `sudo replibook verify <host>_scan.json`.

---

## Usage

### Interactive mode

```bash
sudo replibook
```

The wizard offers three actions:

1. **Scan this machine** — choose a profile (optionally fine-tune modules), output folder, whether to include secrets, extra paths to copy, and the target inventory (this machine or a host over SSH). A review table shows every section with its safety class; you can drop sections before generating.
2. **Apply a generated playbook** — pick playbook and inventory, dry-run, dependency installation, sudo password, and which optional parts (cron, network, firewall, local images) to enable.
3. **Scan another machine over SSH** — runs `remote-scan` and generates the bundle locally.

### One-shot mode

```bash
sudo replibook scan --profile rebuild --output ./playbooks
sudo replibook scan --profile role --exclude-sections network,scheduled_tasks
sudo replibook scan --modules system,packages,config_files,services
sudo replibook scan --all --include-path /opt/myapp/config --include-path /home/alice/.bashrc
sudo replibook scan --profile rebuild --include-secrets

# Generate the inventory for the new host and give it another hostname
sudo replibook scan --profile rebuild \
  --target-connection ssh --target-name web02 --target-host 192.0.2.50 \
  --target-user ubuntu --target-port 22 --target-key ~/.ssh/id_ed25519 \
  --target-hostname web02
```

`replibook --all ...` (without `scan`) still works for compatibility.

### Scan options

| Option | Default | Description |
|---|---|---|
| `--output`, `-o` | `./playbooks` | Output directory for the bundle |
| `--all`, `-a` | | Run every scanner module |
| `--profile` | | Scan profile (see below) |
| `--modules` | | Comma-separated scanner keys, e.g. `system,packages,config_files` |
| `--exclude-sections` | | Sections to drop after the scan, e.g. `network,scheduled_tasks` |
| `--include-secrets` | off | Capture secret files and password hashes (bundle becomes sensitive) |
| `--include-path` | | Extra file or directory to copy (repeatable) |
| `--save-snapshot` | | Also write the raw scan to this path |
| `--target-connection` | `local` | Inventory connection: `local` or `ssh` |
| `--target-name` / `--target-host` / `--target-user` / `--target-port` / `--target-key` | | SSH inventory details |
| `--target-become` / `--no-target-become` | OS default | sudo/become in the playbook |
| `--target-hostname` | source hostname | Hostname the playbook sets on the target |

### Other commands

| Command | Purpose |
|---|---|
| `replibook remote-scan HOST` | Scan a host over SSH without installing anything there, then generate locally |
| `replibook generate SNAPSHOT` | Generate a bundle from a saved snapshot |
| `replibook apply PLAYBOOK` | Run `ansible-playbook` with checks, switches and dependency handling |
| `replibook verify SNAPSHOT` | Scan this host and list what differs from the snapshot |
| `replibook diff A B` | Compare two snapshots |
| `replibook modules` / `profiles` | List scanner keys and profiles |
| `replibook remote-recipe HOST` | Print the remote rebuild workflow |
| `replibook gui` | Start the desktop app |

### Remote scan

```bash
replibook remote-scan old.example.com --user admin --port 22 --key ~/.ssh/id_ed25519 \
  --profile rebuild --target-host new.example.com --output ./playbooks
```

What happens:

1. A zipapp with the standard-library-only scanners is copied to `/tmp` on the host (`scp`).
2. It runs with `sudo python3` (`--no-sudo` to run as the SSH user). `ssh -t` is used, so sudo can ask for a password.
3. The snapshot is copied back, both temporary files are deleted on the host.
4. The bundle is generated locally. The inventory points to `--target-host` (or to the scanned host if omitted).

Useful flags: `--modules`, `--include-secrets`, `--include-path`, `--python /usr/bin/python3.11`, `--no-generate`, `--snapshot PATH`.

---

## Scan Profiles

| Profile | Intended use | Modules |
|---|---|---|
| `rebuild` | Set a machine up again elsewhere | all modules |
| `role` | Default in the wizard: configured server or workstation without containers | system, repositories, packages, config files, users, services, scheduled tasks, network |
| `terminal_server` | Terminal-server style hosts | same as `role` |
| `workstation` | Desktop or admin workstation | same as `role` |
| `database_server` | Database hosts (data backup stays a separate step) | same as `role` |
| `web_server` | Web hosts incl. container workloads | all modules |
| `automation_node` | Schedulers, deployment nodes, lab runners | all modules |
| `container_host` | Docker-heavy hosts | all except scheduled tasks |
| `full` | Audit/discovery | all modules |

---

## Scanner Modules

### System (`system`)

Hostname, timezone, locale, distribution, release codename, Ansible OS family and architecture. Generates hostname, timezone and locale tasks; the distribution data drives the pre-flight check.

### Repositories (`repositories`)

- **apt:** active files in `/etc/apt/sources.list.d` (except the distribution's own `ubuntu.sources`/`debian.sources`) with the keyrings referenced by `signed-by`, legacy keys in `trusted.gpg.d` and pinning in `preferences.d` that no package ships.
- **dnf:** `.repo` files that no package ships plus their `file://` GPG keys; repositories that come from a release package (e.g. `epel-release`) install that package first.
- **Flatpak:** remotes (Flathub is added automatically, others are listed for review).
- **Homebrew:** third-party taps.

Custom lines inside `/etc/apt/sources.list` itself are not copied.

### Packages (`packages`)

- **apt:** `apt-mark showmanual`. Versioned kernel packages and packages that `apt list --installed` marks as `local` (installed from a `.deb` file or a removed repository) are listed as manual work instead of being installed.
- **dnf:** `dnf repoquery --userinstalled`. **pacman:** explicitly installed packages; foreign/AUR packages are manual work.
- **snap** (with channel and classic confinement), **flatpak** (with remote and system/user installation), **pipx** (per user), **global npm** packages.
- **macOS:** Homebrew formulas and casks, Mac App Store apps via `mas`.
- **Windows:** winget (`winget export`), Chocolatey, plus the uninstall-registry inventory as review output.

### Configuration files (`config_files`)

- **Changed package config files:** dpkg conffiles whose checksum differs from the packaged one, `rpm -Va` config files, pacman `MODIFIED` backup files.
- **Local systemd units** and drop-ins in `/etc/systemd/system` (enablement symlinks are recreated by the services section).
- **Admin-written files** that no package owns in well-known places: `sudoers.d`, `ssh/sshd_config.d`, nginx/apache/httpd/caddy/haproxy, `logrotate.d`, `sysctl.d`, `modules-load.d`, `modprobe.d`, `security/limits.d`, `profile.d`, `/etc/environment`, `apt.conf.d`, Docker `daemon.json`, journald/logind drop-ins, fail2ban, postfix, MySQL/MariaDB, PostgreSQL (`postgresql.conf`, `pg_hba.conf`), PHP pools, Redis, Samba, NFS exports, chrony/ntp, rsyslog, cron scripts, firewall rules (ufw, nftables, iptables, firewalld), network files (netplan, interfaces, systemd-networkd, NetworkManager, `/etc/hosts`, WireGuard).
- **macOS:** third-party LaunchAgents/LaunchDaemons.
- **Everywhere:** `--include-path` files and directories (`.git`, `node_modules`, virtualenvs and caches are skipped).

Files are classified as `config`, `unit`, `cron`, `firewall`, `network`, `launchd` or `include`. Cron, firewall, network and launchd files are gated by switches. Never copied: `machine-id`, `passwd`/`shadow`/`group`, `fstab`, `crypttab`, `hostname` and similar host-identity files. Limits: 1 MiB per discovered file, 20 MiB per included file, 200 MiB in total.

### Users (`users`)

Regular users (UID range from `/etc/login.defs`), their primary and supplementary groups, shell, home, comment and SSH `authorized_keys`; regular groups and the system groups users belong to. Password hashes are read from `/etc/shadow` only with `--include-secrets`. macOS and Windows users are listed for review.

### Services (`services`)

Enabled or active systemd **services and timers** with their unit file and owning package (used to restart services after their config changed). Runtime-generated units in `/run` and init-system units are skipped. If systemd is not running during the scan (containers), only enablement is recorded so the playbook never stops services by accident. macOS: `brew services`; Windows: running/automatic services (gated).

### Scheduled tasks (`scheduled_tasks`)

Every user's crontab from the spool directory when run as root (otherwise the current user's crontab), `/etc/crontab`, `/etc/cron.d` and the periodic cron directories. Entries from files shipped by a package are not recreated (the package or the changed-config-file copy brings them). macOS launchd and Windows Task Scheduler entries are listed for review.

### Docker (`docker`)

Containers via the Docker SDK or, if it is not installed, `docker inspect`. Captured: image, state, restart policy, published ports (incl. host IP and UDP), named volumes and bind mounts (read-only kept), user-defined networks or network mode, environment (values that the image already sets are dropped), command/entrypoint overrides, user, privileged, capabilities and devices. Containers that belong to a Compose project are handled by the Compose section. Images without a registry digest are treated as locally built and gated by `local_images`.

### Compose (`deployments`)

Projects from `docker compose ls` plus a search below `/opt`, `/srv`, `/home`, `/root`, `/docker`, `/var/lib` (macOS: `/Users`, `/opt`, `/usr/local`; Windows: `C:\Docker`, `C:\Projects`, the user profile). The project directory is copied without data folders (`data`, `db`, `volumes`, `postgres`, `uploads`, `logs`, …); `.env` files count as secrets.

### Network (`network`)

Linux: `ip`, `resolvectl`/`/etc/resolv.conf`, NetworkManager via `nmcli`. macOS: `networksetup`. Windows: `Get-NetIPConfiguration`. NetworkManager connections become `community.general.nmcli` tasks behind the `network` switch.

---

## Generated Output

| File | Description |
|---|---|
| `<host>_playbook.yml` | The playbook |
| `inventory.ini` | Local or SSH inventory (`ansible_shell_type=powershell` for Windows over SSH) |
| `requirements.yml` | Collections the playbook uses |
| `files/<host>/…` | Captured files at their original paths |
| `<host>_secrets.yml` | Secret values (Docker env, password hashes), mode 600; only written when needed |
| `<host>_scan.json` | Raw snapshot (mode 600) for `verify`, `diff` and `generate` |
| `<host>_README.md` | Review checklist and apply commands |
| `replibook-review.json` | Sections, safety classes, backup notes, items needing manual work |
| `.gitignore` | Ignores secrets, snapshots and — with `--include-secrets` — `files/` |

### Playbook layout

```yaml
- name: Replibook — Reproduce web01
  hosts: replibook
  become: true
  gather_facts: true
  vars_files: [web01_secrets.yml]      # only when secrets exist
  vars:
    replibook_source_family: Debian
    replibook_hostname: web01
    replibook_apply_network: false     # switches, see below
    ...
  tasks:
    - name: Pre-flight checks          # tags: always
    - name: Review summary             # tags: always, review
    - name: System                     # tags: system
    - name: Package repositories       # tags: repositories, packages
    - name: Packages                   # tags: packages
    - name: Users and groups           # tags: users
    - name: Configuration files        # tags: config_files
    - name: Run handlers for changed configuration
    - name: Services                   # tags: services
    - name: Scheduled tasks            # tags: scheduled_tasks
    - name: Docker                     # tags: docker
    - name: Network                    # tags: network
  handlers:
    - Reload systemd / Apply sysctl settings / Restart <service>
```

### Safety classes

- `high` — usually safe to automate after normal review
- `medium` — can affect availability or host identity
- `review` — check paths, users, secrets and data first
- `danger` — disabled until explicitly enabled (network)

---

## Applying the Playbook

```bash
replibook apply web01_playbook.yml --check --diff          # dry run with file diffs
replibook apply web01_playbook.yml -K                      # ask for the sudo password
replibook apply web01_playbook.yml --tags packages,users   # only some sections
replibook apply web01_playbook.yml --skip-tags docker
replibook apply web01_playbook.yml --enable scheduled_tasks,firewall
replibook apply web01_playbook.yml --disable hostname      # keep the target's hostname
replibook apply web01_playbook.yml --ask-vault-pass        # encrypted secrets file
replibook apply web01_playbook.yml -e replibook_strict_os_check=false
```

`apply` looks for `inventory.ini` next to the playbook when none is given, offers to install `ansible-core` and the collections from `requirements.yml`, detects vault-encrypted secrets files, shows a summary and asks for confirmation (`--yes` skips it).

Network and firewall changes need a second confirmation; non-interactive runs require `--confirm-network-changes`. Playbooks that were not generated by Replibook are checked heuristically for network changes.

Plain Ansible works too:

```bash
ansible-galaxy collection install -r requirements.yml
ansible-playbook -i inventory.ini web01_playbook.yml -K -e replibook_apply_scheduled_tasks=true
```

### Switches

| Variable | Default | `apply` flag |
|---|---|---|
| `replibook_apply_network` | `false` | `--enable network` |
| `replibook_apply_firewall` | `false` | `--enable firewall` |
| `replibook_apply_scheduled_tasks` | `false` | `--enable scheduled_tasks` |
| `replibook_apply_local_images` | `false` | `--enable local_images` |
| `replibook_apply_windows_changes` | `false` | `--enable windows` |
| `replibook_set_hostname` | `true` | `--disable hostname` |
| `replibook_set_passwords` | `true` | `--disable passwords` |
| `replibook_preserve_ids` | `true` | `--disable preserve_ids` |
| `replibook_strict_os_check` | `true` | `--disable os_check` |

---

## Verify and Drift

After applying, copy `<host>_scan.json` to the new machine and run:

```bash
sudo replibook verify web01_scan.json
sudo replibook verify web01_scan.json --json            # machine-readable
sudo replibook verify web01_scan.json --strict-versions # also compare package versions
```

`verify` scans the machine with the modules from the snapshot (network excluded) and reports missing packages, repositories, files, users, group memberships, SSH keys, services, cron jobs, containers and Compose projects, plus content differences of captured files. Exit code 1 means something is missing or different.

Track drift over time with snapshots:

```bash
sudo replibook scan --profile rebuild --save-snapshot snapshots/web01-$(date +%F).json
replibook diff snapshots/web01-2026-01-01.json snapshots/web01-2026-02-01.json
```

---

## Secrets

- Secret **files** are detected by name (`*.key`, `*.pem`, `.env`, `*secret*`, `id_*`, …), location (`/etc/ssl/private`, NetworkManager connections, Let's Encrypt, `/root/.ssh`) and content (private key blocks, `password=`/`token:`-style assignments). They are skipped unless `--include-secrets` is used and are listed as manual work.
- **Password hashes** are only read with `--include-secrets`; they go to `<host>_secrets.yml` and are set for new users only (`update_password: on_create`).
- **Docker environment values** whose names look like secrets (`*PASSWORD*`, `*TOKEN*`, `*_KEY`, `DATABASE_URL`, …) are moved to `<host>_secrets.yml`; tasks using them run with `no_log`.
- Encrypt the secrets file before sharing: `ansible-vault encrypt web01_secrets.yml`. `apply` notices the encryption and asks for the vault password.
- Snapshots and secrets files are written with mode 600 and listed in the generated `.gitignore`.

---

## Windows Desktop App

The desktop app is a frontend over the same scanner, generator and apply workflow:

- scan profiles and modules, output folder, local or SSH target
- extra paths and the *include secrets* option
- applying through `wsl ansible-playbook` (default on Windows) or any Ansible command, with dry run, sudo password prompt and the optional switches
- network/firewall changes require an explicit console-access confirmation

Windows programs without a reliable unattended installer stay review output; winget installs, service changes and hostname changes are gated by `--enable windows`.

---

## Operational Boundaries

- Replibook recreates configuration, not data. Databases, Docker volumes, bind-mounted data, uploads and home directories need your backup tool.
- Source and target should run the same OS family and, ideally, the same release. Third-party repositories contain release codenames.
- Packages installed from local files, versioned kernels, AUR packages and locally built images cannot be reinstalled automatically and are listed as manual work.
- Custom entries in `/etc/apt/sources.list`, files outside the scanned locations, and anything in home directories are only copied when you pass them with `--include-path`.
- Windows support is review-first.
- The `apply` command is a wrapper around `ansible-playbook`; review the playbook before running it.

---

## Troubleshooting

### `command not found: replibook` after install

Run `pipx ensurepath` and restart the shell. For `sudo`, use `sudo "$(command -v replibook)"` — sudo does not search `~/.local/bin`.

### Many files are listed as "not readable"

Run the scan as root (`sudo`). Without root, files such as `/etc/sudoers.d/*`, other users' crontabs and their `authorized_keys` cannot be read.

### Permission denied on the Docker socket

Run with `sudo` or add your user to the `docker` group (`sudo usermod -aG docker $USER`, then log in again).

### The pre-flight check fails

The target's OS family differs from the source. Use a matching OS, or pass `-e replibook_strict_os_check=false` if you know what you are doing.

### Some packages could not be installed

The package section reports the names it could not install. Typical causes: a repository that was not captured, a package name that does not exist on the target release, or a local `.deb`.

### A service is reported as missing on the target

Its package was not installed (see the package report) or its unit file was not captured (`config_files` module not selected).

### `remote-scan` fails

Check `ssh HOST python3 --version` (3.9+ needed) and that your user may run `sudo`. Use `--no-sudo` for a scan without root rights.

### `brew services list` is empty on macOS

That is normal if no services were started with `brew services start <name>`.
