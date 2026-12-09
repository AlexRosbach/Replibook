from __future__ import annotations

from pathlib import Path

from replibook.generator.playbook import PlaybookGenerator, TargetConfig
from replibook.models.serialization import save_snapshot
from replibook.review import write_review_report
from replibook.scan import ProgressCallback, scan_selected_modules  # noqa: F401  (re-export)


def write_generated_playbook(
    scan_results: dict,
    output: str,
    target: TargetConfig | None = None,
    use_become: bool | None = None,
    target_hostname: str | None = None,
    write_snapshot: bool = True,
) -> tuple[str, str]:
    """Write the full bundle (playbook, inventory, files, secrets, review, snapshot)."""
    generator = PlaybookGenerator(
        scan_results, output, target=target, use_become=use_become, target_hostname=target_hostname,
    )
    generator.review_report_path = str(write_review_report(scan_results, output))
    if write_snapshot:
        save_snapshot(scan_results, generator.snapshot_path)
    return generator.generate()


def bundle_paths(scan_results: dict, output: str) -> dict[str, Path]:
    generator = PlaybookGenerator(scan_results, output)
    return {
        "playbook": generator.playbook_path,
        "snapshot": generator.snapshot_path,
        "secrets": generator.secrets_path,
        "files": generator.files_dir,
        "readme": generator.output_dir / f"{generator.host_slug}_README.md",
    }
