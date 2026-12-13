"""Load config.yaml, and (for the calibration tool) write values back into it.

Writing back is done line by line so the comments in config.yaml survive.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = PROJECT_DIR / "config.yaml"


def load_config(path: str | Path = DEFAULT_CONFIG) -> dict[str, Any]:
    """Read config.yaml into a plain nested dict."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def update_config_values(path: str | Path, block: str, updates: dict[str, Any]) -> None:
    """Change `key: value` lines inside one named block of config.yaml.

    Example: update_config_values("config.yaml", "servo_a", {"offset_deg": -42.0})
    finds the line `  servo_a:` and replaces `offset_deg:` inside that block,
    keeping any `# comment` at the end of the line.
    """
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    block_re = re.compile(rf"^(\s*){re.escape(block)}:\s*(#.*)?$")

    start = None
    block_indent = 0
    for i, line in enumerate(lines):
        m = block_re.match(line.rstrip("\n"))
        if m:
            start = i
            block_indent = len(m.group(1))
            break
    if start is None:
        raise KeyError(f"Block '{block}:' not found in {path}")

    remaining = dict(updates)
    for i in range(start + 1, len(lines)):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if indent <= block_indent:
            break  # left the block
        for key in list(remaining):
            m = re.match(rf"^(\s*){re.escape(key)}:\s*([^#\n]*?)(\s*#.*)?$", raw.rstrip("\n"))
            if m:
                comment = m.group(3) or ""
                lines[i] = f"{m.group(1)}{key}: {remaining.pop(key)}{comment}\n"
    if remaining:
        raise KeyError(f"Keys {list(remaining)} not found inside block '{block}'")
    path.write_text("".join(lines), encoding="utf-8")
