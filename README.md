<div align="center">

# Replibook

**Scan a server. Generate an Ansible playbook. Set it up again anywhere.**

[![Version](https://img.shields.io/badge/version-1.2.0-6366f1)](https://github.com/AlexRosbach/Replibook/releases/tag/v1.2.0)
[![CI](https://github.com/AlexRosbach/Replibook/actions/workflows/ci.yml/badge.svg)](https://github.com/AlexRosbach/Replibook/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-0ea5e9)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows%20App-22c55e)](docs/documentation.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e)](LICENSE)
[![Follow on X](https://img.shields.io/badge/X-@itneedtoknow-000000)](https://x.com/itneedtoknow)

Replibook takes a snapshot of how a machine is set up — repositories, packages, changed configuration files, users, services, cron jobs, Docker containers and Compose projects — and turns it into a self-contained Ansible bundle that rebuilds the same setup on a fresh host.

Project updates, release notes, and occasional build notes are posted on [X / @itneedtoknow](https://x.com/itneedtoknow).

Works on **Linux** (apt, dnf, pacman + systemd), **macOS** (Homebrew) and **Windows** (winget, Chocolatey, services and scheduled tasks as review-first inventory). The Windows desktop app provides a branded UI for creating and applying playbooks through an Ansible-capable backend such as WSL.

<img src="replibook/assets/replibook-logo-light.png" alt="Replibook logo" width="520">

</div>

> [!IMPORTANT]
> Replibook recreates **configuration**, not **data**. It does not back up databases, Docker volumes, uploads or home directories — handle data with your backup tool and restore it after the playbook ran.
>
> Secret files (private keys, `.env`, Wi-Fi profiles) and password hashes are skipped unless you pass `--include-secrets`. Docker environment values that look like secrets are moved into a separate `<host>_secrets.yml` (mode 600). Review the bundle before committing or sharing it.

---

## The rebuild workflow

```bash
# 1. On the old machine (or remotely, see below): scan everything needed for a rebuild
sudo replibook scan --profile rebuild --target-connection ssh --target-host NEW_HOST --target-user admin

# 2. Read playbooks/<host>_README.md and the "needs manual work" list, then dry-run
replibook apply playbooks/<host>_playbook.yml --inventory playbooks/inventory.ini --check

# 3. Apply to the new machine
replibook apply playbooks/<host>_playbook.yml --inventory playbooks/inventory.ini --ask-become-pass

# 4. On the new machine: check that nothing is missing
sudo replibook verify <host>_scan.json
```

Scanning a server you only reach over SSH? Nothing has to be installed there:

```bash
replibook remote-scan old-server.example.com --user admin --target-host new-server.example.com
```

Replibook copies a small standard-library-only scan agent to the server, runs it (with `sudo`), fetches the snapshot, removes the agent again and generates the bundle locally.

---

## What gets captured

| Area | Linux | macOS | Windows |
|---|---|---|---|
| **System** | hostname, timezone, locale, distribution | hostname, timezone, locale | hostname, timezone, locale (review) |
| **Repositories** | third-party apt sources + keyrings + pinning, dnf `.repo` files + GPG keys, Flatpak remotes | Homebrew taps | – |
| **Packages** | manually installed apt / dnf / pacman packages, snap, flatpak, pipx, global npm | Homebrew formulas + casks, Mac App Store, pipx, npm | winget, Chocolatey, registry inventory (review) |
| **Config files** | changed package config files (dpkg/rpm/pacman), local systemd units + drop-ins, admin-written files in `/etc` (sudoers.d, nginx/apache sites, sysctl.d, logrotate.d, fail2ban, postfix, …), `--include-path` | third-party LaunchAgents/Daemons, `--include-path` | `--include-path` |
| **Users** | regular users, groups, shells, SSH `authorized_keys`, password hashes (opt-in) | users + SSH keys (review) | local users (review) |
| **Services** | enabled/active systemd services **and timers** | `brew services` | services (gated) |
| **Scheduled tasks** | every user's crontab, `/etc/cron.d`, cron scripts | crontab, launchd | Task Scheduler (review) |
| **Docker** | containers with image, ports, named volumes, binds, networks, env, command, capabilities, devices | same | same |
| **Compose** | project directories incl. compose files and small config files (data dirs skipped) | same | same |
| **Network** | interfaces, gateway, DNS, NetworkManager (gated) | `networksetup` (review) | `Get-NetIPConfiguration` (review) |

Anything Replibook cannot recreate automatically — locally installed `.deb` files, versioned kernels, skipped secret files, locally built images — is listed under **"needs manual work"** in the terminal, in the playbook output and in `<host>_README.md`.

---

## The generated bundle

```
playbooks/
├── web01_playbook.yml      # the playbook (tagged sections, switches in vars)
├── inventory.ini           # local or SSH target
├── requirements.yml        # Ansible collections it needs
├── files/web01/…           # captured config files, units, repo keys, Compose projects
├── web01_secrets.yml       # secret values (only if any), mode 600 — encrypt with ansible-vault
├── web01_scan.json         # raw snapshot for verify/diff, mode 600
├── web01_README.md         # review checklist and apply commands
├── replibook-review.json   # safety review of every section
└── .gitignore              # keeps secrets and snapshots out of git
```

The playbook runs in a safe order: pre-flight checks → system → repositories → packages → users → config files (with handlers that reload systemd / restart services whose config changed) → services → cron → Docker → network.

Robustness built in:

- **Pre-flight check** stops when the target's OS family differs from the source and warns about a different release.
- **Packages** install in one transaction and fall back to one-by-one, reporting what could not be installed instead of aborting.
- **Services/timers** that do not exist on the target are skipped and reported.
- **Users** keep their UID/GID only if the ID is free on the target (fresh cloud images already use 1000).
- **SSH keys** are added, never replaced — you cannot lock yourself out.
- **sudoers** and `sshd_config` are validated before they are written.
- Scanned text that contains `{{ }}` is marked `!unsafe` so Ansible does not template it.

### Switches

Risky parts are present but off until you enable them:

| Switch | Default | Enable / disable |
|---|---|---|
| Network configuration (netplan, NetworkManager, `/etc/hosts`) | off | `--enable network` |
| Firewall rules (ufw, nftables, iptables, firewalld) | off | `--enable firewall` |
| Cron jobs, cron scripts, launchd jobs | off | `--enable scheduled_tasks` |
| Containers with locally built images | off | `--enable local_images` |
| Windows hostname / services / winget installs | off | `--enable windows` |
| Set hostname | on | `--disable hostname` |
| Set captured password hashes | on | `--disable passwords` |
| Keep UID/GID numbers | on | `--disable preserve_ids` |

---

## Quick start

### 1. Install

```bash
pipx install git+https://github.com/AlexRosbach/Replibook.git@v1.2.0
```

> No `pipx`? Install it once: `brew install pipx` (macOS) or `apt install pipx` (Linux).
> For the desktop app on Linux/macOS use `pipx install "replibook[gui] @ git+https://github.com/AlexRosbach/Replibook.git@v1.2.0"`.

### 2. Run it

```bash
sudo replibook
```

The wizard asks whether to scan this machine, apply a playbook or scan another machine over SSH, then guides you through profile, secrets, extra paths and the target host. Running with `sudo` lets Replibook read root-only config files and other users' crontabs.

> If `sudo replibook` says *command not found* (pipx installs to `~/.local/bin`, which `sudo` does not search), use `sudo "$(command -v replibook)"`.

### 3. Apply it

```bash
replibook apply playbooks/myserver_playbook.yml --inventory playbooks/inventory.ini --check
replibook apply playbooks/myserver_playbook.yml --inventory playbooks/inventory.ini --install-deps -K
```

If Ansible or a collection is missing, Replibook offers to install it. Encrypted secrets files are detected automatically.

---

## Common commands

```bash
replibook                                   # guided wizard
replibook profiles                          # list scan profiles
replibook modules                           # list scanner modules

# Scan this machine
sudo replibook scan --profile rebuild
sudo replibook scan --profile role --exclude-sections network
sudo replibook scan --modules packages,config_files,services
sudo replibook scan --profile rebuild --include-path /opt/myapp/config --include-path /home/alice/.bashrc
sudo replibook scan --profile rebuild --include-secrets          # bundle becomes sensitive!

# Target another machine
sudo replibook scan --profile rebuild \
  --target-connection ssh --target-host 192.0.2.50 --target-user ubuntu --target-key ~/.ssh/id_ed25519 \
  --target-hostname web02

# Remote scan without installing anything there
replibook remote-scan old.example.com --user admin --target-host new.example.com
replibook remote-scan old.example.com --no-generate --snapshot old.json

# Generate (again) from a snapshot
replibook generate old.json --output ./playbooks --target-connection ssh --target-host new.example.com

# Apply
replibook apply playbooks/web01_playbook.yml --check --diff
replibook apply playbooks/web01_playbook.yml -K --tags packages,config_files
replibook apply playbooks/web01_playbook.yml -K --enable scheduled_tasks,firewall
replibook apply playbooks/web01_playbook.yml --ask-vault-pass

# After applying / drift
sudo replibook verify playbooks/web01_scan.json
replibook diff before.json after.json
```

---

## Scan profiles

| Profile | Use it for |
|---|---|
| `rebuild` | **Setting a machine up again** — everything incl. containers and Compose projects |
| `role` | Default in the wizard: configured server/workstation without containers |
| `web_server`, `database_server`, `terminal_server`, `workstation`, `automation_node`, `container_host` | Role-oriented subsets |
| `full` | Audit everything |

---

## Documentation

- [Extended documentation](docs/documentation.md)
- [Knowledge Base / FAQ](docs/knowledgebase.md)
- [Changelog](CHANGELOG.md)
- [Report a bug](../../issues/new?template=bug_report.yml)

---

## Architecture

```
replibook/
├── scanner/          # One module per area (packages, config_files, users, services, ...)
├── models/           # Dataclasses + snapshot (de)serialization
├── generator/        # Bundle writer, YAML dumper, Jinja2 templates
├── utils/            # OS detection, file capture, package ownership
├── scan.py           # Runs scanners (stdlib only)
├── agent.py          # Stdlib-only entry point used by remote-scan
├── remote.py         # SSH/SCP remote scan
├── apply.py          # ansible-playbook wrapper
├── verify.py         # Snapshot vs. host comparison
└── gui/              # Desktop app (optional extra)
```

The scanners, models and agent only use the Python standard library, so a remote host needs nothing but `python3` (3.9+).

**Dependencies:** Python 3.10+, Typer, Rich, questionary, Jinja2, PyYAML, docker-py (optional at runtime; the Docker CLI is used as fallback). Desktop app: CustomTkinter (`.[gui]`).

---

## Contributing

```bash
pip install -e ".[dev]"
ruff check .
pytest
```

Bug reports, feature requests and questions are welcome via [GitHub Issues](../../issues).
Please use the provided issue templates — blank issues are disabled.

Security vulnerabilities should be reported via [GitHub Security Advisories](../../security/advisories/new).

---

## License

MIT License — see [LICENSE](LICENSE) for details.
