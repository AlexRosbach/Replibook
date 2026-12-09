"""Write sample bundles (Linux, macOS, Windows) for `ansible-playbook --syntax-check` in CI."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))

from sample_data import linux_scan_data  # noqa: E402

from replibook.generator.playbook import PlaybookGenerator, TargetConfig  # noqa: E402
from replibook.models.scan_result import PackageInfo, ServiceInfo, SystemConfigInfo, UserInfo  # noqa: E402
from replibook.models.serialization import META_KEY  # noqa: E402


def main(output: str) -> None:
    root = Path(output)
    PlaybookGenerator(linux_scan_data(), str(root / "linux")).generate()
    for host_os, family, manager, service_manager in (
        ("macos", "Darwin", "homebrew", "homebrew"),
        ("windows", "Windows", "chocolatey", "windows"),
    ):
        scan = {
            META_KEY: {"hostname": f"{host_os}-box", "host_os": host_os},
            "system": [SystemConfigInfo(hostname=f"{host_os}-box", timezone="UTC", locale="en_US", os_family=family)],
            "packages": [PackageInfo(name="git", manager=manager)]
            + ([PackageInfo(name="Git.Git", manager="winget")] if host_os == "windows" else []),
            "services": [ServiceInfo(name="svc", enabled=True, state="started", manager=service_manager)],
            "users": [UserInfo(name="alice", manager=host_os)],
        }
        PlaybookGenerator(scan, str(root / host_os), target=TargetConfig(name="t", connection="ssh", host="h")).generate()
    print(f"Sample bundles written to {root}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "ci-bundles")
