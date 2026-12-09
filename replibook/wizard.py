from pathlib import Path

import questionary
from rich.console import Console
from rich.panel import Panel

from replibook.apply import apply_playbook, playbook_info
from replibook.cli import run as run_scan
from replibook.version import __version__

console = Console()

OPTIONAL_PARTS = {
    "scheduled_tasks": "Cron jobs and cron scripts",
    "network": "Network configuration (can break remote access)",
    "firewall": "Firewall rules (can break remote access)",
    "local_images": "Containers with locally built images",
}


def run_wizard(output: str = "./playbooks") -> None:
    console.print(Panel(
        f"[bold cyan]Replibook v{__version__}[/bold cyan]\n"
        "Choose what you want to do.",
        expand=False,
    ))

    action = questionary.select(
        "What do you want to do?",
        choices=[
            questionary.Choice("Scan this machine and generate a playbook", value="scan"),
            questionary.Choice("Apply a generated playbook", value="apply"),
            questionary.Choice("Scan another machine over SSH", value="remote"),
        ],
        default="scan",
    ).ask()
    if action is None:
        raise SystemExit(0)
    if action == "scan":
        run_scan(output=output, run_all=False)
        return
    if action == "remote":
        _remote(output)
        return

    console.print("\n[bold]Apply generated configuration[/bold]")
    console.print("[dim]Replibook validates the files, offers missing dependencies, and then calls Ansible.[/dim]")

    playbook = _text("Playbook path:", default=_guess_playbook(output))
    inventory = _text("Inventory path:", default=str(Path(playbook).parent / "inventory.ini"))
    check = _confirm("Run as a dry-run first (--check)?", default=True)
    install_deps = _confirm("Install Ansible dependencies if they are missing?", default=True)
    ask_become_pass = _confirm("Does sudo on the target need a password?", default=False)

    enable: list[str] = []
    if Path(playbook).exists() and playbook_info(Path(playbook))["generated"]:
        selected = questionary.checkbox(
            "Also apply these optional parts? (off by default)",
            choices=[questionary.Choice(label, value=key) for key, label in OPTIONAL_PARTS.items()],
        ).ask()
        if selected is None:
            raise SystemExit(0)
        enable = list(selected)

    apply_playbook(
        playbook=playbook,
        inventory=inventory,
        check=check,
        yes=False,
        install_deps=install_deps,
        ask_become_pass=ask_become_pass,
        enable=enable,
    )


def _remote(output: str) -> None:
    import subprocess

    from replibook.cli import generate_from_snapshot, target_from_options
    from replibook.modules import module_labels
    from replibook.profiles import modules_for_profile
    from replibook.remote import remote_scan

    host = _text("Host to scan (SSH):")
    if not host:
        raise SystemExit(1)
    user = _text("SSH user (empty = your SSH config default):")
    new_host = _text("New host to set up (empty = same host):")
    include_secrets = _confirm("Include secrets (private keys, .env files, password hashes)?", default=False)
    snapshot = Path(output) / f"{host}_scan.json"
    try:
        remote_scan(
            host, modules_for_profile("rebuild", module_labels("linux")), snapshot,
            user=user or None, include_secrets=include_secrets,
            echo=lambda message: console.print(f"[cyan]→[/cyan] {message}"),
        )
    except subprocess.CalledProcessError as exc:
        console.print(f"[red]Remote scan failed (exit code {exc.returncode}).[/red]")
        raise SystemExit(1)
    from replibook.models.serialization import load_snapshot

    source_os = (load_snapshot(snapshot).get("_meta") or {}).get("host_os", "linux")
    target, become = target_from_options(source_os, "ssh", "target", new_host or host, user or None, None, None, None)
    generate_from_snapshot(str(snapshot), output, target=target, use_become=become)


def _confirm(message: str, default: bool) -> bool:
    answer = questionary.confirm(message, default=default).ask()
    if answer is None:
        raise SystemExit(0)
    return answer


def _text(message: str, default: str = "") -> str:
    answer = questionary.text(message, default=default).ask()
    if answer is None:
        raise SystemExit(0)
    return answer.strip()


def _guess_playbook(output: str) -> str:
    output_dir = Path(output)
    if output_dir.exists():
        playbooks = sorted(output_dir.glob("*_playbook.yml"), key=lambda p: p.stat().st_mtime)
        if playbooks:
            return str(playbooks[-1])
    return str(output_dir / "myhost_playbook.yml")
