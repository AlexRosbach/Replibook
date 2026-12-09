from __future__ import annotations

import pytest
import yaml
from sample_data import file_info, linux_scan_data  # noqa: F401

# Keys that may appear on an Ansible task next to the module name.
TASK_KEYWORDS = {
    "name", "when", "loop", "loop_control", "register", "tags", "notify", "become", "become_user",
    "ignore_errors", "changed_when", "failed_when", "check_mode", "no_log", "vars", "block", "rescue",
    "always", "delegate_to", "environment",
}


class _AnsibleLoader(yaml.SafeLoader):
    pass


_AnsibleLoader.add_constructor("!unsafe", lambda loader, node: ("UNSAFE", loader.construct_scalar(node)))


def load_playbook(path) -> list:
    with open(path, encoding="utf-8") as handle:
        return yaml.load(handle, Loader=_AnsibleLoader)


def iter_tasks(tasks):
    for task in tasks:
        yield task
        for key in ("block", "rescue", "always"):
            if key in task:
                yield from iter_tasks(task[key])


def assert_valid_tasks(tasks) -> None:
    """Every task must be a block or have exactly one module key."""
    for task in iter_tasks(tasks):
        assert isinstance(task, dict), task
        assert task.get("name"), f"task without name: {task}"
        if "block" in task:
            continue
        modules = [key for key in task if key not in TASK_KEYWORDS]
        assert len(modules) == 1, f"{task['name']}: expected one module, got {modules}"
        assert "." in modules[0], f"{task['name']}: module should be fully qualified: {modules[0]}"


@pytest.fixture
def linux_scan() -> dict:
    return linux_scan_data()
