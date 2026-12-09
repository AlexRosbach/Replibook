# Replibook Knowledge Base

This page collects common setup issues, generated-playbook warnings, and operating notes.

## How do I move a server to a new machine?

```bash
replibook remote-scan old-server --user admin --target-host new-server
replibook apply playbooks/old-server_playbook.yml --check
replibook apply playbooks/old-server_playbook.yml -K
# restore your data backups, then on the new server:
sudo replibook verify old-server_scan.json
```

See [Rebuilding a machine step by step](documentation.md#rebuilding-a-machine-step-by-step).

## What does Replibook not copy?

Data. Databases, Docker volumes, bind-mounted data folders, uploads and home directories need a separate backup and restore. Use `--include-path` for individual files or folders you want inside the bundle (dotfiles, application config).

## Generated bundles may contain secrets

**Symptom:** the bundle contains private data such as Docker environment values, keys or password hashes.

**Meaning:** Replibook reads Docker metadata (which stores environment values in plain text) and, with `--include-secrets`, secret files and password hashes.

**What Replibook does:**

- Secret files are skipped by default and listed as manual work.
- Docker environment values that look like secrets are moved to `<host>_secrets.yml` (mode 600, git-ignored).
- Snapshots are written with mode 600 and git-ignored.

**What you should do:** encrypt `<host>_secrets.yml` with `ansible-vault encrypt`, review `files/` before committing, and keep bundles made with `--include-secrets` out of shared repositories.

## `command not found: replibook` after installation

Run `pipx ensurepath` and restart the shell. If installed with plain `pip`, make sure the Python user scripts directory is on `PATH`. With sudo use `sudo "$(command -v replibook)"`.

## Docker scanning returns no containers

Check whether Docker is installed and reachable from the current user (`docker ps`). On Linux, run Replibook with access to the Docker socket (sudo or the `docker` group).

## Package scanner returns empty

- **Linux:** Replibook supports apt/dpkg, dnf/rpm and pacman. Other package managers (zypper, apk) are not supported yet.
- **macOS:** only Homebrew (and `mas`) are scanned.

## All apt packages show up as "local"

That happens when apt's package lists were deleted (common in container images). Replibook only trusts the `local` flag when `/var/lib/apt/lists` contains index files; run `sudo apt update` before scanning if you see this with an older version.

## Generated playbook fails on another OS

Replibook generates OS-specific tasks and stops early in the pre-flight check when the OS family differs. Generate and apply within the same OS family, ideally the same release.

## Services are not stopped/started as on the source

If systemd was not running during the scan (for example inside a container), Replibook only records whether services are enabled and does not enforce running/stopped states.

## Version tags

The repository uses semantic version tags. `v1.0.0` is the initial public baseline, `v1.0.1` added guided apply and target configuration, `v1.1.0` the guided scan, Windows desktop app and commander workflow, and `v1.2.0` full host reproduction (config files, repositories, users, remote scan, verify).
