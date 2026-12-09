"""Turn scan results into a self-contained Ansible bundle.

Output (all in the output directory):
  <host>_playbook.yml     the playbook
  inventory.ini           target inventory
  requirements.yml        Ansible collections the playbook needs
  <host>_secrets.yml      secret values (Docker env, password hashes), mode 0600
  files/<host>/...        captured files (config files, units, repos, compose projects)
  <host>_README.md        how to review and apply the bundle
  .gitignore              keeps secrets and snapshots out of git
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import socket
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from jinja2 import Environment, FileSystemLoader

from replibook.generator.yaml_dump import Unsafe, dump, unsafe
from replibook.models.scan_result import FileInfo
from replibook.models.serialization import get_meta
from replibook.review import build_review_report
from replibook.utils import detect_os
from replibook.version import __version__

SECRET_ENV_PATTERN = re.compile(
    r"(PASS|PASSWD|PASSWORD|SECRET|TOKEN|API_?KEY|PRIVATE|CREDENTIAL|AUTH|_KEY$|^KEY$|DSN|DATABASE_URL|CONNECTION_STRING|SALT)",
    re.IGNORECASE,
)

# Optional, potentially disruptive parts of the playbook. Each one is a boolean
# play variable that can be switched on with `replibook apply --enable <name>`.
GATES = {
    "network": ("replibook_apply_network", False, "Network interfaces, /etc/hosts, netplan and NetworkManager files"),
    "firewall": ("replibook_apply_firewall", False, "ufw / nftables / iptables / firewalld rules"),
    "scheduled_tasks": ("replibook_apply_scheduled_tasks", False, "Cron jobs, cron scripts and launchd jobs"),
    "local_images": ("replibook_apply_local_images", False, "Containers whose image was built locally (not in a registry)"),
    "windows": ("replibook_apply_windows_changes", False, "Windows hostname, timezone, services and winget installs"),
    "hostname": ("replibook_set_hostname", True, "Set the target hostname to the source hostname"),
    "passwords": ("replibook_set_passwords", True, "Set captured password hashes for new users"),
    "preserve_ids": ("replibook_preserve_ids", True, "Keep the source UID/GID numbers for users and groups"),
}

_KIND_GATE = {
    "network": "replibook_apply_network",
    "firewall": "replibook_apply_firewall",
    "cron": "replibook_apply_scheduled_tasks",
    "launchd": "replibook_apply_scheduled_tasks",
}

_KIND_TITLES = {
    "config": "configuration file",
    "unit": "systemd unit",
    "cron": "cron file",
    "launchd": "launchd job",
    "firewall": "firewall rules",
    "network": "network file",
    "include": "included file",
    "compose": "Compose project file",
    "repo": "repository source",
    "repo_key": "repository key",
}

# Config path prefix -> service names that read it (first one present in the scan wins).
_PATH_SERVICES = (
    ("/etc/nginx/", ("nginx",)),
    ("/etc/apache2/", ("apache2",)),
    ("/etc/httpd/", ("httpd",)),
    ("/etc/caddy/", ("caddy",)),
    ("/etc/haproxy/", ("haproxy",)),
    ("/etc/ssh/sshd_config", ("ssh", "sshd")),
    ("/etc/docker/", ("docker",)),
    ("/etc/containerd/", ("containerd",)),
    ("/etc/fail2ban/", ("fail2ban",)),
    ("/etc/postfix/", ("postfix",)),
    ("/etc/mysql/", ("mysql", "mariadb")),
    ("/etc/postgresql/", ("postgresql",)),
    ("/etc/redis/", ("redis-server", "redis")),
    ("/etc/samba/", ("smbd",)),
    ("/etc/chrony", ("chrony", "chronyd")),
    ("/etc/rsyslog", ("rsyslog",)),
    ("/etc/systemd/journald.conf", ("systemd-journald",)),
    ("/etc/php/", ()),  # php-fpm services are matched by prefix below
)

DEFAULT_COLLECTIONS = ("ansible.posix", "community.general", "community.docker")


@dataclass
class TargetConfig:
    name: str
    connection: str = "local"
    host: str | None = None
    user: str | None = None
    port: int | None = None
    identity_file: str | None = None
    shell_type: str | None = None  # "powershell" for Windows over SSH

    def inventory_line(self) -> str:
        if self.connection == "local":
            return f"{self.name} ansible_connection=local"

        parts = [self.name]
        if self.host:
            parts.append(f"ansible_host={self.host}")
        if self.user:
            parts.append(f"ansible_user={self.user}")
        if self.port:
            parts.append(f"ansible_port={self.port}")
        if self.identity_file:
            parts.append(f"ansible_ssh_private_key_file={self.identity_file}")
        if self.shell_type:
            parts.append(f"ansible_shell_type={self.shell_type}")
        return " ".join(parts)


def _attr(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _q(value: str) -> str:
    """Quote a value for use inside a Jinja expression."""
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def bundle_relpath(path: str) -> str:
    """Map an absolute source path to a relative path inside files/<host>/."""
    if re.match(r"^[A-Za-z]:[\\/]", path):
        win = PureWindowsPath(path)
        return "/".join([win.drive.rstrip(":")] + list(win.parts[1:]))
    return str(PurePosixPath(path)).lstrip("/")


def cap_list(items: list[str], limit: int = 60) -> list[str]:
    if len(items) <= limit:
        return list(items)
    return list(items[:limit]) + [f"... and {len(items) - limit} more (see replibook-review.json)"]


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "host"


class PlaybookGenerator:
    def __init__(
        self,
        scan_results: dict,
        output_dir: str,
        target: TargetConfig | None = None,
        use_become: bool | None = None,
        target_hostname: str | None = None,
    ):
        self.scan_results = scan_results
        self.output_dir = Path(output_dir)
        self.target = target
        self.use_become = use_become
        self.target_hostname = target_hostname
        self.review_report_path: str | None = None
        self.secrets: dict[str, Any] = {}
        self.handlers: dict[str, dict] = {}
        self.collections: set[str] = set()
        self.written_files: list[Path] = []
        frozen_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        frozen_template_dir = frozen_root / "replibook" / "generator" / "templates"
        template_dir = frozen_template_dir if frozen_template_dir.exists() else Path(__file__).parent / "templates"
        self.env = Environment(
            loader=FileSystemLoader(str(template_dir)),
            trim_blocks=True,
            lstrip_blocks=True,
            keep_trailing_newline=True,
            autoescape=False,
        )

        meta = get_meta(scan_results)
        system = next(iter(scan_results.get("system") or []), None)
        self.system = system
        self.host_os = meta.get("host_os") or detect_os()
        self.hostname = meta.get("hostname") or _attr(system, "hostname", "") or socket.gethostname()
        self.host_slug = safe_name(self.hostname)
        self.os_family = _attr(system, "os_family", "") or (meta.get("system") or {}).get("os_family", "")
        if not self.os_family:
            self.os_family = {"macos": "Darwin", "windows": "Windows"}.get(self.host_os, "")
        self.include_secrets = bool(meta.get("include_secrets"))
        self.windows = self.host_os == "windows"

    # ── public API ────────────────────────────────────────────────────────

    @property
    def playbook_path(self) -> Path:
        return self.output_dir / f"{self.host_slug}_playbook.yml"

    @property
    def secrets_path(self) -> Path:
        return self.output_dir / f"{self.host_slug}_secrets.yml"

    @property
    def snapshot_path(self) -> Path:
        return self.output_dir / f"{self.host_slug}_scan.json"

    @property
    def files_dir(self) -> Path:
        return self.output_dir / "files" / self.host_slug

    def generate(self) -> tuple[str, str]:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        if self.files_dir.exists():
            shutil.rmtree(self.files_dir)

        use_become = self.use_become if self.use_become is not None else self.host_os == "linux"
        sections = self._build_sections()
        handlers = list(self.handlers.values())

        play_vars = self._play_vars()
        header: dict[str, Any] = {
            "name": f"Replibook — Reproduce {self.hostname}",
            "hosts": "replibook",
            "become": use_become,
            "gather_facts": True,
        }
        if self.secrets:
            header["vars_files"] = [self.secrets_path.name]
        header["vars"] = play_vars

        template = self.env.get_template("site.yml.j2")
        playbook = template.render(
            version=__version__,
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            hostname=self.hostname,
            host_os=self.host_os,
            distribution=self._distribution_label(),
            playbook_name=self.playbook_path.name,
            play_header=dump([header]).rstrip("\n"),
            sections=[
                {"title": title, "comment": comment, "yaml": dump(tasks, indent=4).rstrip("\n")}
                for title, comment, tasks in sections
                if tasks
            ],
            handlers_yaml=dump(handlers, indent=4).rstrip("\n") if handlers else "",
            gates=GATES,
        )

        self.playbook_path.write_text(playbook, encoding="utf-8")
        self._write_secrets()
        self._write_requirements()
        inventory_file = self._write_inventory()
        self._write_readme()
        self._write_gitignore()
        return str(self.playbook_path), str(inventory_file)

    # ── vars ──────────────────────────────────────────────────────────────

    def _distribution_label(self) -> str:
        if self.system is None:
            return self.host_os
        parts = [_attr(self.system, "distribution", ""), _attr(self.system, "distribution_version", "")]
        release = _attr(self.system, "distribution_release", "")
        label = " ".join(part for part in parts if part)
        return f"{label} ({release})" if release else (label or self.host_os)

    def _play_vars(self) -> dict[str, Any]:
        timezone = _attr(self.system, "timezone", "") if self.system is not None else ""
        locale = _attr(self.system, "locale", "") if self.system is not None else ""
        variables: dict[str, Any] = {
            "replibook_generated": True,
            "replibook_version": __version__,
            "replibook_source_host": self.hostname,
            "replibook_source_os": self.host_os,
            "replibook_source_family": self.os_family,
            "replibook_source_distribution": self._distribution_label(),
            "replibook_source_release": _attr(self.system, "distribution_release", "") if self.system is not None else "",
            "replibook_files": "{{ playbook_dir }}/files/" + self.host_slug,
            "replibook_hostname": self.target_hostname or self.hostname,
            "replibook_timezone": timezone,
            "replibook_locale": locale,
            "replibook_strict_os_check": True,
        }
        for _, (var, default, _description) in GATES.items():
            variables[var] = default
        return variables

    # ── sections ──────────────────────────────────────────────────────────

    def _build_sections(self) -> list[tuple[str, str, list[dict]]]:
        r = self.scan_results
        sections = [
            ("Pre-flight checks", "Stops early when the target does not match the source OS family.", self._preflight()),
            ("Review summary", "Read this output before trusting the run.", self._review_tasks()),
        ]
        if "system" in r:
            sections.append(("System", "Hostname, timezone and locale.", self._system_tasks()))
        if "repositories" in r:
            sections.append(("Package repositories", "Must exist before packages from them can be installed.", self._repository_tasks()))
        if "packages" in r:
            sections.append(("Packages", "Installs in bulk and falls back to one-by-one so one missing package does not stop the run.", self._package_tasks()))
        if "users" in r or "groups" in r:
            sections.append(("Users and groups", "Passwords are only set when the scan used --include-secrets.", self._user_tasks()))
        if "config_files" in r:
            sections.append(("Configuration files", "Copied from files/ next to this playbook. Network, firewall and cron files are gated.", self._config_file_tasks()))
            sections.append(("Apply configuration changes", "Restarts services whose configuration changed before services are enforced.", [
                {"name": "Run handlers for changed configuration", "ansible.builtin.meta": "flush_handlers"},
            ]))
        if "services" in r:
            sections.append(("Services", "Units that do not exist on the target are skipped and reported.", self._service_tasks()))
        if "scheduled_tasks" in r:
            sections.append(("Scheduled tasks", "Disabled unless replibook_apply_scheduled_tasks is true.", self._scheduled_tasks()))
        if "docker" in r or "deployments" in r:
            sections.append(("Docker", "Requires Docker on the target (installed by the packages section when it was on the source).", self._docker_tasks()))
        if "network" in r:
            sections.append(("Network", "Disabled unless replibook_apply_network is true.", self._network_tasks()))
        return sections

    def _block(self, name: str, tasks: list[dict], tags: list[str], when: str | None = None) -> dict:
        block: dict[str, Any] = {"name": name, "tags": tags}
        if when:
            block["when"] = when
        block["block"] = tasks
        return block

    def _preflight(self) -> list[dict]:
        tasks: list[dict] = []
        if self.os_family:
            tasks.append({
                "name": "Check that the target has the same OS family as the source",
                "ansible.builtin.assert": {
                    "that": ["ansible_facts.os_family == replibook_source_family"],
                    "fail_msg": (
                        "This playbook was generated on {{ replibook_source_distribution }} ({{ replibook_source_family }}), "
                        "but the target is {{ ansible_facts.distribution | default('unknown') }} ({{ ansible_facts.os_family | default('unknown') }}). "
                        "Package names and paths will not match. Set replibook_strict_os_check=false to continue anyway."
                    ),
                    "quiet": True,
                },
                "when": "replibook_strict_os_check | bool",
            })
        if self.host_os == "linux" and _attr(self.system, "distribution_release", ""):
            tasks.append({
                "name": "Warn when the target runs a different distribution release",
                "ansible.builtin.debug": {
                    "msg": (
                        "Source release is {{ replibook_source_distribution }}, target is "
                        "{{ ansible_facts.distribution }} {{ ansible_facts.distribution_version }} "
                        "({{ ansible_facts.distribution_release }}). Third-party repositories and pinned package names may not fit."
                    ),
                },
                "when": "ansible_facts.distribution_release | default('') != replibook_source_release",
            })
        return [self._block("Pre-flight checks", tasks, ["always"])] if tasks else []

    def _review_tasks(self) -> list[dict]:
        report = build_review_report(self.scan_results)
        tasks: list[dict] = [{
            "name": "Show Replibook safety summary",
            "ansible.builtin.debug": {
                "msg": [f"{s['label']}: {s['count']} item(s), safety={s['safety']} — {s['reason']}" for s in report["sections"]]
                or ["No scanner modules were selected."],
            },
        }]
        if report["backup_hints"]:
            tasks.append({"name": "Show backup and migration notes", "ansible.builtin.debug": {"msg": report["backup_hints"]}})
        if report["not_reproducible"]:
            tasks.append({
                "name": "Show items that need manual work",
                "ansible.builtin.debug": {"msg": unsafe(cap_list(report["not_reproducible"]))},
            })
        if self.review_report_path:
            tasks.append({
                "name": "Point to the detailed review report",
                "ansible.builtin.debug": {"msg": f"Detailed Replibook review report: {self.review_report_path}"},
            })
        return [self._block("Review summary", tasks, ["always", "review"])]

    # ── system ────────────────────────────────────────────────────────────

    def _system_tasks(self) -> list[dict]:
        if self.system is None:
            return []
        timezone = _attr(self.system, "timezone", "")
        locale = _attr(self.system, "locale", "")
        if self.windows:
            self.collections.add("ansible.windows")
            self.collections.add("community.windows")
            tasks = [
                {"name": "Show source Windows system settings", "ansible.builtin.debug": {"msg": {
                    "hostname": self.hostname, "timezone": timezone, "locale": locale}}},
                {"name": "Set Windows hostname", "ansible.windows.win_hostname": {"name": "{{ replibook_hostname }}"},
                 "when": "replibook_set_hostname | bool and replibook_apply_windows_changes | bool"},
            ]
            if timezone:
                tasks.append({"name": "Set Windows timezone", "community.windows.win_timezone": {"timezone": "{{ replibook_timezone }}"},
                              "when": "replibook_apply_windows_changes | bool"})
            return [self._block("System", tasks, ["system"])]

        tasks: list[dict] = [{
            "name": "Set hostname",
            "ansible.builtin.hostname": {"name": "{{ replibook_hostname }}"},
            "when": "replibook_set_hostname | bool and replibook_hostname | length > 0",
        }]
        if timezone:
            tasks.append({
                "name": "Set timezone",
                "community.general.timezone": {"name": "{{ replibook_timezone }}"},
                "when": "replibook_timezone | length > 0",
            })
        if self.host_os == "macos":
            # The play runs without become on macOS (Homebrew refuses root); these need admin rights.
            for task in tasks:
                task["become"] = True
        if self.host_os == "linux" and locale and locale not in {"C", "C.UTF-8", "C.utf8", "POSIX"}:
            tasks.extend([
                {
                    "name": "Generate the source locale",
                    "community.general.locale_gen": {"name": "{{ replibook_locale }}", "state": "present"},
                    "when": "ansible_facts.os_family == 'Debian'",
                },
                {
                    "name": "Set the system locale (Debian family)",
                    "ansible.builtin.lineinfile": {"path": "/etc/default/locale", "regexp": "^LANG=", "line": "LANG={{ replibook_locale }}", "create": True, "mode": "0644"},
                    "when": "ansible_facts.os_family == 'Debian'",
                },
                {
                    "name": "Set the system locale (other systemd distributions)",
                    "ansible.builtin.lineinfile": {"path": "/etc/locale.conf", "regexp": "^LANG=", "line": "LANG={{ replibook_locale }}", "create": True, "mode": "0644"},
                    "when": "ansible_facts.os_family != 'Debian'",
                },
            ])
        return [self._block("System", tasks, ["system"])]

    # ── files ─────────────────────────────────────────────────────────────

    def _write_bundle_file(self, info: Any) -> str:
        """Write captured content into files/<host>/ and return the Ansible src expression."""
        rel = bundle_relpath(_attr(info, "path"))
        target = self.files_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        content = base64.b64decode(_attr(info, "content_b64") or "")
        target.write_bytes(content)
        if _attr(info, "sensitive"):
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
        self.written_files.append(target)
        return "{{ replibook_files }}/" + rel

    def _file_tasks(self, files: list[Any], notify_for: Any = None) -> tuple[list[dict], list[str]]:
        """Return (tasks, skipped messages) that recreate the captured files."""
        tasks: list[dict] = []
        skipped: list[str] = []
        directories: dict[str, dict] = {}
        windows_paths = any(re.match(r"^[A-Za-z]:[\\/]", _attr(f, "path")) for f in files)

        for info in files:
            path = _attr(info, "path")
            if _attr(info, "skipped_reason"):
                skipped.append(f"{path}: {_attr(info, 'skipped_reason')}")
                continue
            if windows_paths:
                continue
            parent = str(PurePosixPath(path).parent)
            if parent not in directories and parent not in {"/", "/etc"}:
                entry = {"path": parent}
                owner = _attr(info, "owner")
                if parent.startswith(("/home/", "/Users/")) and owner and owner != "root":
                    entry["owner"] = owner
                directories[parent] = entry

        if directories:
            tasks.append({
                "name": "Create parent directories",
                "ansible.builtin.file": {
                    "path": "{{ item.path }}",
                    "state": "directory",
                    "owner": "{{ item.owner | default(omit) }}",
                    "mode": "{{ item.mode | default(omit) }}",
                },
                "loop": sorted(directories.values(), key=lambda d: d["path"]),
                "loop_control": {"label": "{{ item.path }}"},
            })

        for info in files:
            if _attr(info, "skipped_reason"):
                continue
            path = _attr(info, "path")
            kind = _attr(info, "kind", "config")
            title = _KIND_TITLES.get(kind, "file")
            gate = _KIND_GATE.get(kind)
            if _attr(info, "link_target"):
                task = {
                    "name": f"Link {title} {path}",
                    "ansible.builtin.file": {"src": _attr(info, "link_target"), "dest": path, "state": "link", "force": True},
                }
            elif windows_paths:
                self.collections.add("ansible.windows")
                task = {
                    "name": f"Copy {title} {path}",
                    "ansible.windows.win_copy": {"src": self._write_bundle_file(info), "dest": path},
                    "when": "replibook_apply_windows_changes | bool",
                }
            else:
                args: dict[str, Any] = {
                    "src": self._write_bundle_file(info),
                    "dest": path,
                    "owner": _attr(info, "owner") or "root",
                    "group": _attr(info, "group") or "root",
                    "mode": _attr(info, "mode") or "0644",
                }
                if path == "/etc/sudoers" or path.startswith("/etc/sudoers.d/"):
                    args["validate"] = "/usr/sbin/visudo -cf %s"
                elif path == "/etc/ssh/sshd_config":
                    args["validate"] = "/usr/sbin/sshd -t -f %s"
                if _attr(info, "sensitive"):
                    args["backup"] = True
                task = {"name": f"Copy {title} {path}", "ansible.builtin.copy": args}
                if _attr(info, "sensitive"):
                    task["no_log"] = True
            if gate and "when" not in task:
                task["when"] = f"{gate} | bool"
            if self.host_os == "macos" and not path.startswith("/Users/"):
                task["become"] = True
            notify = notify_for(info) if notify_for else []
            if notify:
                task["notify"] = notify
            tasks.append(task)
        return tasks, skipped

    def _handler(self, name: str, task: dict) -> str:
        if name not in self.handlers:
            self.handlers[name] = {"name": name, **task}
        return name

    def _notify_for(self, info: Any) -> list[str]:
        path = _attr(info, "path")
        kind = _attr(info, "kind")
        notify: list[str] = []
        if kind == "unit":
            notify.append(self._handler("Reload systemd", {"ansible.builtin.systemd": {"daemon_reload": True}}))
        if path.startswith(("/etc/sysctl.d/", "/etc/sysctl.conf")):
            notify.append(self._handler("Apply sysctl settings", {"ansible.builtin.command": "sysctl --system", "changed_when": True}))
        started = {
            _attr(s, "name"): s
            for s in self.scan_results.get("services") or []
            if _attr(s, "manager") == "systemd"
            and (_attr(s, "state") == "started" or (not _attr(s, "state") and _attr(s, "enabled")))
        }
        names: list[str] = []
        package = _attr(info, "package")
        if package:
            names.extend(name for name, svc in started.items() if _attr(svc, "package") == package and not name.endswith(".timer"))
        for prefix, candidates in _PATH_SERVICES:
            if not path.startswith(prefix):
                continue
            if prefix == "/etc/php/":
                names.extend(name for name in started if re.match(r"php\d+(\.\d+)?-fpm$", name))
            for candidate in candidates:
                if candidate in started:
                    names.append(candidate)
                    break
        for name in sorted(set(names)):
            if name in {"ssh", "sshd"} and kind != "config":
                continue
            notify.append(self._handler(
                f"Restart {name}",
                {"ansible.builtin.service": {"name": name, "state": "restarted"}},
            ))
        return notify

    # ── repositories ──────────────────────────────────────────────────────

    def _repository_tasks(self) -> list[dict]:
        repos = self.scan_results.get("repositories") or []
        if not repos:
            return []
        tasks: list[dict] = []
        release_packages = sorted({_attr(r, "package") for r in repos if _attr(r, "manager") == "dnf" and _attr(r, "package")})
        if release_packages:
            tasks.append({
                "name": "Install repository release packages",
                "ansible.builtin.dnf": {"name": release_packages, "state": "present"},
            })
        files = [f for r in repos if _attr(r, "manager") in {"apt", "dnf"} for f in (_attr(r, "files") or [])]
        file_tasks, skipped = self._file_tasks(files)
        tasks.extend(file_tasks)
        if skipped:
            tasks.append({"name": "Show repository files that were not captured", "ansible.builtin.debug": {"msg": skipped}})
        if any(_attr(r, "manager") == "apt" for r in repos):
            tasks.append({
                "name": "Refresh apt package lists",
                "ansible.builtin.apt": {"update_cache": True},
                "when": "ansible_facts.os_family == 'Debian'",
            })

        taps = [_attr(r, "name") for r in repos if _attr(r, "manager") == "homebrew_tap"]
        if taps:
            tasks.append({"name": "Add Homebrew taps", "community.general.homebrew_tap": {"name": taps, "state": "present"}})

        flatpak = [r for r in repos if _attr(r, "manager") == "flatpak"]
        for repo in flatpak:
            url = _attr(repo, "url", "")
            if _attr(repo, "name") == "flathub" or "flathub.org" in url:
                tasks.append({
                    "name": f"Add Flatpak remote {_attr(repo, 'name')}",
                    "community.general.flatpak_remote": {
                        "name": _attr(repo, "name"),
                        "flatpakrepo_url": "https://dl.flathub.org/repo/flathub.flatpakrepo",
                        "state": "present",
                    },
                })
            else:
                tasks.append({"name": f"Review Flatpak remote {_attr(repo, 'name')}",
                              "ansible.builtin.debug": {"msg": f"Add the Flatpak remote {_attr(repo, 'name')} ({url}) manually."}})
        return [self._block("Package repositories", tasks, ["repositories", "packages"])] if tasks else []

    # ── packages ──────────────────────────────────────────────────────────

    def _install_with_fallback(self, label: str, module: str, names: list[str], extra: dict, when: str | None = None) -> dict:
        """Install a list in one transaction; on failure retry one by one and report failures."""
        var = "replibook_failed_" + re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
        bulk = {"name": f"Install {label}", module: {"name": names, "state": "present", **extra}}
        each = {
            "name": f"Install {label} one by one after a bulk failure",
            module: {"name": "{{ item }}", "state": "present", **{k: v for k, v in extra.items() if k != "update_cache"}},
            "loop": names,
            "register": var,
            "ignore_errors": True,
        }
        report = {
            "name": f"Report {label} that could not be installed",
            "ansible.builtin.debug": {
                "msg": "{{ " + var + ".results | selectattr('failed', 'defined') | selectattr('failed') | map(attribute='item') | list }}",
            },
        }
        block: dict[str, Any] = {"name": f"Install {label}", "block": [bulk], "rescue": [each, report]}
        if when:
            block["when"] = when
        return block

    def _package_tasks(self) -> list[dict]:
        packages = self.scan_results.get("packages") or []
        by_manager: dict[str, list[Any]] = {}
        for package in packages:
            by_manager.setdefault(_attr(package, "manager"), []).append(package)

        def repo_names(manager: str) -> list[str]:
            return [_attr(p, "name") for p in by_manager.get(manager, []) if _attr(p, "source") != "local"]

        tasks: list[dict] = []
        if repo_names("apt"):
            tasks.append(self._install_with_fallback("apt packages", "ansible.builtin.apt", repo_names("apt"), {"update_cache": True}))
        if repo_names("dnf"):
            tasks.append(self._install_with_fallback("dnf packages", "ansible.builtin.dnf", repo_names("dnf"), {}))
        if repo_names("pacman"):
            tasks.append(self._install_with_fallback("pacman packages", "community.general.pacman", repo_names("pacman"), {"update_cache": True}))
        if repo_names("homebrew"):
            tasks.append(self._install_with_fallback("Homebrew formulas", "community.general.homebrew", repo_names("homebrew"), {"update_homebrew": True}))
        if repo_names("homebrew_cask"):
            tasks.append(self._install_with_fallback("Homebrew casks", "community.general.homebrew_cask", repo_names("homebrew_cask"), {}))
        if by_manager.get("mas"):
            tasks.append({
                "name": "Install Mac App Store apps (requires a signed-in App Store account)",
                "community.general.mas": {"id": [int(_attr(p, "name")) for p in by_manager["mas"] if str(_attr(p, "name")).isdigit()], "state": "present"},
                "ignore_errors": True,
            })

        snaps = [p for p in by_manager.get("snap", []) if _attr(p, "source") != "local"]
        if snaps:
            tasks.append({
                "name": "Install snaps",
                "community.general.snap": {
                    "name": "{{ item.name }}",
                    "classic": "{{ item.classic }}",
                    "channel": "{{ item.channel | default(omit, true) }}",
                    "state": "present",
                },
                "loop": [{"name": _attr(p, "name"), "classic": bool(_attr(p, "classic")), "channel": _attr(p, "channel", "")} for p in snaps],
                "loop_control": {"label": "{{ item.name }}"},
                "ignore_errors": True,
            })
        flatpaks = by_manager.get("flatpak", [])
        if flatpaks:
            tasks.append({
                "name": "Install Flatpak apps",
                "community.general.flatpak": {
                    "name": "{{ item.name }}",
                    "remote": "{{ item.remote | default('flathub', true) }}",
                    "method": "{{ 'user' if item.user else 'system' }}",
                    "state": "present",
                },
                "loop": [{"name": _attr(p, "name"), "remote": _attr(p, "channel", ""), "user": _attr(p, "user", "")} for p in flatpaks],
                "loop_control": {"label": "{{ item.name }}"},
                "ignore_errors": True,
            })
        pipx = [p for p in by_manager.get("pipx", []) if _attr(p, "source") != "local"]
        if pipx:
            task = {
                "name": "Install pipx applications",
                "community.general.pipx": {"name": "{{ item.name }}", "state": "install"},
                "loop": [{"name": _attr(p, "name"), "user": _attr(p, "user", "")} for p in pipx],
                "loop_control": {"label": "{{ item.name }}"},
                "ignore_errors": True,
            }
            if self.host_os == "linux":
                task["become_user"] = "{{ item.user | default('root', true) }}"
            tasks.append(task)
        npm = [p for p in by_manager.get("npm", []) if _attr(p, "source") != "local"]
        if npm:
            tasks.append({
                "name": "Install global npm packages",
                "community.general.npm": {"name": "{{ item }}", "global": True, "state": "present"},
                "loop": [_attr(p, "name") for p in npm],
                "ignore_errors": True,
            })
        choco = by_manager.get("chocolatey", [])
        if choco:
            self.collections.add("chocolatey.chocolatey")
            tasks.append({
                "name": "Install Chocolatey packages",
                "chocolatey.chocolatey.win_chocolatey": {"name": [_attr(p, "name") for p in choco], "state": "present"},
                "ignore_errors": True,
            })
        winget = by_manager.get("winget", [])
        if winget:
            self.collections.add("ansible.windows")
            tasks.append({
                "name": "Install winget packages",
                "ansible.windows.win_command": "winget install --id {{ item }} --exact --silent --accept-package-agreements --accept-source-agreements",
                "loop": [_attr(p, "name") for p in winget],
                "register": "replibook_winget",
                "changed_when": "replibook_winget.rc == 0",
                "failed_when": False,
                "when": "replibook_apply_windows_changes | bool",
            })
        registry = by_manager.get("windows_registry", [])
        if registry:
            tasks.append({
                "name": "Review installed Windows programs (registry inventory)",
                "ansible.builtin.debug": {"msg": unsafe([
                    f"{_attr(p, 'name')} {_attr(p, 'version')}".strip() for p in registry
                ])},
            })
        return [self._block("Packages", tasks, ["packages"])] if tasks else []

    # ── users ─────────────────────────────────────────────────────────────

    def _user_tasks(self) -> list[dict]:
        users = self.scan_results.get("users") or []
        groups = self.scan_results.get("groups") or []
        linux_users = [u for u in users if _attr(u, "manager", "linux") == "linux"]
        other_users = [u for u in users if _attr(u, "manager", "linux") != "linux"]
        tasks: list[dict] = []

        if other_users:
            tasks.append({
                "name": "Review source user accounts",
                "ansible.builtin.debug": {"msg": [_attr(u, "name") for u in other_users]},
            })
            keyed = [u for u in other_users if _attr(u, "authorized_keys")]
            if keyed and not self.windows:
                tasks.append(self._authorized_keys_task(keyed))
            return [self._block("Users", tasks, ["users"])]

        regular_groups = [g for g in groups if not _attr(g, "system")]
        system_groups = [g for g in groups if _attr(g, "system")]
        # IDs are only kept when they are free on the target. Fresh cloud images already
        # use UID/GID 1000 for their default user, which would make useradd fail.
        tasks.extend([
            {"name": "Read existing users on the target", "ansible.builtin.getent": {"database": "passwd"}},
            {"name": "Read existing groups on the target", "ansible.builtin.getent": {"database": "group"}},
        ])
        if regular_groups:
            tasks.append({
                "name": "Create groups",
                "ansible.builtin.group": {
                    "name": "{{ item.name }}",
                    "gid": (
                        "{{ item.gid if (replibook_preserve_ids | bool and "
                        "(ansible_facts.getent_group | dict2items | selectattr('value.1', 'equalto', item.gid | string) "
                        "| rejectattr('key', 'equalto', item.name) | list | length == 0)) else omit }}"
                    ),
                    "state": "present",
                },
                "loop": [{"name": _attr(g, "name"), "gid": _attr(g, "gid")} for g in regular_groups],
                "loop_control": {"label": "{{ item.name }}"},
            })
        if linux_users:
            tasks.append({"name": "Refresh the group list", "ansible.builtin.getent": {"database": "group"}})
            passwords = {}
            for user in linux_users:
                if _attr(user, "password_hash"):
                    passwords[_attr(user, "name")] = _attr(user, "password_hash")
            if passwords:
                self.secrets.setdefault("replibook_user_passwords", {}).update(passwords)
            user_args: dict[str, Any] = {
                "name": "{{ item.name }}",
                "uid": (
                    "{{ item.uid if (replibook_preserve_ids | bool and "
                    "(ansible_facts.getent_passwd | dict2items | selectattr('value.1', 'equalto', item.uid | string) "
                    "| rejectattr('key', 'equalto', item.name) | list | length == 0)) else omit }}"
                ),
                "group": "{{ item.group if item.group in ansible_facts.getent_group else omit }}",
                "groups": "{{ item.groups | select('in', ansible_facts.getent_group) | list }}",
                "append": True,
                "home": "{{ item.home | default(omit, true) }}",
                "shell": "{{ item.shell | default(omit, true) }}",
                "comment": "{{ item.comment | default(omit, true) }}",
                "create_home": True,
                "state": "present",
            }
            if passwords:
                user_args["password"] = (
                    "{{ replibook_user_passwords[item.name] if (replibook_set_passwords | bool and item.name in replibook_user_passwords) else omit }}"
                )
                user_args["update_password"] = "on_create"
            tasks.append({
                "name": "Create users",
                "ansible.builtin.user": user_args,
                "loop": [
                    {
                        "name": _attr(u, "name"),
                        "uid": _attr(u, "uid"),
                        "group": _attr(u, "primary_group", ""),
                        "groups": list(_attr(u, "groups") or []),
                        "home": _attr(u, "home", ""),
                        "shell": _attr(u, "shell", ""),
                        "comment": _attr(u, "comment", ""),
                    }
                    for u in linux_users
                ],
                "loop_control": {"label": "{{ item.name }}"},
                "no_log": bool(passwords),
            })
            missing_groups = sorted({g for u in linux_users for g in (_attr(u, "groups") or [])})
            if missing_groups:
                tasks.append({
                    "name": "Report supplementary groups that do not exist on the target",
                    "ansible.builtin.debug": {
                        "msg": "Not assigned because the group does not exist yet: {{ "
                        + str(missing_groups) + " | reject('in', ansible_facts.getent_group) | list }}",
                    },
                })
            keyed = [u for u in linux_users if _attr(u, "authorized_keys")]
            if keyed:
                tasks.append(self._authorized_keys_task(keyed))
        if system_groups:
            tasks.append({
                "name": "Show system groups referenced by users",
                "ansible.builtin.debug": {"msg": [f"{_attr(g, 'name')} (members: {', '.join(_attr(g, 'members') or []) or '-'})" for g in system_groups]},
            })
        return [self._block("Users and groups", tasks, ["users"])] if tasks else []

    def _authorized_keys_task(self, users: list[Any]) -> dict:
        self.collections.add("ansible.posix")
        entries = [
            {"user": _attr(u, "name"), "key": key}
            for u in users
            for key in _attr(u, "authorized_keys") or []
        ]
        return {
            "name": "Add SSH authorized keys (existing keys on the target are kept)",
            "ansible.posix.authorized_key": {"user": "{{ item.user }}", "key": "{{ item.key }}", "state": "present"},
            "loop": unsafe(entries),
            "loop_control": {"label": "{{ item.user }}"},
        }

    # ── config files ──────────────────────────────────────────────────────

    def _config_file_tasks(self) -> list[dict]:
        files = self.scan_results.get("config_files") or []
        if not files:
            return []
        tasks, skipped = self._file_tasks(files, notify_for=self._notify_for)
        if skipped:
            tasks.append({
                "name": "Show files that were not captured and need manual copying",
                "ansible.builtin.debug": {"msg": unsafe(skipped)},
            })
        return [self._block("Configuration files", tasks, ["config_files"])] if tasks else []

    # ── services ──────────────────────────────────────────────────────────

    def _service_tasks(self) -> list[dict]:
        services = self.scan_results.get("services") or []
        systemd = [s for s in services if _attr(s, "manager") == "systemd"]
        brew = [s for s in services if _attr(s, "manager") == "homebrew"]
        windows = [s for s in services if _attr(s, "manager") == "windows"]
        tasks: list[dict] = []

        if systemd:
            items = []
            for svc in systemd:
                name = _attr(svc, "name")
                unit = name if name.endswith((".timer", ".socket", ".path")) else f"{name}.service"
                template = re.sub(r"@[^.]+\.", "@.", unit) if "@" in unit else unit
                item: dict[str, Any] = {"name": name, "unit": unit, "template": template}
                if _attr(svc, "enabled"):
                    # Only enable; never disable units (static/indirect units cannot be disabled).
                    item["enabled"] = True
                if _attr(svc, "state"):
                    item["state"] = _attr(svc, "state")
                items.append(item)
            tasks.extend([
                {
                    "name": "List systemd unit files on the target",
                    "ansible.builtin.command": "systemctl list-unit-files --no-legend --no-pager --plain --type=service,timer,socket,path",
                    "register": "replibook_unit_files",
                    "changed_when": False,
                    "check_mode": False,
                },
                {
                    "name": "Remember known systemd units",
                    "ansible.builtin.set_fact": {
                        "replibook_known_units": "{{ replibook_unit_files.stdout_lines | map('split') | map('first') | list }}",
                    },
                },
                {
                    "name": "Ensure systemd units match the source",
                    "ansible.builtin.systemd": {
                        "name": "{{ item.unit }}",
                        "enabled": "{{ item.enabled | default(omit) }}",
                        "state": "{{ item.state | default(omit) }}",
                    },
                    "loop": items,
                    "loop_control": {"label": "{{ item.unit }}"},
                    "when": "item.unit in replibook_known_units or item.template in replibook_known_units",
                },
                {
                    "name": "Report systemd units that do not exist on the target",
                    "ansible.builtin.debug": {
                        "msg": "{{ replibook_service_items | rejectattr('unit', 'in', replibook_known_units) | rejectattr('template', 'in', replibook_known_units) | map(attribute='unit') | list }}",
                    },
                    "vars": {"replibook_service_items": items},
                },
            ])
        if brew:
            tasks.append({
                "name": "Ensure Homebrew services match the source",
                "community.general.homebrew_services": {"name": "{{ item.name }}", "state": "{{ 'present' if item.state == 'started' else 'absent' }}"},
                "loop": [{"name": _attr(s, "name"), "state": _attr(s, "state")} for s in brew],
                "loop_control": {"label": "{{ item.name }}"},
                "ignore_errors": True,
            })
        if windows:
            self.collections.add("ansible.windows")
            tasks.extend([
                {
                    "name": "Review Windows services",
                    "ansible.builtin.debug": {"msg": [f"{_attr(s, 'name')}: {_attr(s, 'state')}, enabled={_attr(s, 'enabled')}" for s in windows]},
                },
                {
                    "name": "Configure Windows services",
                    "ansible.windows.win_service": {
                        "name": "{{ item.name }}",
                        "state": "{{ item.state }}",
                        "start_mode": "{{ 'auto' if item.enabled else 'manual' }}",
                    },
                    "loop": [{"name": _attr(s, "name"), "state": _attr(s, "state") or "started", "enabled": bool(_attr(s, "enabled"))} for s in windows],
                    "loop_control": {"label": "{{ item.name }}"},
                    "when": "replibook_apply_windows_changes | bool",
                    "ignore_errors": True,
                },
            ])
        return [self._block("Services", tasks, ["services"])] if tasks else []

    # ── scheduled tasks ───────────────────────────────────────────────────

    def _scheduled_tasks(self) -> list[dict]:
        entries = self.scan_results.get("scheduled_tasks") or []
        if not entries:
            return []
        tasks: list[dict] = [{
            "name": "Review scheduled tasks found on the source",
            "ansible.builtin.debug": {"msg": unsafe([
                " | ".join(part for part in (
                    _attr(t, "manager"), _attr(t, "source"), _attr(t, "user"), _attr(t, "schedule"), _attr(t, "command"),
                    f"package={_attr(t, 'package')}" if _attr(t, "package") else "",
                ) if part)
                for t in entries
            ])},
        }]
        cron_items = []
        for task in entries:
            if _attr(task, "manager") != "cron" or not _attr(task, "schedule") or not _attr(task, "command"):
                continue
            if _attr(task, "package"):
                continue  # shipped by a package (or copied as a modified config file)
            source = _attr(task, "source")
            item: dict[str, Any] = {"name": _attr(task, "name"), "job": _attr(task, "command"), "user": _attr(task, "user") or "root"}
            schedule = _attr(task, "schedule")
            parts = schedule.split()
            if schedule.startswith("@"):
                item["special_time"] = schedule[1:].replace("annually", "yearly")
            elif len(parts) == 5:
                item.update(dict(zip(("minute", "hour", "day", "month", "weekday"), parts)))
            else:
                continue
            if source.startswith("/etc/"):
                item["cron_file"] = "replibook-crontab" if source == "/etc/crontab" else os.path.basename(source)
            cron_items.append(item)

        if cron_items:
            tasks.append({
                "name": "Recreate cron jobs",
                "ansible.builtin.cron": {
                    "name": "{{ item.name }}",
                    "user": "{{ item.user }}",
                    "job": "{{ item.job }}",
                    "minute": "{{ item.minute | default(omit) }}",
                    "hour": "{{ item.hour | default(omit) }}",
                    "day": "{{ item.day | default(omit) }}",
                    "month": "{{ item.month | default(omit) }}",
                    "weekday": "{{ item.weekday | default(omit) }}",
                    "special_time": "{{ item.special_time | default(omit) }}",
                    "cron_file": "{{ item.cron_file | default(omit) }}",
                    "state": "present",
                },
                "loop": unsafe(cron_items),
                "loop_control": {"label": "{{ item.user }}: {{ item.name }}"},
                "when": "replibook_apply_scheduled_tasks | bool",
            })
        return [self._block("Scheduled tasks", tasks, ["scheduled_tasks"])]

    # ── docker ────────────────────────────────────────────────────────────

    def _docker_tasks(self) -> list[dict]:
        containers = self.scan_results.get("docker") or []
        deployments = self.scan_results.get("deployments") or []
        compose_projects = {_attr(d, "name") for d in deployments}
        standalone = [c for c in containers if not _attr(c, "compose_project")]
        orphan_compose = sorted({_attr(c, "compose_project") for c in containers if _attr(c, "compose_project")} - compose_projects)
        if not standalone and not deployments and not orphan_compose:
            return []

        self.collections.add("community.docker")
        tasks: list[dict] = [
            {
                "name": "Check that Docker is installed on the target",
                "ansible.builtin.command": "docker version",
                "changed_when": False,
                "check_mode": False,
                "register": "replibook_docker_version",
                "failed_when": False,
            },
            {
                "name": "Stop when Docker is missing",
                "ansible.builtin.fail": {
                    "msg": "Docker is not installed or not running on the target. Install Docker first (for example by including the repositories and packages sections) and rerun with --tags docker.",
                },
                "when": "replibook_docker_version.rc != 0 and not ansible_check_mode",
            },
            {
                "name": "Install Python libraries used by the Docker modules",
                "ansible.builtin.package": {"name": ["python3-requests", "python3-yaml"], "state": "present"},
                "when": "ansible_facts.os_family in ['Debian', 'RedHat']",
            },
        ]
        if orphan_compose:
            tasks.append({
                "name": "Show Compose projects that were not captured",
                "ansible.builtin.debug": {"msg": f"Containers belong to Compose projects that were not scanned: {', '.join(orphan_compose)}. Add the deployments module to recreate them."},
            })

        networks = sorted({net for c in standalone for net in (_attr(c, "networks") or [])})
        if networks:
            tasks.append({
                "name": "Create Docker networks",
                "community.docker.docker_network": {"name": "{{ item }}", "state": "present"},
                "loop": networks,
            })

        container_secrets: dict[str, dict[str, str]] = {}
        for container in standalone:
            name = _attr(container, "name")
            env = {}
            for key, value in (_attr(container, "env_vars") or {}).items():
                if SECRET_ENV_PATTERN.search(key):
                    container_secrets.setdefault(name, {})[key] = value
                    env[key] = "{{ replibook_docker_env[" + _q(name) + "][" + _q(key) + "] }}"
                else:
                    env[key] = unsafe(str(value))
            args: dict[str, Any] = {
                "name": name,
                "image": _attr(container, "image"),
                "state": "started" if _attr(container, "running", True) else "stopped",
                "restart_policy": _attr(container, "restart_policy") or "no",
            }
            if _attr(container, "ports"):
                args["published_ports"] = list(_attr(container, "ports"))
            if _attr(container, "volumes"):
                args["volumes"] = list(_attr(container, "volumes"))
            if env:
                args["env"] = env
            if _attr(container, "command"):
                args["command"] = unsafe(list(_attr(container, "command")))
            if _attr(container, "entrypoint"):
                args["entrypoint"] = unsafe(list(_attr(container, "entrypoint")))
            if _attr(container, "networks"):
                args["networks"] = [{"name": net} for net in _attr(container, "networks")]
            if _attr(container, "network_mode"):
                args["network_mode"] = _attr(container, "network_mode")
            if _attr(container, "user"):
                args["user"] = _attr(container, "user")
            if _attr(container, "privileged"):
                args["privileged"] = True
            if _attr(container, "capabilities"):
                args["capabilities"] = list(_attr(container, "capabilities"))
            if _attr(container, "devices"):
                args["devices"] = list(_attr(container, "devices"))
            task: dict[str, Any] = {"name": f"Run container {name}", "community.docker.docker_container": args}
            if _attr(container, "local_image"):
                task["when"] = "replibook_apply_local_images | bool"
            if name in container_secrets:
                task["no_log"] = True
            tasks.append(task)
        if container_secrets:
            self.secrets["replibook_docker_env"] = container_secrets

        for deployment in deployments:
            directory = _attr(deployment, "directory")
            files = list(_attr(deployment, "files") or [])
            if files:
                file_tasks, skipped = self._file_tasks(files)
                tasks.extend(file_tasks)
                if skipped:
                    tasks.append({
                        "name": f"Show files of Compose project {_attr(deployment, 'name')} that need manual copying",
                        "ansible.builtin.debug": {"msg": unsafe(skipped)},
                    })
            else:
                tasks.append({
                    "name": f"Create Compose project directory {directory}",
                    "ansible.builtin.file": {"path": directory, "state": "directory"},
                })
            tasks.append({
                "name": f"Deploy Compose project {_attr(deployment, 'name')}",
                "community.docker.docker_compose_v2": {"project_src": directory, "state": "present", "pull": "missing"},
            })
        return [self._block("Docker", tasks, ["docker"])]

    # ── network ───────────────────────────────────────────────────────────

    def _network_tasks(self) -> list[dict]:
        interfaces = self.scan_results.get("network") or []
        if not interfaces:
            return []
        tasks: list[dict] = [{
            "name": "Review source network configuration",
            "ansible.builtin.debug": {"msg": [
                {
                    "interface": _attr(i, "name"),
                    "manager": _attr(i, "manager"),
                    "connection_name": _attr(i, "connection_name"),
                    "method": _attr(i, "method"),
                    "addresses": list(_attr(i, "addresses") or []),
                    "gateway4": _attr(i, "gateway4"),
                    "nameservers": list(_attr(i, "nameservers") or []),
                }
                for i in interfaces
            ]},
        }]
        for iface in interfaces:
            if _attr(iface, "manager") != "networkmanager" or not _attr(iface, "addresses"):
                continue
            args: dict[str, Any] = {
                "conn_name": _attr(iface, "connection_name") or _attr(iface, "name"),
                "ifname": _attr(iface, "name"),
                "type": "ethernet",
                "method4": _attr(iface, "method") or "manual",
                "ip4": list(_attr(iface, "addresses")),
                "state": "present",
            }
            if _attr(iface, "gateway4"):
                args["gw4"] = _attr(iface, "gateway4")
            if _attr(iface, "nameservers"):
                args["dns4"] = list(_attr(iface, "nameservers"))
            tasks.append({
                "name": f"Configure NetworkManager connection {args['conn_name']}",
                "community.general.nmcli": args,
                "when": "replibook_apply_network | bool",
            })
        return [self._block("Network", tasks, ["network"])]

    # ── side files ────────────────────────────────────────────────────────

    def _write_secrets(self) -> None:
        if not self.secrets:
            if self.secrets_path.exists():
                self.secrets_path.unlink()
            return
        content = (
            "---\n"
            "# Secrets captured by Replibook. Do not commit this file.\n"
            f"# Encrypt it with: ansible-vault encrypt {self.secrets_path.name}\n"
            "# and apply with: replibook apply ... --ask-vault-pass\n"
            + dump(unsafe(self.secrets))
        )
        fd = os.open(str(self.secrets_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        try:
            os.chmod(self.secrets_path, 0o600)
        except OSError:
            pass

    def _write_requirements(self) -> None:
        collections = sorted(set(DEFAULT_COLLECTIONS) | self.collections)
        path = self.output_dir / "requirements.yml"
        existing: set[str] = set()
        if path.exists():
            existing = set(re.findall(r"name:\s*([\w.]+)", path.read_text(encoding="utf-8")))
        collections = sorted(set(collections) | existing)
        path.write_text(
            "---\n# Ansible collections used by Replibook playbooks.\n"
            "# Install with: ansible-galaxy collection install -r requirements.yml\n"
            + dump({"collections": [{"name": name} for name in collections]}),
            encoding="utf-8",
        )

    def _write_inventory(self) -> Path:
        target = self.target or TargetConfig(name=self.hostname)
        if self.windows and target.connection == "ssh" and not target.shell_type:
            target.shell_type = "powershell"
        inventory_file = self.output_dir / "inventory.ini"
        inventory_file.write_text(f"[replibook]\n{target.inventory_line()}\n", encoding="utf-8")
        return inventory_file

    def _write_readme(self) -> None:
        template = self.env.get_template("README.md.j2")
        enabled = sorted(var for var, default, _ in GATES.values() if default)
        text = template.render(
            hostname=self.hostname,
            distribution=self._distribution_label(),
            playbook=self.playbook_path.name,
            secrets=self.secrets_path.name if self.secrets else "",
            gates=GATES,
            enabled=enabled,
            report=build_review_report(self.scan_results),
            not_reproducible=cap_list(build_review_report(self.scan_results)["not_reproducible"]),
            version=__version__,
            snapshot=self.snapshot_path.name,
        )
        (self.output_dir / f"{self.host_slug}_README.md").write_text(text, encoding="utf-8")

    def _write_gitignore(self) -> None:
        path = self.output_dir / ".gitignore"
        wanted = ["*_secrets.yml", "*_scan.json", "*.retry"]
        if self.include_secrets:
            wanted.append("files/")
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else ["# Added by Replibook"]
        for line in wanted:
            if line not in lines:
                lines.append(line)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


__all__ = ["PlaybookGenerator", "TargetConfig", "GATES", "Unsafe", "bundle_relpath", "FileInfo"]
