from __future__ import annotations

import json

import pytest

typer_testing = pytest.importorskip("typer.testing")
pytest.importorskip("rich")
pytest.importorskip("questionary")

from replibook.main import app  # noqa: E402
from replibook.models.serialization import save_snapshot  # noqa: E402
from replibook.version import __version__  # noqa: E402

runner = typer_testing.CliRunner()


def test_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_modules_and_profiles():
    result = runner.invoke(app, ["modules"])
    assert result.exit_code == 0
    for key in ("system", "repositories", "packages", "config_files", "users", "services"):
        assert key in result.output
    result = runner.invoke(app, ["profiles"])
    assert result.exit_code == 0
    assert "rebuild" in result.output


def test_generate_from_snapshot(linux_scan, tmp_path):
    snapshot = save_snapshot(linux_scan, tmp_path / "web01_scan.json")
    out = tmp_path / "out"
    result = runner.invoke(app, [
        "generate", str(snapshot), "--output", str(out),
        "--target-connection", "ssh", "--target-host", "10.0.0.9", "--target-user", "admin",
        "--exclude-sections", "network", "--target-hostname", "web02",
    ])
    assert result.exit_code == 0, result.output
    playbook = (out / "web01_playbook.yml").read_text()
    assert "replibook_hostname: web02" in playbook
    assert "Configure NetworkManager connection" not in playbook
    assert "ansible_host=10.0.0.9" in (out / "inventory.ini").read_text()


def test_generate_rejects_unknown_section(linux_scan, tmp_path):
    snapshot = save_snapshot(linux_scan, tmp_path / "s.json")
    result = runner.invoke(app, ["generate", str(snapshot), "--output", str(tmp_path / "o"), "--exclude-sections", "bogus"])
    assert result.exit_code == 1


def test_scan_non_interactive(tmp_path):
    out = tmp_path / "out"
    result = runner.invoke(app, ["scan", "--modules", "system", "--output", str(out)])
    assert result.exit_code == 0, result.output
    assert list(out.glob("*_playbook.yml"))
    assert list(out.glob("*_scan.json"))


def test_verify_against_own_snapshot(tmp_path):
    out = tmp_path / "out"
    assert runner.invoke(app, ["scan", "--modules", "system", "--output", str(out)]).exit_code == 0
    snapshot = next(out.glob("*_scan.json"))
    result = runner.invoke(app, ["verify", str(snapshot), "--json"])
    assert result.exit_code == 0, result.output
    findings = json.loads(result.stdout[result.stdout.index("["):])
    assert all(f["severity"] == "info" for f in findings)


def test_remote_recipe():
    result = runner.invoke(app, ["remote-recipe", "old.example.com", "--user", "admin"])
    assert result.exit_code == 0
    assert "replibook remote-scan old.example.com --user admin" in result.output


def test_apply_help():
    import re

    result = runner.invoke(app, ["apply", "--help"], env={"NO_COLOR": "1", "TERM": "dumb", "COLUMNS": "200"})
    assert result.exit_code == 0
    output = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    for flag in ("--tags", "--enable", "--ask-become-pass", "--check"):
        assert flag in output
