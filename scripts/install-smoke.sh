#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
workdir="$(mktemp -d "${TMPDIR:-/tmp}/replibook-install-smoke.XXXXXX")"
trap 'rm -rf "$workdir"' EXIT
venv_dir="$workdir/venv"

python -m venv "$venv_dir"
"$venv_dir/bin/python" -m pip install --upgrade pip build

(
  cd "$repo_root"
  "$venv_dir/bin/python" -m build --wheel --outdir "$workdir/dist"
)

"$venv_dir/bin/python" -m pip install "$workdir"/dist/*.whl
"$venv_dir/bin/replibook" --version
"$venv_dir/bin/replibook" modules
"$venv_dir/bin/replibook" profiles
"$venv_dir/bin/replibook" remote-recipe example.com > /dev/null
"$venv_dir/bin/python" -m replibook --version

echo "Replibook install smoke test passed."
