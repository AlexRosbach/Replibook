"""Run scanner modules. Standard library only, so it also works in the remote agent."""
from __future__ import annotations

from collections.abc import Callable

from replibook.models.scan_result import GroupInfo
from replibook.models.serialization import META_KEY, build_meta
from replibook.modules import module_labels
from replibook.scanner.base import ScanOptions
from replibook.utils import detect_os

ProgressCallback = Callable[[str], None]


def scan_selected_modules(
    selected_keys: list[str],
    on_progress: ProgressCallback | None = None,
    options: ScanOptions | None = None,
) -> dict:
    """Run the selected scanner modules and return generator input including `_meta`."""
    host_os = detect_os()
    modules = module_labels(host_os)
    options = options or ScanOptions()
    scan_results: dict = {}
    errors: dict[str, str] = {}

    for key in selected_keys:
        if key not in modules:
            raise ValueError(f"Unknown scanner module: {key}")

    for key in modules:
        if key not in selected_keys:
            continue
        label, _, scanner_class = modules[key]
        if on_progress:
            on_progress(f"Scanning {label}...")
        try:
            result = scanner_class(options).scan()
        except Exception as exc:  # one broken scanner must not abort the whole scan
            errors[key] = f"{type(exc).__name__}: {exc}"
            if on_progress:
                on_progress(f"Warning: {label} failed: {exc}")
            result = []
        if key == "users":
            scan_results["groups"] = [item for item in result if isinstance(item, GroupInfo)]
            scan_results["users"] = [item for item in result if not isinstance(item, GroupInfo)]
        else:
            scan_results[key] = result

    meta = build_meta(scan_results, host_os, list(selected_keys), options.include_secrets)
    if errors:
        meta["errors"] = errors
    scan_results[META_KEY] = meta
    return scan_results
