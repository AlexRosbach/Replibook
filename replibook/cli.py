from __future__ import annotations

import getpass
import os
from pathlib import Path

import questionary
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from replibook.generator.playbook import PlaybookGenerator, TargetConfig
from replibook.models.serialization import META_KEY, get_meta, save_snapshot
from replibook.modules import module_labels
from replibook.profiles import DEFAULT_SCAN_PROFILE, SCAN_PROFILES, modules_for_profile, profile_choices
from replibook.review import (
    EXCLUDABLE_SECTIONS,
    build_review_report,
    filter_scan_results,
    summarize_scan,
)
from replibook.runtime import write_generated_playbook
from replibook.scan import scan_selected_modules
from replibook.scanner.base import ScanOptions
from replibook.utils import detect_os
from replibook.version import __version__

console = Console()

GITHUB_HINT = (
    "[dim]GitHub: https://github.com/AlexRosbach/Replibook · "
    "Report a bug: https://github.com/AlexRosbach/Replibook/issues/new?template=bug_report.yml[/dim]"
)


def _ask_bool(message: str, default: bool) -> bool:
    answer = questionary.confirm(message, default=default).ask()
    if answer is None:
        raise SystemExit(0)
    return answer


def _ask_text(message: str, default: str = "") -> str:
    answer = questionary.text(message, default=default).ask()
    if answer is None:
        raise SystemExit(0)
    return answer.strip()


def _select_modules(modules: dict, preselected: list[str] | None = None) -> list[str]:
    console.print("\n[bold]Scan modules[/bold]")
    console.print("[dim]Each module is explained before you decide whether to include it.[/dim]\n")

    selected: list[str] = []
    for key, (label, description, _) in modules.items():
        console.print(Panel(description, title=label, expand=False))
        default = key in preselected if preselected is not None else True
        if _ask_bool(f"[ ] Include {label}?", default=default):
            selected.append(key)

    if not selected:
        console.print("[yellow]No modules selected. Exiting.[/yellow]")
        raise SystemExit(0)
    return selected


def _select_profile(modules: dict) -> tuple[str, list[str]]:
    choices = [
        questionary.Choice(
            title=f"{profile.label} — {profile.description}",
            value=profile.key,
        )
        for profile in profile_choices()
    ]
    answer = questionary.select(
        "What kind of scan do you want?",
        choices=choices,
        default=DEFAULT_SCAN_PROFILE,
    ).ask()
    if answer is None:
        raise SystemExit(0)
    return answer, modules_for_profile(answer, modules)


def target_from_options(
    host_os: str,
    target_connection: str,
    target_name: str | None,
    target_host: str | None,
    target_user: str | None,
    target_port: int | None,
    target_identity_file: str | None,
    target_become: bool | None,
) -> tuple[TargetConfig | None, bool | None]:
    if target_connection not in {"local", "ssh"}:
        raise ValueError("--target-connection must be either local or ssh")

    if target_connection == "local":
        return TargetConfig(name=target_name or "localhost"), target_become

    if not target_host:
        raise ValueError("--target-host is required when --target-connection is ssh")

    target = TargetConfig(
        name=target_name or "target",
        connection="ssh",
        host=target_host,
        user=target_user,
        port=target_port,
        identity_file=target_identity_file,
    )
    if target_become is None:
        target_become = host_os == "linux"
    return target, target_become


# Backwards compatible private name.
_target_from_options = target_from_options


def _configure_target(host_os: str) -> tuple[TargetConfig | None, bool | None]:
    console.print("\n[bold]Target inventory[/bold]")
    console.print(
        "[dim]The playbook can target this machine or another host over SSH (e.g. the new server).[/dim]"
    )

    use_ssh = _ask_bool("Generate inventory for another host over SSH?", default=False)
    if not use_ssh:
        return None, None

    host = _ask_text("Target IP or hostname:")
    if not host:
        console.print("[red]Target host cannot be empty.[/red]")
        raise SystemExit(1)

    name = _ask_text("Inventory name:", default="target")
    user = _ask_text("SSH user:", default=getpass.getuser())
    port_text = _ask_text("SSH port:", default="22")
    identity_file = _ask_text("SSH private key path (optional):")
    use_become = _ask_bool("Use sudo/become in the generated playbook?", default=(host_os != "windows"))

    try:
        port = int(port_text)
    except ValueError:
        console.print("[red]SSH port must be a number.[/red]")
        raise SystemExit(1)

    return (
        TargetConfig(
            name=name or "target",
            connection="ssh",
            host=host,
            user=user or None,
            port=port,
            identity_file=identity_file or None,
        ),
        use_become,
    )


def parse_csv(value: str | None) -> set[str]:
    if not value:
        return set()
    return {item.strip() for item in value.split(",") if item.strip()}


_parse_csv = parse_csv


def validate_sections(sections: set[str]) -> None:
    unknown = sorted(sections - set(EXCLUDABLE_SECTIONS))
    if unknown:
        raise ValueError(f"Unknown section(s) for --exclude-sections: {', '.join(unknown)}. Valid: {', '.join(EXCLUDABLE_SECTIONS)}")


def print_review(scan_results: dict) -> None:
    rows = summarize_scan(scan_results)
    if not rows:
        return
    table = Table(title="Review preview", show_lines=False)
    table.add_column("Section")
    table.add_column("Items", justify="right")
    table.add_column("Safety")
    table.add_column("Why it matters", overflow="fold")
    colors = {"high": "green", "medium": "yellow", "review": "cyan", "danger": "red"}
    for row in rows:
        color = colors.get(row["safety"], "white")
        table.add_row(row["label"], str(row["count"]), f"[{color}]{row['safety']}[/{color}]", row["reason"])
    console.print()
    console.print(table)


def _review_sections(scan_results: dict, excluded_sections: set[str], interactive: bool) -> tuple[dict, set[str]]:
    print_review(scan_results)
    rows = summarize_scan(scan_results)
    if interactive:
        for row in rows:
            if row["key"] == "groups":
                continue
            include = _ask_bool(f"Include {row['label']} in generated playbook?", default=True)
            if not include:
                excluded_sections.add(row["key"])

    filtered = filter_scan_results(scan_results, excluded_sections)
    report = build_review_report(filtered)
    if report["backup_hints"]:
        console.print("\n[bold yellow]Backup / migration notes[/bold yellow]")
        for hint in report["backup_hints"]:
            console.print(f"  [yellow]•[/yellow] {hint}")
    manual = report["not_reproducible"]
    if manual:
        console.print(f"\n[bold yellow]Needs manual work ({len(manual)})[/bold yellow]")
        for item in manual[:15]:
            console.print(f"  [yellow]•[/yellow] {item}")
        if len(manual) > 15:
            console.print(f"  [dim]... and {len(manual) - 15} more in replibook-review.json[/dim]")
    return filtered, excluded_sections


def print_result(scan_results: dict, output: str, playbook_path: str, inventory_path: str) -> None:
    generator = PlaybookGenerator(scan_results, output)
    console.print()
    console.print(f"[green]✓[/green] Playbook written to:  [bold]{playbook_path}[/bold]")
    console.print(f"[green]✓[/green] Inventory written to: [bold]{inventory_path}[/bold]")
    if generator.files_dir.exists():
        count = sum(1 for path in generator.files_dir.rglob("*") if path.is_file())
        console.print(f"[green]✓[/green] Captured files:       [bold]{generator.files_dir}[/bold] ({count} files)")
    if generator.secrets_path.exists():
        console.print(f"[yellow]![/yellow] Secrets written to:   [bold]{generator.secrets_path}[/bold] [dim](mode 600; encrypt with ansible-vault before sharing)[/dim]")
    console.print(f"[green]✓[/green] Snapshot written to:  [bold]{generator.snapshot_path}[/bold]")
    console.print(f"[green]✓[/green] Instructions:         [bold]{Path(output) / (generator.host_slug + '_README.md')}[/bold]")
    console.print()
    console.print("[bold]Next steps[/bold]")
    console.print(f"  replibook apply {playbook_path} --inventory {inventory_path} --check")
    console.print(f"  replibook apply {playbook_path} --inventory {inventory_path}")
    console.print(f"  [dim]after applying, on the new host:[/dim] replibook verify {generator.snapshot_path.name}")
    console.print(GITHUB_HINT)


def run(
    output: str,
    run_all: bool = False,
    selected_modules: list[str] | None = None,
    profile: str | None = None,
    exclude_sections: str | None = None,
    save_snapshot_path: str | None = None,
    target_connection: str = "local",
    target_name: str | None = None,
    target_host: str | None = None,
    target_user: str | None = None,
    target_port: int | None = None,
    target_identity_file: str | None = None,
    target_become: bool | None = None,
    include_secrets: bool = False,
    include_paths: list[str] | None = None,
    target_hostname: str | None = None,
) -> None:
    host_os = detect_os()
    MODULES = module_labels(host_os)

    console.print(Panel(
        f"[bold cyan]Replibook v{__version__}[/bold cyan]\n"
        f"Ansible Playbook Generator [dim]· detected: {host_os}[/dim]",
        expand=False,
    ))

    if sum(bool(value) for value in (run_all, selected_modules, profile)) > 1:
        raise ValueError("Use only one of --all, --modules or --profile")

    excluded = parse_csv(exclude_sections)
    validate_sections(excluded)
    include_paths = list(include_paths or [])
    interactive_mode = not (run_all or selected_modules or profile)

    if not interactive_mode:
        if profile:
            selected_keys = modules_for_profile(profile, MODULES)
            console.print(f"[dim]Scan profile:[/dim] {SCAN_PROFILES[profile].label}")
        else:
            selected_keys = selected_modules or list(MODULES.keys())
        invalid = [key for key in selected_keys if key not in MODULES]
        if invalid:
            raise ValueError(f"Unknown scanner module(s): {', '.join(invalid)}")
        target, use_become = target_from_options(
            host_os,
            target_connection,
            target_name,
            target_host,
            target_user,
            target_port,
            target_identity_file,
            target_become,
        )
    else:
        selected_profile, selected_keys = _select_profile(MODULES)
        profile = selected_profile
        console.print(f"[dim]Selected modules:[/dim] {', '.join(selected_keys)}")
        if _ask_bool("Fine-tune modules manually?", default=False):
            selected_keys = _select_modules(MODULES, preselected=selected_keys)

        output = _ask_text("Output directory for playbooks:", default=output)
        if "config_files" in selected_keys or "deployments" in selected_keys or "users" in selected_keys:
            console.print(Panel(
                "Secret files (private keys, .env files, NetworkManager Wi-Fi profiles) and password hashes "
                "are skipped by default and listed as manual work. Including them makes the bundle sensitive.",
                title="Secrets",
                expand=False,
            ))
            include_secrets = _ask_bool("Include secrets in the bundle?", default=include_secrets)
        extra = _ask_text("Extra files or folders to copy (comma-separated, optional):")
        include_paths += sorted(parse_csv(extra))
        if include_paths and "config_files" not in selected_keys:
            selected_keys.append("config_files")
        target, use_become = _configure_target(host_os)

    if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0 and host_os == "linux":
        console.print("[yellow]Not running as root:[/yellow] [dim]some config files, other users' crontabs and SSH keys cannot be read. Run with sudo for a complete scan.[/dim]")

    if include_paths and "config_files" not in selected_keys:
        selected_keys.append("config_files")

    console.print("\n[bold]Scanning...[/bold]")

    def print_progress(message: str) -> None:
        console.print(f"  [cyan]→[/cyan] {message.removeprefix('Scanning ').removesuffix('...')}")

    options = ScanOptions(include_secrets=include_secrets, include_paths=include_paths)
    scan_results = scan_selected_modules(selected_keys, on_progress=print_progress, options=options)
    if save_snapshot_path:
        snapshot = save_snapshot(scan_results, save_snapshot_path)
        console.print(f"  [green]✓[/green] Scan snapshot written to: [bold]{snapshot}[/bold]")

    _generate(scan_results, output, excluded, interactive_mode, target, use_become, target_hostname)


def _generate(
    scan_results: dict,
    output: str,
    excluded: set[str],
    interactive: bool,
    target: TargetConfig | None,
    use_become: bool | None,
    target_hostname: str | None,
) -> None:
    scan_results, excluded = _review_sections(scan_results, excluded, interactive=interactive)
    if excluded:
        console.print(f"\n[dim]Excluded sections:[/dim] {', '.join(sorted(excluded))}")
        meta = scan_results.get(META_KEY)
        if isinstance(meta, dict):
            meta["excluded_sections"] = sorted(excluded)

    console.print("\n[bold]Generating playbook...[/bold]")
    playbook_path, inventory_path = write_generated_playbook(
        scan_results, output, target=target, use_become=use_become, target_hostname=target_hostname,
    )
    print_result(scan_results, output, playbook_path, inventory_path)


def generate_from_snapshot(
    snapshot_path: str,
    output: str,
    exclude_sections: str | None = None,
    target: TargetConfig | None = None,
    use_become: bool | None = None,
    target_hostname: str | None = None,
) -> None:
    from replibook.models.serialization import load_snapshot, scan_results_from_snapshot

    excluded = parse_csv(exclude_sections)
    validate_sections(excluded)
    scan_results = scan_results_from_snapshot(load_snapshot(snapshot_path))
    meta = get_meta(scan_results)
    console.print(Panel(
        f"[bold cyan]Replibook v{__version__}[/bold cyan]\n"
        f"Generating from snapshot of [bold]{meta.get('hostname', '?')}[/bold] "
        f"[dim]({meta.get('host_os', '?')}, scanned {meta.get('generated_at', '?')})[/dim]",
        expand=False,
    ))
    if use_become is None and meta.get("host_os") == "linux":
        use_become = True
    _generate(scan_results, output, excluded, False, target, use_become, target_hostname)
