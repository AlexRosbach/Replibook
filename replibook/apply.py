from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import questionary
import yaml
from rich.console import Console
from rich.panel import Panel

console = Console()

NETWORK_MODULE_KEYS = {
    "community.general.nmcli",
}

NETWORK_SCALAR_VALUES = {
    "netplan",
    "networkmanager",
    "systemd-networkd",
}

NETWORK_MAPPING_KEYS = {
    "gateway",
    "gateway4",
    "gateway6",
    "nameserver",
    "nameservers",
    "network",
}

NETWORK_PATH_PREFIXES = (
    "/etc/network/interfaces",
    "/etc/netplan",
)

PATH_VALUE_KEYS = {
    "dest",
    "path",
    "src",
}

IGNORED_ENV_MAPPING_KEYS = {
    "env",
    "environment",
}

# `--enable` names -> play variables of Replibook-generated playbooks.
ENABLE_VARIABLES = {
    "network": "replibook_apply_network",
    "firewall": "replibook_apply_firewall",
    "scheduled_tasks": "replibook_apply_scheduled_tasks",
    "cron": "replibook_apply_scheduled_tasks",
    "local_images": "replibook_apply_local_images",
    "windows": "replibook_apply_windows_changes",
}
# `--disable` names for switches that are on by default.
DISABLE_VARIABLES = {
    "hostname": "replibook_set_hostname",
    "passwords": "replibook_set_passwords",
    "preserve_ids": "replibook_preserve_ids",
    "os_check": "replibook_strict_os_check",
}
NETWORK_SENSITIVE_ENABLES = {"network", "firewall"}
DEFAULT_COLLECTIONS = ["ansible.posix", "community.general", "community.docker"]


def _confirm(message: str, default: bool = False) -> bool:
    answer = questionary.confirm(message, default=default).ask()
    if answer is None:
        raise SystemExit(0)
    return answer


def _command_path(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found

    sibling = Path(sys.executable).parent / name
    if sibling.exists():
        return str(sibling)
    return None


def _install_ansible() -> None:
    console.print("[bold]Installing Ansible...[/bold]")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "ansible-core>=2.15"])


def _requirements_collections(requirements: Path | None) -> list[str]:
    if requirements is None or not requirements.exists():
        return list(DEFAULT_COLLECTIONS)
    try:
        data = yaml.safe_load(requirements.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return list(DEFAULT_COLLECTIONS)
    names = []
    for item in data.get("collections") or []:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str):
            names.append(name)
    return names or list(DEFAULT_COLLECTIONS)


def parse_installed_collections(output: str) -> set[str]:
    """Parse `ansible-galaxy collection list --format json` output."""
    try:
        data = json.loads(output or "{}")
    except json.JSONDecodeError:
        return set()
    installed: set[str] = set()
    for collections in data.values() if isinstance(data, dict) else []:
        if isinstance(collections, dict):
            installed.update(collections)
    return installed


def missing_collections(required: list[str]) -> list[str] | None:
    """Return missing collections, or None when this cannot be determined."""
    galaxy = _command_path("ansible-galaxy")
    if not galaxy:
        return None
    try:
        result = subprocess.run([galaxy, "collection", "list", "--format", "json"], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    installed = parse_installed_collections(result.stdout)
    return [name for name in required if name not in installed]


def _install_collections(collections: list[str], requirements: Path | None) -> None:
    galaxy = _command_path("ansible-galaxy")
    if not galaxy:
        console.print("[yellow]ansible-galaxy was not found; install the collections manually.[/yellow]")
        return
    if requirements is not None and requirements.exists():
        subprocess.check_call([galaxy, "collection", "install", "-r", str(requirements)])
    else:
        subprocess.check_call([galaxy, "collection", "install", *collections])


def _has_network_sensitive_content(value: object, parent_key: str | None = None) -> bool:
    """Recursively inspect parsed YAML for network-sensitive modules, keys, and paths.

    parent_key tracks the containing mapping key so env/environment blocks can be ignored
    and path-like values can be checked only for relevant YAML keys such as dest/path/src.
    Returns True when the YAML contains network-related modules, mapping keys, scalar
    values, or file paths that could affect host network connectivity.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            normalized_key = key.lower() if isinstance(key, str) else None
            if parent_key in IGNORED_ENV_MAPPING_KEYS:
                continue
            if normalized_key in NETWORK_MODULE_KEYS or normalized_key in NETWORK_MAPPING_KEYS:
                return True
            if _has_network_sensitive_content(item, normalized_key):
                return True
        return False

    if isinstance(value, list):
        return any(_has_network_sensitive_content(item, parent_key) for item in value)

    if isinstance(value, str):
        normalized_value = value.strip().lower()
        if normalized_value in NETWORK_SCALAR_VALUES:
            return True
        if parent_key in PATH_VALUE_KEYS:
            return any(normalized_value.startswith(prefix) for prefix in NETWORK_PATH_PREFIXES)

    return False


class _UnsafeLoader(yaml.SafeLoader):
    pass


_UnsafeLoader.add_constructor("!unsafe", lambda loader, node: loader.construct_scalar(node))
_UnsafeLoader.add_constructor("!vault", lambda loader, node: loader.construct_scalar(node))


def _load_playbook(playbook_path: Path) -> list:
    try:
        with playbook_path.open(encoding="utf-8", errors="ignore") as handle:
            return [doc for doc in yaml.load_all(handle, Loader=_UnsafeLoader) if doc is not None]
    except (OSError, yaml.YAMLError):
        return []


def _contains_network_sensitive_content(playbook_path: Path) -> bool:
    return any(_has_network_sensitive_content(document) for document in _load_playbook(playbook_path))


def contains_network_sensitive_content(playbook_path: Path) -> bool:
    """Return True when a playbook appears to contain network changes."""
    return _contains_network_sensitive_content(playbook_path)


def playbook_info(playbook_path: Path) -> dict:
    """Return {'generated': bool, 'vars_files': [...], 'vars': {...}} for the first play."""
    for document in _load_playbook(playbook_path):
        plays = document if isinstance(document, list) else [document]
        for play in plays:
            if isinstance(play, dict) and ("hosts" in play or "tasks" in play):
                variables = play.get("vars") or {}
                return {
                    "generated": bool(variables.get("replibook_generated")),
                    "vars_files": list(play.get("vars_files") or []),
                    "vars": variables,
                }
    return {"generated": False, "vars_files": [], "vars": {}}


def network_risk(playbook_path: Path, enable: list[str]) -> bool:
    """Generated playbooks only change the network when it was explicitly enabled."""
    info = playbook_info(playbook_path)
    if info["generated"]:
        return bool(NETWORK_SENSITIVE_ENABLES & set(enable))
    return _contains_network_sensitive_content(playbook_path)


def is_vault_encrypted(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8", errors="ignore") as handle:
            return handle.read(14).startswith("$ANSIBLE_VAULT")
    except OSError:
        return False


def parse_switches(enable: list[str] | None, disable: list[str] | None) -> tuple[list[str], dict[str, bool]]:
    names_on = [item.strip() for value in enable or [] for item in value.split(",") if item.strip()]
    names_off = [item.strip() for value in disable or [] for item in value.split(",") if item.strip()]
    unknown = [n for n in names_on if n not in ENABLE_VARIABLES and n not in DISABLE_VARIABLES]
    unknown += [n for n in names_off if n not in DISABLE_VARIABLES and n not in ENABLE_VARIABLES]
    if unknown:
        valid = ", ".join(sorted(set(ENABLE_VARIABLES) | set(DISABLE_VARIABLES)))
        raise ValueError(f"Unknown switch(es): {', '.join(unknown)}. Valid: {valid}")
    variables: dict[str, bool] = {}
    for name in names_on:
        variables[ENABLE_VARIABLES.get(name) or DISABLE_VARIABLES[name]] = True
    for name in names_off:
        variables[DISABLE_VARIABLES.get(name) or ENABLE_VARIABLES[name]] = False
    return names_on, variables


def build_command(
    ansible_playbook: str,
    playbook: Path,
    inventory: Path,
    check: bool = False,
    diff: bool = False,
    tags: str | None = None,
    skip_tags: str | None = None,
    limit: str | None = None,
    ask_become_pass: bool = False,
    ask_vault_pass: bool = False,
    vault_password_file: str | None = None,
    variables: dict[str, bool] | None = None,
    extra_vars: list[str] | None = None,
    verbose: int = 0,
) -> list[str]:
    command = [ansible_playbook, "-i", str(inventory), str(playbook)]
    if check:
        command.append("--check")
    if diff:
        command.append("--diff")
    if tags:
        command += ["--tags", tags]
    if skip_tags:
        command += ["--skip-tags", skip_tags]
    if limit:
        command += ["--limit", limit]
    if ask_become_pass:
        command.append("--ask-become-pass")
    if vault_password_file:
        command += ["--vault-password-file", vault_password_file]
    elif ask_vault_pass:
        command.append("--ask-vault-pass")
    if variables:
        command += ["-e", json.dumps(variables, sort_keys=True)]
    for value in extra_vars or []:
        command += ["-e", value]
    if verbose:
        command.append("-" + "v" * min(verbose, 4))
    return command


def apply_playbook(
    playbook: str,
    inventory: str = "inventory.ini",
    check: bool = False,
    yes: bool = False,
    install_deps: bool = False,
    confirm_network_changes: bool = False,
    diff: bool = False,
    tags: str | None = None,
    skip_tags: str | None = None,
    limit: str | None = None,
    ask_become_pass: bool = False,
    ask_vault_pass: bool = False,
    vault_password_file: str | None = None,
    enable: list[str] | None = None,
    disable: list[str] | None = None,
    extra_vars: list[str] | None = None,
    verbose: int = 0,
) -> None:
    playbook_path = Path(playbook)
    inventory_path = Path(inventory)

    if not playbook_path.exists():
        console.print(f"[red]Playbook not found:[/red] {playbook_path}")
        raise SystemExit(1)
    if not inventory_path.exists():
        sibling = playbook_path.parent / inventory_path.name
        if inventory == "inventory.ini" and sibling.exists():
            inventory_path = sibling
        else:
            console.print(f"[red]Inventory not found:[/red] {inventory_path}")
            raise SystemExit(1)

    try:
        enabled, variables = parse_switches(enable, disable)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise SystemExit(2)

    ansible_playbook = _command_path("ansible-playbook")
    if not ansible_playbook:
        console.print("[yellow]ansible-playbook is not installed or not on PATH.[/yellow]")
        if install_deps or (not yes and _confirm("Install Ansible and the required collections now?")):
            try:
                _install_ansible()
            except subprocess.CalledProcessError as exc:
                console.print(f"[red]Ansible installation failed with exit code {exc.returncode}.[/red]")
                console.print("[dim]On Debian/Ubuntu you can also run: sudo apt install ansible-core[/dim]")
                raise SystemExit(exc.returncode)
            install_deps = True
        else:
            console.print("[dim]Install Ansible first (pipx install ansible-core, or apt/dnf/brew install ansible), then rerun this command.[/dim]")
            raise SystemExit(1)

    ansible_playbook = _command_path("ansible-playbook")
    if not ansible_playbook:
        console.print("[red]ansible-playbook is still not available after dependency handling.[/red]")
        raise SystemExit(1)

    requirements = playbook_path.parent / "requirements.yml"
    required = _requirements_collections(requirements if requirements.exists() else None)
    missing = missing_collections(required)
    if missing:
        console.print(f"[yellow]Missing Ansible collections:[/yellow] {', '.join(missing)}")
        if install_deps or (not yes and _confirm("Install the missing collections now?", default=True)):
            try:
                _install_collections(missing, requirements if requirements.exists() else None)
            except subprocess.CalledProcessError as exc:
                console.print(f"[red]Collection installation failed with exit code {exc.returncode}.[/red]")
                raise SystemExit(exc.returncode)
        else:
            console.print("[dim]The run will fail on modules from missing collections.[/dim]")

    info = playbook_info(playbook_path)
    for vars_file in info["vars_files"]:
        path = playbook_path.parent / str(vars_file)
        if path.exists() and is_vault_encrypted(path) and not (ask_vault_pass or vault_password_file):
            if yes:
                console.print(f"[red]{path.name} is vault-encrypted. Pass --ask-vault-pass or --vault-password-file.[/red]")
                raise SystemExit(1)
            console.print(f"[dim]{path.name} is vault-encrypted; Ansible will ask for the vault password.[/dim]")
            ask_vault_pass = True

    network_sensitive = network_risk(playbook_path, enabled)
    if network_sensitive and not check and not confirm_network_changes:
        console.print(Panel(
            "This run changes network or firewall configuration.\n"
            "A wrong change can break SSH connectivity or remote access.\n"
            "Make sure you have console or out-of-band access to the target.",
            title="Network safety check",
            expand=False,
        ))
        if yes:
            console.print("[red]Refusing non-interactive network apply without --confirm-network-changes.[/red]")
            raise SystemExit(1)
        if not _confirm("I understand this may affect network connectivity. Continue?", default=False):
            console.print("[yellow]Apply cancelled.[/yellow]")
            raise SystemExit(0)

    command = build_command(
        ansible_playbook,
        playbook_path,
        inventory_path,
        check=check,
        diff=diff,
        tags=tags,
        skip_tags=skip_tags,
        limit=limit,
        ask_become_pass=ask_become_pass,
        ask_vault_pass=ask_vault_pass,
        vault_password_file=vault_password_file,
        variables=variables,
        extra_vars=extra_vars,
        verbose=verbose,
    )

    lines = [
        f"Playbook:  {playbook_path}",
        f"Inventory: {inventory_path}",
        f"Mode:      {'check/dry-run' if check else 'apply changes'}",
        f"Network:   {'changes enabled' if network_sensitive else 'no network changes'}",
    ]
    if tags or skip_tags:
        lines.append(f"Tags:      {tags or 'all'}{' (skip: ' + skip_tags + ')' if skip_tags else ''}")
    if variables:
        lines.append("Switches:  " + ", ".join(f"{k}={'true' if v else 'false'}" for k, v in sorted(variables.items())))
    lines += ["", "Replibook will now hand off to ansible-playbook."]
    console.print(Panel("\n".join(lines), title="Apply generated configuration", expand=False))

    if not yes:
        if not _confirm("Continue?", default=False):
            console.print("[yellow]Apply cancelled.[/yellow]")
            raise SystemExit(0)

    raise SystemExit(subprocess.call(command))
