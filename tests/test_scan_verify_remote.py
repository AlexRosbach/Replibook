from __future__ import annotations

import json
import subprocess
import sys
import zipfile

import pytest

from replibook import scan as scan_module
from replibook.models.scan_result import FileInfo, GroupInfo, PackageInfo, ScheduledTaskInfo, ServiceInfo, UserInfo
from replibook.models.serialization import META_KEY, to_serializable
from replibook.remote import build_agent, remote_scan
from replibook.scanner.base import BaseScanner
from replibook.verify import include_paths_from_snapshot, modules_from_snapshot, verify_results


class _Broken(BaseScanner):
    def scan(self):
        raise RuntimeError("boom")


class _Accounts(BaseScanner):
    def scan(self):
        return [GroupInfo(name="devs", gid=1001), UserInfo(name="alice")]


def test_scan_isolates_failures_and_splits_users(monkeypatch):
    modules = {
        "packages": ("Packages", "", _Broken),
        "users": ("Users", "", _Accounts),
    }
    monkeypatch.setattr(scan_module, "module_labels", lambda host_os: modules)
    results = scan_module.scan_selected_modules(["packages", "users"])
    assert results["packages"] == []
    assert "boom" in results[META_KEY]["errors"]["packages"]
    assert [u.name for u in results["users"]] == ["alice"]
    assert [g.name for g in results["groups"]] == ["devs"]
    assert results[META_KEY]["modules"] == ["packages", "users"]


def test_scan_rejects_unknown_module():
    with pytest.raises(ValueError):
        scan_module.scan_selected_modules(["nope"])


def test_verify_reports_missing_and_different():
    source = to_serializable({
        META_KEY: {"modules": ["packages", "services", "config_files", "users", "scheduled_tasks"]},
        "packages": [PackageInfo(name="nginx", manager="apt"), PackageInfo(name="tool", manager="apt", source="local")],
        "services": [ServiceInfo(name="nginx", enabled=True, state="started")],
        "config_files": [FileInfo(path="/etc/a", sha256="1"), FileInfo(path="/etc/b", sha256="2"), FileInfo(path="/etc/c", skipped_reason="secret")],
        "users": [UserInfo(name="alice", groups=["sudo"])],
        "groups": [],
        "scheduled_tasks": [ScheduledTaskInfo(name="x", source="crontab:alice", schedule="* * * * *", command="run", user="alice")],
    })
    current = to_serializable({
        "packages": [],
        "services": [ServiceInfo(name="nginx", enabled=False, state="started")],
        "config_files": [FileInfo(path="/etc/a", sha256="1"), FileInfo(path="/etc/b", sha256="9")],
        "users": [UserInfo(name="alice", groups=[])],
        "scheduled_tasks": [],
    })
    findings = {(f.section, f.item, f.severity) for f in verify_results(source, current)}
    assert ("packages", "nginx (apt)", "missing") in findings
    assert not any(item.startswith("tool") for _, item, _ in findings)
    assert ("services", "nginx", "different") in findings
    assert ("config_files", "/etc/b", "different") in findings
    assert not any(item == "/etc/c" for _, item, _ in findings)
    assert ("users", "alice", "different") in findings
    assert any(section == "scheduled_tasks" for section, _, _ in findings)

    assert verify_results(source, source) == []
    assert modules_from_snapshot(source) == ["packages", "services", "config_files", "users", "scheduled_tasks"]
    assert modules_from_snapshot({"packages": [], "groups": [], "users": []}) == ["packages", "users"]


def test_agent_zipapp_runs_standalone(tmp_path):
    agent = build_agent(tmp_path / "agent.pyz")
    names = zipfile.ZipFile(agent).namelist()
    assert "__main__.py" in names
    assert "replibook/agent.py" in names
    assert not any(name.startswith(("replibook/generator", "replibook/gui")) for name in names)
    assert "replibook/main.py" not in names

    output = tmp_path / "snap.json"
    # -I isolates from the source checkout so only the zipapp code is used.
    result = subprocess.run(
        [sys.executable, "-I", str(agent), "--modules", "system", "--output", str(output)],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(output.read_text())
    assert data["system"][0]["hostname"]
    assert data[META_KEY]["modules"] == ["system"]


def test_remote_scan_commands(tmp_path):
    calls = []

    def runner(cmd, check=False):
        calls.append(cmd)
        if cmd[0] == "scp" and not str(cmd[-1]).startswith(("host", "alice@")):
            (tmp_path / "out.json").write_text("{}")
        return subprocess.CompletedProcess(cmd, 0)

    out = remote_scan(
        "host.example", ["system", "packages"], tmp_path / "out.json", user="alice", port=2222,
        identity_file="/k", include_secrets=True, include_paths=["/opt/app dir"], runner=runner, echo=lambda m: None,
    )
    assert out.exists()
    upload, run, download, cleanup = calls
    assert upload[:2] == ["scp", "-q"] and "-P" in upload and upload[-1].startswith("alice@host.example:/tmp/replibook-agent-")
    assert run[:2] == ["ssh", "-t"] and "-p" in run and "2222" in run
    command = run[-1]
    assert command.startswith("sudo python3 /tmp/replibook-agent-")
    assert "--modules system,packages" in command and "--include-secrets" in command
    assert "'/opt/app dir'" in command
    assert "chown" in command
    assert download[-1] == str(tmp_path / "out.json")
    assert cleanup[0] == "ssh" and "rm -f" in cleanup[-1]


def test_remote_scan_cleans_up_on_failure(tmp_path):
    calls = []

    def runner(cmd, check=False):
        calls.append(cmd)
        if cmd[:2] == ["ssh", "-t"]:
            raise subprocess.CalledProcessError(1, cmd)
        return subprocess.CompletedProcess(cmd, 0)

    with pytest.raises(subprocess.CalledProcessError):
        remote_scan("h", ["system"], tmp_path / "o.json", sudo=False, runner=runner, echo=lambda m: None)
    assert "rm -f" in calls[-1][-1]
    assert not calls[1][-1].startswith("sudo")


def test_include_paths_from_snapshot():
    snapshot = to_serializable({"config_files": [
        FileInfo(path="/opt/app/a.conf", kind="include"), FileInfo(path="/etc/x", kind="config"),
    ]})
    assert include_paths_from_snapshot(snapshot) == ["/opt/app/a.conf"]
