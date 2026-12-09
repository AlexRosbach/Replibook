"""Scan another machine over SSH without installing Replibook there.

The scanner code only needs the Python standard library. `build_agent` packs it
into a zipapp, `remote_scan` copies the zipapp to the host with scp, runs it
with python3 (optionally through sudo), copies the snapshot back and removes
both files from the host again.
"""
from __future__ import annotations

import secrets
import shlex
import subprocess
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
# Modules that need third-party libraries and are not part of the agent.
_AGENT_EXCLUDE = {"gui", "generator", "cli.py", "main.py", "wizard.py", "apply.py", "runtime.py", "remote.py", "verify.py", "review.py"}
MIN_REMOTE_PYTHON = (3, 9)

Runner = Callable[..., subprocess.CompletedProcess]


def build_agent(destination: Path) -> Path:
    """Write a self-contained zipapp with the stdlib-only scanner code."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(PACKAGE_ROOT.rglob("*.py")):
            relative = path.relative_to(PACKAGE_ROOT)
            if relative.parts[0] in _AGENT_EXCLUDE or "__pycache__" in relative.parts:
                continue
            archive.write(path, f"replibook/{relative.as_posix()}")
        archive.writestr(
            "__main__.py",
            "import sys\n"
            f"if sys.version_info < {MIN_REMOTE_PYTHON!r}:\n"
            "    sys.exit('Replibook agent needs Python %d.%d or newer on the scanned host' % " + repr(MIN_REMOTE_PYTHON) + ")\n"
            "from replibook.agent import main\n"
            "raise SystemExit(main())\n",
        )
    return destination


def _ssh_options(port: int | None, identity_file: str | None, scp: bool = False) -> list[str]:
    options: list[str] = []
    if port:
        options += ["-P" if scp else "-p", str(port)]
    if identity_file:
        options += ["-i", identity_file]
    return options


def remote_scan(
    host: str,
    modules: list[str],
    output: Path,
    user: str | None = None,
    port: int | None = None,
    identity_file: str | None = None,
    sudo: bool = True,
    include_secrets: bool = False,
    include_paths: list[str] | None = None,
    python: str = "python3",
    runner: Runner = subprocess.run,
    echo: Callable[[str], None] = print,
) -> Path:
    destination = f"{user}@{host}" if user else host
    token = secrets.token_hex(4)
    remote_agent = f"/tmp/replibook-agent-{token}.pyz"
    remote_snapshot = f"/tmp/replibook-scan-{token}.json"

    with tempfile.TemporaryDirectory(prefix="replibook-agent-") as tmp:
        agent = build_agent(Path(tmp) / "replibook-agent.pyz")
        echo(f"Copying scan agent to {destination}...")
        runner(["scp", "-q", *_ssh_options(port, identity_file, scp=True), str(agent), f"{destination}:{remote_agent}"], check=True)

    agent_args = [python, remote_agent, "--modules", ",".join(modules), "--output", remote_snapshot]
    if include_secrets:
        agent_args.append("--include-secrets")
    for path in include_paths or []:
        agent_args += ["--include-path", path]
    agent_cmd = shlex.join(agent_args)
    if sudo:
        remote_cmd = f"sudo {agent_cmd} && sudo chown \"$(id -u):$(id -g)\" {shlex.quote(remote_snapshot)}"
    else:
        remote_cmd = agent_cmd

    try:
        echo(f"Scanning {destination} ({'with sudo' if sudo else 'without sudo'})...")
        # -t lets sudo ask for a password; progress output goes to the terminal.
        runner(["ssh", "-t", *_ssh_options(port, identity_file), destination, remote_cmd], check=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        runner(["scp", "-q", *_ssh_options(port, identity_file, scp=True), f"{destination}:{remote_snapshot}", str(output)], check=True)
        try:
            output.chmod(0o600)
        except OSError:
            pass
    finally:
        cleanup = f"rm -f {shlex.quote(remote_agent)} {shlex.quote(remote_snapshot)}"
        if sudo:
            cleanup = f"{cleanup} 2>/dev/null || sudo -n {cleanup}"
        runner(["ssh", *_ssh_options(port, identity_file), destination, cleanup], check=False)
    echo(f"Snapshot copied to {output}")
    return output
