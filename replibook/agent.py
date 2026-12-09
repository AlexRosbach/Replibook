"""Minimal scan agent for remote hosts.

It only needs Python 3 and the standard library, so `replibook remote-scan` can
copy it to a server (as a zipapp), run it there and fetch the snapshot without
installing Replibook or its CLI dependencies on the server.

    python3 replibook-agent.pyz --modules system,packages --output /tmp/scan.json
"""
from __future__ import annotations

import argparse
import json
import sys

from replibook.models.serialization import save_snapshot, to_serializable
from replibook.scan import scan_selected_modules
from replibook.scanner.base import ScanOptions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="replibook-agent", description="Scan this host and write a Replibook snapshot.")
    parser.add_argument("--modules", required=True, help="Comma-separated scanner keys")
    parser.add_argument("--output", default="-", help="Snapshot path, or - for stdout")
    parser.add_argument("--include-secrets", action="store_true", help="Capture secret files and password hashes")
    parser.add_argument("--include-path", action="append", default=[], help="Extra file or directory to capture")
    parser.add_argument("--no-compose-files", action="store_true", help="Do not capture Compose project files")
    args = parser.parse_args(argv)

    options = ScanOptions(
        include_secrets=args.include_secrets,
        include_paths=list(args.include_path),
        capture_compose_files=not args.no_compose_files,
    )
    modules = [item.strip() for item in args.modules.split(",") if item.strip()]

    def progress(message: str) -> None:
        print(message, file=sys.stderr, flush=True)

    try:
        results = scan_selected_modules(modules, on_progress=progress, options=options)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.output == "-":
        json.dump(to_serializable(results), sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        save_snapshot(results, args.output)
        progress(f"Snapshot written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
