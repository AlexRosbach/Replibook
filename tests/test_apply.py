from __future__ import annotations

import json

import pytest

pytest.importorskip("rich")
pytest.importorskip("questionary")

from replibook import apply as apply_module  # noqa: E402
from replibook.apply import (  # noqa: E402
    build_command,
    is_vault_encrypted,
    network_risk,
    parse_installed_collections,
    parse_switches,
    playbook_info,
)
from replibook.runtime import write_generated_playbook  # noqa: E402


def test_parse_switches():
    enabled, variables = parse_switches(["network,scheduled_tasks"], ["hostname"])
    assert enabled == ["network", "scheduled_tasks"]
    assert variables == {
        "replibook_apply_network": True,
        "replibook_apply_scheduled_tasks": True,
        "replibook_set_hostname": False,
    }
    with pytest.raises(ValueError):
        parse_switches(["bogus"], None)


def test_build_command(tmp_path):
    command = build_command(
        "ansible-playbook", tmp_path / "p.yml", tmp_path / "i.ini", check=True, diff=True, tags="packages",
        skip_tags="docker", limit="web", ask_become_pass=True, ask_vault_pass=True,
        variables={"replibook_apply_network": True}, extra_vars=["foo=bar"], verbose=2,
    )
    assert command[:4] == ["ansible-playbook", "-i", str(tmp_path / "i.ini"), str(tmp_path / "p.yml")]
    for flag in ("--check", "--diff", "--ask-become-pass", "--ask-vault-pass", "-vv"):
        assert flag in command
    assert command[command.index("--tags") + 1] == "packages"
    assert command[command.index("--skip-tags") + 1] == "docker"
    assert json.loads(command[command.index("-e") + 1]) == {"replibook_apply_network": True}
    assert "foo=bar" in command
    file_cmd = build_command("ap", tmp_path / "p", tmp_path / "i", ask_vault_pass=True, vault_password_file="/v")
    assert "--ask-vault-pass" not in file_cmd and "/v" in file_cmd


def test_network_risk_for_generated_playbook(linux_scan, tmp_path):
    playbook, _ = write_generated_playbook(linux_scan, str(tmp_path))
    info = playbook_info(tmp_path / playbook.split("/")[-1])
    assert info["generated"] is True
    assert info["vars_files"] == ["web01_secrets.yml"]
    from pathlib import Path

    assert network_risk(Path(playbook), []) is False
    assert network_risk(Path(playbook), ["scheduled_tasks"]) is False
    assert network_risk(Path(playbook), ["network"]) is True
    assert network_risk(Path(playbook), ["firewall"]) is True


def test_network_risk_for_foreign_playbook(tmp_path):
    playbook = tmp_path / "site.yml"
    playbook.write_text("- hosts: all\n  tasks:\n    - community.general.nmcli:\n        conn_name: x\n")
    assert network_risk(playbook, []) is True
    plain = tmp_path / "plain.yml"
    plain.write_text("- hosts: all\n  tasks:\n    - ansible.builtin.apt:\n        name: git\n      environment:\n        gateway: x\n")
    assert network_risk(plain, []) is False


def test_vault_and_collections(tmp_path):
    secret = tmp_path / "s.yml"
    secret.write_text("$ANSIBLE_VAULT;1.1;AES256\n6162\n")
    assert is_vault_encrypted(secret)
    secret.write_text("plain: true\n")
    assert not is_vault_encrypted(secret)
    output = json.dumps({"/usr/share/ansible/collections": {"community.general": {"version": "9.0.0"}}, "/x": {"ansible.posix": {"version": "1.5"}}})
    assert parse_installed_collections(output) == {"community.general", "ansible.posix"}
    assert parse_installed_collections("not json") == set()


def test_requirements_parsing(tmp_path):
    requirements = tmp_path / "requirements.yml"
    requirements.write_text("collections:\n  - name: community.general\n  - ansible.posix\n")
    assert apply_module._requirements_collections(requirements) == ["community.general", "ansible.posix"]
    assert apply_module._requirements_collections(None) == apply_module.DEFAULT_COLLECTIONS


def test_apply_refuses_unattended_network_changes(linux_scan, tmp_path, monkeypatch):
    playbook, inventory = write_generated_playbook(linux_scan, str(tmp_path))
    monkeypatch.setattr(apply_module, "_command_path", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(apply_module, "missing_collections", lambda required: [])
    calls = []
    monkeypatch.setattr(apply_module.subprocess, "call", lambda cmd: calls.append(cmd) or 0)

    with pytest.raises(SystemExit) as exc:
        apply_module.apply_playbook(playbook, inventory, yes=True, enable=["network"])
    assert exc.value.code == 1
    assert not calls

    with pytest.raises(SystemExit) as exc:
        apply_module.apply_playbook(playbook, inventory, yes=True, enable=["scheduled_tasks"], tags="services")
    assert exc.value.code == 0
    command = calls[-1]
    assert command[0] == "/usr/bin/ansible-playbook"
    assert "--tags" in command and "services" in command
    assert json.loads(command[command.index("-e") + 1]) == {"replibook_apply_scheduled_tasks": True}
