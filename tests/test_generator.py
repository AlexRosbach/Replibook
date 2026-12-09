from __future__ import annotations

import os
import stat

import pytest
from conftest import assert_valid_tasks, iter_tasks, load_playbook

from replibook.generator.playbook import PlaybookGenerator, TargetConfig, bundle_relpath
from replibook.models.scan_result import PackageInfo, ServiceInfo, SystemConfigInfo
from replibook.models.serialization import META_KEY
from replibook.runtime import write_generated_playbook


def _generate(scan, tmp_path, **kwargs):
    playbook, inventory = write_generated_playbook(scan, str(tmp_path), **kwargs)
    return load_playbook(playbook), playbook, inventory


def _task(play, name):
    for task in iter_tasks(play["tasks"]):
        if task["name"] == name:
            return task
    raise AssertionError(f"task not found: {name}")


def _section(play, name):
    return next(task for task in play["tasks"] if task["name"] == name)


def test_bundle_files_and_structure(linux_scan, tmp_path):
    plays, playbook, inventory = _generate(linux_scan, tmp_path)
    assert len(plays) == 1
    play = plays[0]
    assert play["hosts"] == "replibook"
    assert play["become"] is True
    assert_valid_tasks(play["tasks"])
    assert_valid_tasks(play["handlers"])

    names = [task["name"] for task in play["tasks"]]
    assert names == [
        "Pre-flight checks", "Review summary", "System", "Package repositories", "Packages",
        "Users and groups", "Configuration files", "Run handlers for changed configuration",
        "Services", "Scheduled tasks", "Docker", "Network",
    ]
    for section in play["tasks"]:
        if "block" in section:
            assert section["tags"], section["name"]

    for name in ("inventory.ini", "requirements.yml", "web01_README.md", ".gitignore", "replibook-review.json", "web01_scan.json"):
        assert (tmp_path / name).exists(), name
    assert (tmp_path / "files/web01/etc/nginx/sites-available/app").read_text() == "server {}\n"
    assert not (tmp_path / "files/web01/etc/ssl/private/site.key").exists()
    assert stat.S_IMODE(os.stat(tmp_path / "web01_scan.json").st_mode) == 0o600


def test_vars_and_gates(linux_scan, tmp_path):
    play = _generate(linux_scan, tmp_path)[0][0]
    variables = play["vars"]
    assert variables["replibook_generated"] is True
    assert variables["replibook_source_family"] == "Debian"
    assert variables["replibook_hostname"] == "web01"
    assert variables["replibook_apply_network"] is False
    assert variables["replibook_apply_firewall"] is False
    assert variables["replibook_apply_scheduled_tasks"] is False
    assert variables["replibook_set_hostname"] is True
    assert variables["replibook_files"] == "{{ playbook_dir }}/files/web01"


def test_target_hostname_override(linux_scan, tmp_path):
    play = _generate(linux_scan, tmp_path, target_hostname="web02")[0][0]
    assert play["vars"]["replibook_hostname"] == "web02"


def test_secrets_are_split_out(linux_scan, tmp_path):
    play, playbook, _ = _generate(linux_scan, tmp_path)
    text = open(playbook, encoding="utf-8").read()
    assert "s3cret" not in text
    secrets = tmp_path / "web01_secrets.yml"
    assert secrets.exists()
    assert "s3cret" in secrets.read_text()
    assert stat.S_IMODE(os.stat(secrets).st_mode) == 0o600
    assert play[0]["vars_files"] == ["web01_secrets.yml"]
    assert "*_secrets.yml" in (tmp_path / ".gitignore").read_text()


def test_docker_section(linux_scan, tmp_path):
    play = _generate(linux_scan, tmp_path)[0][0]
    web = _task(play, "Run container web")["community.docker.docker_container"]
    assert web["restart_policy"] == "no"  # must stay a string, not YAML false
    assert web["env"]["MODE"] == ("UNSAFE", "{{ prod }}")
    assert "replibook_docker_env" in web["env"]["DB_PASSWORD"]
    assert web["networks"] == [{"name": "appnet"}]
    assert _task(play, "Run container web")["no_log"] is True
    names = [t["name"] for t in iter_tasks(play["tasks"])]
    assert "Run container demo-app-1" not in names  # handled by Compose
    assert _task(play, "Run container builder")["when"] == "replibook_apply_local_images | bool"
    assert _task(play, "Create Docker networks")["loop"] == ["appnet"]
    assert _task(play, "Deploy Compose project demo")["community.docker.docker_compose_v2"]["project_src"] == "/srv/demo"
    assert (tmp_path / "files/web01/srv/demo/compose.yml").exists()


def test_config_files(linux_scan, tmp_path):
    play = _generate(linux_scan, tmp_path)[0][0]
    sudoers = _task(play, "Copy configuration file /etc/sudoers.d/alice")["ansible.builtin.copy"]
    assert sudoers["validate"] == "/usr/sbin/visudo -cf %s"
    assert sudoers["mode"] == "0440"
    link = _task(play, "Link configuration file /etc/nginx/sites-enabled/app")["ansible.builtin.file"]
    assert link == {"src": "/etc/nginx/sites-available/app", "dest": "/etc/nginx/sites-enabled/app", "state": "link", "force": True}
    nginx = _task(play, "Copy configuration file /etc/nginx/sites-available/app")
    assert nginx["notify"] == ["Restart nginx"]
    unit = _task(play, "Copy systemd unit /etc/systemd/system/myapp.service")
    assert "Reload systemd" in unit["notify"]
    assert "Apply sysctl settings" in _task(play, "Copy configuration file /etc/sysctl.d/99-custom.conf")["notify"]
    assert _task(play, "Copy network file /etc/netplan/50-cloud.yaml")["when"] == "replibook_apply_network | bool"
    assert _task(play, "Copy firewall rules /etc/ufw/user.rules")["when"] == "replibook_apply_firewall | bool"
    handlers = {h["name"] for h in play["handlers"]}
    assert {"Restart nginx", "Reload systemd", "Apply sysctl settings"} <= handlers
    skipped = _task(play, "Show files that were not captured and need manual copying")
    assert "/etc/ssl/private/site.key" in skipped["ansible.builtin.debug"]["msg"][0]


def test_packages_and_repositories(linux_scan, tmp_path):
    play = _generate(linux_scan, tmp_path)[0][0]
    apt = _task(play, "Install apt packages")
    assert "rescue" in apt
    bulk = apt["block"][0]["ansible.builtin.apt"]
    assert bulk["name"] == ["nginx", "docker-ce"]
    assert "custom-tool" not in bulk["name"]
    assert _task(play, "Copy repository source /etc/apt/sources.list.d/docker.list")
    assert _task(play, "Copy repository key /etc/apt/keyrings/docker.asc")
    assert _task(play, "Refresh apt package lists")
    snap = _task(play, "Install snaps")
    assert snap["loop"][0]["channel"] == "5.21/stable"
    assert _task(play, "Install pipx applications")["become_user"] == "{{ item.user | default('root', true) }}"


def test_users_services_cron(linux_scan, tmp_path):
    play = _generate(linux_scan, tmp_path)[0][0]
    users = _task(play, "Create users")
    assert users["loop"][0]["name"] == "alice"
    assert users["loop"][0]["groups"] == ["sudo", "docker"]
    assert "select('in', ansible_facts.getent_group)" in users["ansible.builtin.user"]["groups"]
    keys = _task(play, "Add SSH authorized keys (existing keys on the target are kept)")
    assert keys["ansible.posix.authorized_key"]["state"] == "present"

    units = _task(play, "Ensure systemd units match the source")
    by_unit = {item["unit"]: item for item in units["loop"]}
    assert by_unit["nginx.service"]["state"] == "started"
    assert by_unit["apt-daily.timer"]["template"] == "apt-daily.timer"
    assert by_unit["openvpn@client.service"]["template"] == "openvpn@.service"
    assert "state" not in by_unit["openvpn@client.service"]  # unknown state -> only enablement
    assert "enabled" not in by_unit["static-helper.service"]  # never disable units
    assert by_unit["static-helper.service"]["state"] == "started"

    cron = _task(play, "Recreate cron jobs")
    assert cron["when"] == "replibook_apply_scheduled_tasks | bool"
    items = {item["name"]: item for item in cron["loop"]}
    assert items["crontab:alice:1"]["user"] == "alice"
    assert items["crontab:alice:1"]["job"] == ("UNSAFE", "backup.sh {{ x }}")
    assert items["healthcheck:1"]["cron_file"] == "healthcheck"
    assert items["healthcheck:1"]["special_time"] == "daily"
    assert "php:1" not in items  # package-owned cron files are not duplicated


def test_preflight_and_network(linux_scan, tmp_path):
    play = _generate(linux_scan, tmp_path)[0][0]
    preflight = _section(play, "Pre-flight checks")
    assert preflight["tags"] == ["always"]
    nmcli = _task(play, "Configure NetworkManager connection Wired")
    assert nmcli["when"] == "replibook_apply_network | bool"


def test_requirements_and_inventory(linux_scan, tmp_path):
    target = TargetConfig(name="new", connection="ssh", host="10.0.0.9", user="admin", port=2222, identity_file="~/.ssh/id")
    _generate(linux_scan, tmp_path, target=target)
    inventory = (tmp_path / "inventory.ini").read_text()
    assert inventory == "[replibook]\nnew ansible_host=10.0.0.9 ansible_user=admin ansible_port=2222 ansible_ssh_private_key_file=~/.ssh/id\n"
    requirements = (tmp_path / "requirements.yml").read_text()
    for collection in ("ansible.posix", "community.general", "community.docker"):
        assert collection in requirements


def test_regeneration_removes_stale_files(linux_scan, tmp_path):
    _generate(linux_scan, tmp_path)
    stale = tmp_path / "files/web01/etc/stale.conf"
    stale.write_text("old")
    _generate(linux_scan, tmp_path)
    assert not stale.exists()


def test_minimal_scan_without_meta(tmp_path):
    scan = {"packages": [PackageInfo(name="git", manager="apt")]}
    generator = PlaybookGenerator(scan, str(tmp_path))
    playbook, _ = generator.generate()
    play = load_playbook(playbook)[0]
    assert_valid_tasks(play["tasks"])


@pytest.mark.parametrize("host_os,family", [("macos", "Darwin"), ("windows", "Windows")])
def test_other_platforms_generate_valid_yaml(tmp_path, host_os, family):
    manager = "homebrew" if host_os == "macos" else "chocolatey"
    scan = {
        META_KEY: {"hostname": "box", "host_os": host_os},
        "system": [SystemConfigInfo(hostname="box", timezone="UTC", os_family=family)],
        "packages": [PackageInfo(name="git", manager=manager), PackageInfo(name="Notepad++", manager="windows_registry", source="local")],
        "services": [ServiceInfo(name="svc", enabled=True, state="started", manager="windows" if host_os == "windows" else "homebrew")],
    }
    playbook, _ = PlaybookGenerator(scan, str(tmp_path), target=TargetConfig(name="t", connection="ssh", host="h")).generate()
    play = load_playbook(playbook)[0]
    assert_valid_tasks(play["tasks"])
    assert play["become"] is False
    if host_os == "windows":
        assert "ansible_shell_type=powershell" in (tmp_path / "inventory.ini").read_text()
        assert "chocolatey.chocolatey" in (tmp_path / "requirements.yml").read_text()


def test_bundle_relpath():
    assert bundle_relpath("/etc/nginx/nginx.conf") == "etc/nginx/nginx.conf"
    assert bundle_relpath("C:\\Tools\\app.ini") == "C/Tools/app.ini"


def _strings(value):
    if isinstance(value, tuple):  # ("UNSAFE", text) is never templated by Ansible
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def test_all_jinja_expressions_parse(linux_scan, tmp_path):
    import jinja2

    env = jinja2.Environment()
    # Filters and tests that Ansible adds on top of Jinja2.
    for name in ("bool", "dict2items", "split", "default"):
        env.filters.setdefault(name, lambda value, *args: value)
    play = _generate(linux_scan, tmp_path)[0][0]
    checked = 0
    for task in iter_tasks(play["tasks"] + play["handlers"]):
        if "when" in task:
            conditions = task["when"] if isinstance(task["when"], list) else [task["when"]]
            for condition in conditions:
                env.compile_expression(condition)
                checked += 1
        for text in _strings({k: v for k, v in task.items() if k not in {"when", "block", "rescue"}}):
            if "{{" in text or "{%" in text:
                env.parse(text)
                checked += 1
    for text in _strings(play["vars"]):
        env.parse(text)
    assert checked > 40
