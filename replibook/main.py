from typing import List, Optional

import typer
from click.core import ParameterSource

from replibook.profiles import DEFAULT_SCAN_PROFILE
from replibook.version import __version__

app = typer.Typer(
    name="replibook",
    help="Scan a Linux, macOS or Windows host and generate an Ansible playbook that sets it up again.",
    add_completion=False,
    invoke_without_command=True,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"Replibook v{__version__}")
        raise typer.Exit()


SCAN_OPTION_NAMES = (
    "output",
    "run_all",
    "modules",
    "profile",
    "exclude_sections",
    "save_snapshot",
    "target_connection",
    "target_name",
    "target_host",
    "target_user",
    "target_port",
    "target_identity_file",
    "target_become",
    "include_secrets",
    "include_path",
    "target_hostname",
)


def _run_scan(**kwargs) -> None:
    from replibook.cli import run

    try:
        run(
            output=kwargs["output"],
            run_all=kwargs["run_all"],
            selected_modules=_parse_modules(kwargs["modules"]),
            profile=kwargs["profile"],
            exclude_sections=kwargs["exclude_sections"],
            save_snapshot_path=kwargs["save_snapshot"],
            target_connection=kwargs["target_connection"],
            target_name=kwargs["target_name"],
            target_host=kwargs["target_host"],
            target_user=kwargs["target_user"],
            target_port=kwargs["target_port"],
            target_identity_file=kwargs["target_identity_file"],
            target_become=kwargs["target_become"],
            include_secrets=kwargs["include_secrets"],
            include_paths=list(kwargs["include_path"] or []),
            target_hostname=kwargs["target_hostname"],
        )
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1)


def _output_option() -> str:
    return typer.Option("./playbooks", "--output", "-o", help="Output directory for generated playbooks")


def _run_all_option() -> bool:
    return typer.Option(False, "--all", "-a", help="Run all scanner modules without interactive selection")


def _modules_option() -> str | None:
    return typer.Option(
        None,
        "--modules",
        help="Comma-separated scanner keys to run non-interactively, e.g. system,packages,config_files",
    )


def _profile_option() -> str | None:
    return typer.Option(
        None,
        "--profile",
        help=(
            "Scan profile to use instead of --all, e.g. rebuild, role, workstation, web_server, "
            f"database_server, terminal_server, automation_node, container_host, full. Default guided profile: {DEFAULT_SCAN_PROFILE}"
        ),
    )


def _exclude_sections_option() -> str | None:
    return typer.Option(
        None,
        "--exclude-sections",
        help="Comma-separated generated sections to omit after scan preview, e.g. network,scheduled_tasks",
    )


def _save_snapshot_option() -> str | None:
    return typer.Option(None, "--save-snapshot", help="Also write the raw scan data to this JSON file")


def _target_connection_option() -> str:
    return typer.Option("local", "--target-connection", help="Inventory connection type: local or ssh")


def _target_name_option() -> str | None:
    return typer.Option(None, "--target-name", help="Inventory host name")


def _target_host_option() -> str | None:
    return typer.Option(None, "--target-host", help="Target IP address or hostname for SSH inventory")


def _target_user_option() -> str | None:
    return typer.Option(None, "--target-user", help="SSH user for generated inventory")


def _target_port_option() -> int | None:
    return typer.Option(None, "--target-port", help="SSH port for generated inventory")


def _target_identity_file_option() -> str | None:
    return typer.Option(None, "--target-key", help="SSH private key path for generated inventory")


def _target_become_option() -> bool | None:
    return typer.Option(
        None,
        "--target-become/--no-target-become",
        help="Override become/sudo usage in the generated playbook",
    )


def _include_secrets_option() -> bool:
    return typer.Option(
        False,
        "--include-secrets",
        help="Capture secret files (private keys, .env, Wi-Fi profiles) and password hashes. Makes the bundle sensitive.",
    )


def _include_path_option() -> Optional[List[str]]:
    return typer.Option(
        None,
        "--include-path",
        help="Extra file or directory to copy to the target (repeatable), e.g. --include-path /opt/myapp/config",
    )


def _target_hostname_option() -> str | None:
    return typer.Option(
        None,
        "--target-hostname",
        help="Hostname to set on the target (default: the source hostname)",
    )


def _version_option() -> bool:
    return typer.Option(None, "--version", callback=_version_callback, is_eager=True, help="Show version and exit")


def _parse_modules(value: str | None) -> Optional[List[str]]:
    if not value:
        return None
    parsed = [item.strip() for item in value.split(",") if item.strip()]
    if not parsed:
        raise ValueError("--modules must include at least one scanner key")
    return parsed


def _resolve_scan_option(ctx: typer.Context, name: str, value: object) -> object:
    """Return an explicitly provided scan value, else inherit an explicitly provided parent callback value."""
    if ctx.get_parameter_source(name) is not ParameterSource.DEFAULT:
        return value

    parent = ctx.parent
    if parent and parent.get_parameter_source(name) is not ParameterSource.DEFAULT:
        return parent.params.get(name, value)

    return value


def _has_explicit_scan_option(ctx: typer.Context) -> bool:
    return any(ctx.get_parameter_source(name) is not ParameterSource.DEFAULT for name in SCAN_OPTION_NAMES)


@app.callback()
def default(
    ctx: typer.Context,
    output: str = _output_option(),
    run_all: bool = _run_all_option(),
    modules: str | None = _modules_option(),
    profile: str | None = _profile_option(),
    exclude_sections: str | None = _exclude_sections_option(),
    save_snapshot: str | None = _save_snapshot_option(),
    target_connection: str = _target_connection_option(),
    target_name: str | None = _target_name_option(),
    target_host: str | None = _target_host_option(),
    target_user: str | None = _target_user_option(),
    target_port: int | None = _target_port_option(),
    target_identity_file: str | None = _target_identity_file_option(),
    target_become: bool | None = _target_become_option(),
    include_secrets: bool = _include_secrets_option(),
    include_path: Optional[List[str]] = _include_path_option(),
    target_hostname: str | None = _target_hostname_option(),
    version: bool = _version_option(),
) -> None:
    if ctx.invoked_subcommand is not None:
        return
    if not _has_explicit_scan_option(ctx):
        from replibook.wizard import run_wizard

        run_wizard(output=output)
        return

    _run_scan(**{name: ctx.params[name] for name in SCAN_OPTION_NAMES})


@app.command()
def scan(
    ctx: typer.Context,
    output: str = _output_option(),
    run_all: bool = _run_all_option(),
    modules: str | None = _modules_option(),
    profile: str | None = _profile_option(),
    exclude_sections: str | None = _exclude_sections_option(),
    save_snapshot: str | None = _save_snapshot_option(),
    target_connection: str = _target_connection_option(),
    target_name: str | None = _target_name_option(),
    target_host: str | None = _target_host_option(),
    target_user: str | None = _target_user_option(),
    target_port: int | None = _target_port_option(),
    target_identity_file: str | None = _target_identity_file_option(),
    target_become: bool | None = _target_become_option(),
    include_secrets: bool = _include_secrets_option(),
    include_path: Optional[List[str]] = _include_path_option(),
    target_hostname: str | None = _target_hostname_option(),
    version: bool = _version_option(),
) -> None:
    """Scan this machine and generate a playbook bundle."""
    resolved = {name: _resolve_scan_option(ctx, name, ctx.params[name]) for name in SCAN_OPTION_NAMES}
    _run_scan(**resolved)


@app.command()
def generate(
    snapshot: str = typer.Argument(..., help="Snapshot JSON written by scan, remote-scan or --save-snapshot"),
    output: str = _output_option(),
    exclude_sections: str | None = _exclude_sections_option(),
    target_connection: str = _target_connection_option(),
    target_name: str | None = _target_name_option(),
    target_host: str | None = _target_host_option(),
    target_user: str | None = _target_user_option(),
    target_port: int | None = _target_port_option(),
    target_identity_file: str | None = _target_identity_file_option(),
    target_become: bool | None = _target_become_option(),
    target_hostname: str | None = _target_hostname_option(),
) -> None:
    """Generate a playbook bundle from a saved snapshot (e.g. one taken on another host)."""
    from replibook.cli import generate_from_snapshot, target_from_options
    from replibook.models.serialization import load_snapshot

    try:
        host_os = (load_snapshot(snapshot).get("_meta") or {}).get("host_os", "linux")
        target, use_become = target_from_options(
            host_os, target_connection, target_name, target_host, target_user, target_port,
            target_identity_file, target_become,
        )
        generate_from_snapshot(
            snapshot, output, exclude_sections=exclude_sections, target=target,
            use_become=use_become, target_hostname=target_hostname,
        )
    except (ValueError, OSError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1)


@app.command("remote-scan")
def remote_scan(
    host: str = typer.Argument(..., help="SSH host to scan, e.g. old-server.example.com"),
    user: str | None = typer.Option(None, "--user", "-u", help="SSH user"),
    port: int | None = typer.Option(None, "--port", "-p", help="SSH port"),
    identity_file: str | None = typer.Option(None, "--key", help="SSH private key"),
    profile: str = typer.Option("rebuild", "--profile", help="Scan profile (see `replibook profiles`)"),
    modules: str | None = typer.Option(None, "--modules", help="Comma-separated scanner keys instead of a profile"),
    sudo: bool = typer.Option(True, "--sudo/--no-sudo", help="Run the scan with sudo on the remote host (recommended)"),
    include_secrets: bool = _include_secrets_option(),
    include_path: Optional[List[str]] = _include_path_option(),
    python: str = typer.Option("python3", "--python", help="Python interpreter on the remote host"),
    output: str = _output_option(),
    snapshot: str | None = typer.Option(None, "--snapshot", help="Where to store the fetched snapshot (default: <output>/<host>_scan.json)"),
    no_generate: bool = typer.Option(False, "--no-generate", help="Only fetch the snapshot"),
    exclude_sections: str | None = _exclude_sections_option(),
    target_connection: str = typer.Option("ssh", "--target-connection", help="Inventory connection type: local or ssh"),
    target_name: str | None = _target_name_option(),
    target_host: str | None = typer.Option(None, "--target-host", help="The NEW host to set up (default: the scanned host)"),
    target_user: str | None = _target_user_option(),
    target_port: int | None = _target_port_option(),
    target_identity_file: str | None = _target_identity_file_option(),
    target_hostname: str | None = _target_hostname_option(),
) -> None:
    """Scan another machine over SSH (no installation needed there) and generate a bundle locally."""
    import subprocess
    from pathlib import Path

    from replibook.cli import console, generate_from_snapshot, target_from_options
    from replibook.modules import module_labels
    from replibook.profiles import modules_for_profile
    from replibook.remote import remote_scan as do_remote_scan

    try:
        selected = _parse_modules(modules) or modules_for_profile(profile, module_labels("linux"))
        snapshot_path = Path(snapshot) if snapshot else Path(output) / f"{host.replace(':', '_')}_scan.json"
        do_remote_scan(
            host, selected, snapshot_path, user=user, port=port, identity_file=identity_file, sudo=sudo,
            include_secrets=include_secrets, include_paths=list(include_path or []), python=python,
            echo=lambda message: console.print(f"[cyan]→[/cyan] {message}"),
        )
    except subprocess.CalledProcessError as exc:
        typer.echo(f"Error: remote command failed with exit code {exc.returncode}: {' '.join(exc.cmd[:2])} ...", err=True)
        raise typer.Exit(exc.returncode or 1)
    except (ValueError, OSError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1)

    if no_generate:
        return
    try:
        from replibook.models.serialization import load_snapshot

        source_os = (load_snapshot(snapshot_path).get("_meta") or {}).get("host_os", "linux")
        target, use_become = target_from_options(
            source_os, target_connection, target_name or ("target" if target_host else host),
            target_host or host, target_user or user, target_port or port, target_identity_file or identity_file, None,
        )
        generate_from_snapshot(
            str(snapshot_path), output, exclude_sections=exclude_sections, target=target,
            use_become=use_become, target_hostname=target_hostname,
        )
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1)
    if not target_host:
        console.print(f"[yellow]Note:[/yellow] the inventory points to the scanned host {host}. Use --target-host to set up a different machine.")


@app.command()
def verify(
    snapshot: str = typer.Argument(..., help="Snapshot of the source host (written next to the playbook)"),
    strict_versions: bool = typer.Option(False, "--strict-versions", help="Also report package version differences"),
    json_output: bool = typer.Option(False, "--json", help="Print findings as JSON"),
) -> None:
    """Scan this host and check that it matches a source snapshot (run after apply)."""
    import json
    from dataclasses import asdict

    from rich.console import Console
    from rich.table import Table

    from replibook.models.serialization import load_snapshot, to_serializable
    from replibook.scan import scan_selected_modules
    from replibook.scanner.base import ScanOptions
    from replibook.verify import include_paths_from_snapshot, modules_from_snapshot, verify_results

    console = Console(stderr=json_output)
    source = load_snapshot(snapshot)
    modules = [m for m in modules_from_snapshot(source) if m != "network"]
    console.print(f"Scanning this host with: {', '.join(modules)}")
    options = ScanOptions(include_paths=include_paths_from_snapshot(source))
    current = scan_selected_modules(modules, on_progress=lambda m: console.print(f"  [cyan]→[/cyan] {m}"), options=options)

    findings = verify_results(source, to_serializable(current), ignore_versions=not strict_versions)
    problems = [f for f in findings if f.severity != "info"]

    if json_output:
        typer.echo(json.dumps([asdict(f) for f in findings], indent=2))
    elif not findings:
        console.print("[green]✓ This host matches the source snapshot.[/green]")
    else:
        table = Table(title=f"Differences to {snapshot}")
        table.add_column("Section")
        table.add_column("Item", overflow="fold")
        table.add_column("Problem", overflow="fold")
        for finding in findings:
            color = {"missing": "red", "different": "yellow"}.get(finding.severity, "dim")
            table.add_row(finding.section, finding.item, f"[{color}]{finding.problem}[/{color}]")
        console.print(table)
        console.print(f"{len(problems)} problem(s), {len(findings) - len(problems)} note(s).")
    raise typer.Exit(1 if problems else 0)


@app.command()
def modules() -> None:
    """List scanner keys available on this platform."""
    from replibook.modules import module_labels
    from replibook.utils import detect_os

    host_os = detect_os()
    typer.echo(f"Detected backend: {host_os}")
    for key, (label, description, _) in module_labels(host_os).items():
        typer.echo(f"{key}\t{label}\t{description}")


@app.command()
def profiles() -> None:
    """List scan profiles for practical, role-oriented scans."""
    from replibook.profiles import profile_choices

    for profile in profile_choices():
        typer.echo(f"{profile.key}\t{profile.label}\t{profile.description}\tmodules={','.join(profile.modules)}")


@app.command("diff")
def diff(
    before: str = typer.Argument(..., help="Earlier scan snapshot JSON"),
    after: str = typer.Argument(..., help="Later scan snapshot JSON"),
) -> None:
    """Compare two scan snapshots and show added, removed and changed items."""
    import json

    from replibook.review import diff_snapshots, load_snapshot

    result = diff_snapshots(load_snapshot(before), load_snapshot(after))
    typer.echo(json.dumps(result, indent=2, sort_keys=True))


@app.command("remote-recipe")
def remote_recipe(
    host: str = typer.Argument(..., help="SSH host to scan"),
    user: str | None = typer.Option(None, "--user", "-u", help="SSH user"),
    port: int = typer.Option(22, "--port", "-p", help="SSH port"),
    output: str = typer.Option("./playbooks", "--output", "-o", help="Local output folder"),
) -> None:
    """Print the commands for scanning a remote host and rebuilding it elsewhere."""
    user_part = f" --user {user}" if user else ""
    port_part = f" --port {port}" if port != 22 else ""
    typer.echo("1. Scan the existing host over SSH (nothing is installed there; needs python3 >= 3.9):")
    typer.echo(f"   replibook remote-scan {host}{user_part}{port_part} --profile rebuild --output {output} --target-host NEW_HOST")
    typer.echo("")
    typer.echo("2. Review the bundle, then dry-run and apply it to the new host:")
    typer.echo(f"   replibook apply {output}/<host>_playbook.yml --inventory {output}/inventory.ini --check")
    typer.echo(f"   replibook apply {output}/<host>_playbook.yml --inventory {output}/inventory.ini --ask-become-pass")
    typer.echo("")
    typer.echo("3. Check the result on the new host:")
    typer.echo("   replibook verify <host>_scan.json")
    typer.echo("")
    typer.echo("Drift check later:")
    typer.echo(f"   replibook remote-scan {host}{user_part}{port_part} --no-generate --snapshot ./{host}-new.json")
    typer.echo(f"   replibook diff {output}/<host>_scan.json ./{host}-new.json")


@app.command()
def gui() -> None:
    """Start the Replibook desktop app."""
    from replibook.gui.app import main as gui_main

    gui_main()


@app.command()
def apply(
    playbook: str = typer.Argument(..., help="Generated playbook file"),
    inventory: str = typer.Option("inventory.ini", "--inventory", "-i", help="Inventory file to use"),
    check: bool = typer.Option(False, "--check", help="Run Ansible in check mode (dry run)"),
    diff: bool = typer.Option(False, "--diff", help="Show file differences"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt"),
    install_deps: bool = typer.Option(False, "--install-deps", help="Install Ansible and required collections if missing"),
    confirm_network_changes: bool = typer.Option(False, "--confirm-network-changes", help="Allow non-interactive apply of network changes"),
    tags: str | None = typer.Option(None, "--tags", "-t", help="Only run these sections, e.g. packages,config_files"),
    skip_tags: str | None = typer.Option(None, "--skip-tags", help="Skip these sections"),
    limit: str | None = typer.Option(None, "--limit", "-l", help="Limit to inventory hosts"),
    ask_become_pass: bool = typer.Option(False, "--ask-become-pass", "-K", help="Ask for the sudo password"),
    ask_vault_pass: bool = typer.Option(False, "--ask-vault-pass", help="Ask for the vault password of an encrypted secrets file"),
    vault_password_file: str | None = typer.Option(None, "--vault-password-file", help="Vault password file"),
    enable: Optional[List[str]] = typer.Option(None, "--enable", help="Enable optional parts: network, firewall, scheduled_tasks, local_images, windows"),
    disable: Optional[List[str]] = typer.Option(None, "--disable", help="Disable default parts: hostname, passwords, preserve_ids, os_check"),
    extra_vars: Optional[List[str]] = typer.Option(None, "--extra-vars", "-e", help="Extra Ansible variables (repeatable)"),
    verbose: int = typer.Option(0, "--verbose", "-v", count=True, help="Ansible verbosity (-v, -vv, ...)"),
) -> None:
    """Apply a generated playbook with ansible-playbook."""
    from replibook.apply import apply_playbook

    apply_playbook(
        playbook=playbook,
        inventory=inventory,
        check=check,
        yes=yes,
        install_deps=install_deps,
        confirm_network_changes=confirm_network_changes,
        diff=diff,
        tags=tags,
        skip_tags=skip_tags,
        limit=limit,
        ask_become_pass=ask_become_pass,
        ask_vault_pass=ask_vault_pass,
        vault_password_file=vault_password_file,
        enable=list(enable or []),
        disable=list(disable or []),
        extra_vars=list(extra_vars or []),
        verbose=verbose,
    )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
