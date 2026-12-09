from __future__ import annotations

import json
import os
import stat

from replibook.models.scan_result import ComposeDeployment, FileInfo, PackageInfo, RepositoryInfo
from replibook.models.serialization import (
    META_KEY,
    load_snapshot,
    save_snapshot,
    scan_results_from_snapshot,
    to_serializable,
)
from replibook.review import diff_snapshots, filter_scan_results, not_reproducible
from replibook.utils.files import CaptureBudget, capture_file, capture_tree, decode_content, has_sensitive_content, is_sensitive_path


def test_capture_regular_file(tmp_path):
    path = tmp_path / "app.conf"
    path.write_text("port=8080\n")
    os.chmod(path, 0o640)
    info = capture_file(path)
    assert info is not None
    assert info.mode == "0640"
    assert decode_content(info) == b"port=8080\n"
    assert info.sha256 and not info.sensitive and not info.skipped_reason


def test_sensitive_files_need_include_secrets(tmp_path):
    key = tmp_path / "server.key"
    key.write_text("anything")
    skipped = capture_file(key)
    assert skipped.sensitive and skipped.skipped_reason and not skipped.content_b64
    included = capture_file(key, include_secrets=True)
    assert included.content_b64 and not included.skipped_reason

    env = tmp_path / "settings.ini"
    env.write_text("[db]\npassword = hunter22\n")
    assert capture_file(env).sensitive


def test_symlink_size_limit_and_budget(tmp_path):
    target = tmp_path / "target.conf"
    target.write_text("a" * 100)
    link = tmp_path / "link.conf"
    link.symlink_to(target)
    assert capture_file(link).link_target == str(target)
    assert "larger than" in capture_file(target, max_size=10).skipped_reason
    budget = CaptureBudget(150)
    assert capture_file(target, budget=budget).content_b64
    assert capture_file(target, budget=budget).skipped_reason == "total capture size limit reached"


def test_never_capture_and_missing():
    assert capture_file("/etc/machine-id") is None
    assert capture_file("/does/not/exist") is None


def test_capture_tree_skips_dirs(tmp_path):
    (tmp_path / "conf").mkdir()
    (tmp_path / "conf" / "a.conf").write_text("a")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.js").write_text("x")
    files = capture_tree(tmp_path, skip_dirs={"node_modules"})
    assert [os.path.basename(f.path) for f in files] == ["a.conf"]


def test_sensitivity_helpers():
    assert is_sensitive_path("/etc/ssl/private/site.pem")
    assert is_sensitive_path("/srv/app/.env")
    assert is_sensitive_path("/home/a/.ssh/id_ed25519")
    assert not is_sensitive_path("/etc/nginx/nginx.conf")
    assert has_sensitive_content(b"-----BEGIN RSA PRIVATE KEY-----")
    assert has_sensitive_content(b"API_KEY=abcdef")
    assert not has_sensitive_content(b"PasswordAuthentication no\n#password=commented\n")


def test_snapshot_round_trip(tmp_path):
    results = {
        META_KEY: {"hostname": "h", "host_os": "linux"},
        "packages": [PackageInfo(name="git", manager="apt")],
        "repositories": [RepositoryInfo(name="r", manager="apt", files=[FileInfo(path="/etc/apt/sources.list.d/r.list")])],
        "deployments": [ComposeDeployment(directory="/srv/x", name="x", files=[FileInfo(path="/srv/x/compose.yml", kind="compose")])],
        "unknown_section": [{"a": 1}],
    }
    path = save_snapshot(results, tmp_path / "snap.json")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    restored = scan_results_from_snapshot(load_snapshot(path))
    assert restored["packages"][0] == results["packages"][0]
    assert isinstance(restored["repositories"][0].files[0], FileInfo)
    assert isinstance(restored["deployments"][0].files[0], FileInfo)
    assert restored["unknown_section"] == [{"a": 1}]
    assert restored[META_KEY]["hostname"] == "h"


def test_snapshot_ignores_unknown_fields(tmp_path):
    path = tmp_path / "snap.json"
    path.write_text(json.dumps({"packages": [{"name": "git", "manager": "apt", "future_field": 1}]}))
    restored = scan_results_from_snapshot(load_snapshot(path))
    assert restored["packages"][0].name == "git"


def test_review_helpers():
    results = {
        "packages": [PackageInfo(name="tool", manager="apt", source="local", note="local deb")],
        "config_files": [FileInfo(path="/etc/x.key", skipped_reason="contains secrets")],
        "users": [], "groups": [],
    }
    manual = not_reproducible(results)
    assert any("tool" in item for item in manual)
    assert any("/etc/x.key" in item for item in manual)
    assert "groups" not in filter_scan_results(results, {"users"})

    before = to_serializable({META_KEY: {"a": 1}, "packages": [PackageInfo(name="a")], "config_files": [FileInfo(path="/etc/a", sha256="1")]})
    after = to_serializable({META_KEY: {"a": 2}, "packages": [PackageInfo(name="b")], "config_files": [FileInfo(path="/etc/a", sha256="2")]})
    diff = diff_snapshots(before, after)
    assert diff["packages"] == {"added": ["b"], "removed": ["a"], "changed": []}
    assert diff["config_files"]["changed"] == ["/etc/a"]
    assert META_KEY not in diff
