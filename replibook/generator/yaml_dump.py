"""YAML helpers for writing Ansible playbooks."""
from __future__ import annotations

from typing import Any

import yaml

_TEMPLATE_MARKERS = ("{{", "{%", "{#")


class Unsafe(str):
    """A string Ansible must not template (emitted with the !unsafe tag)."""


def unsafe(value: Any) -> Any:
    """Mark scanned free text that contains Jinja markers so Ansible leaves it alone."""
    if isinstance(value, str) and not isinstance(value, Unsafe) and any(marker in value for marker in _TEMPLATE_MARKERS):
        return Unsafe(value)
    if isinstance(value, list):
        return [unsafe(item) for item in value]
    if isinstance(value, dict):
        return {key: unsafe(item) for key, item in value.items()}
    return value


class PlaybookDumper(yaml.SafeDumper):
    """SafeDumper that indents block sequences inside mappings (Ansible style)."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:  # noqa: D401
        super().increase_indent(flow, False)

    def ignore_aliases(self, data) -> bool:  # never emit &id001 anchors
        return True


def _represent_unsafe(dumper: yaml.SafeDumper, value: Unsafe):
    return dumper.represent_scalar("!unsafe", str(value), style='"' if "\n" not in value else "|")


def _represent_str(dumper: yaml.SafeDumper, value: str):
    if "\n" in value:
        return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", value)


PlaybookDumper.add_representer(Unsafe, _represent_unsafe)
PlaybookDumper.add_representer(str, _represent_str)


def dump(data: Any, indent: int = 0) -> str:
    text = yaml.dump(
        data,
        Dumper=PlaybookDumper,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
        width=4096,
        indent=2,
    )
    if indent:
        pad = " " * indent
        text = "".join(pad + line if line.strip() else line for line in text.splitlines(keepends=True))
    return text
