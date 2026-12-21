# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Rules about the framework's own source."""

import ast
import re
from pathlib import Path

import arrna

ROOT = Path(arrna.__file__).parent
FILES = sorted(ROOT.rglob("*.py"))

EVERYWHERE = {"genes", "charmarr_lib"}
IN_CORE = {"ops", "lightkube", "httpx"}
APPS = "radarr|sonarr|prowlarr|jellyfin|plex|seerr|gluetun|qbittorrent|sabnzbd|torrent|media"


def imported(source: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


def forbidden(path: Path, source: str) -> set[str]:
    # Only arrna/juju may talk to Juju and Kubernetes libraries.
    adapter = path.relative_to(ROOT).parts[0] == "juju"
    return imported(source) & (EVERYWHERE if adapter else EVERYWHERE | IN_CORE)


def test_framework_imports_nothing_it_must_not() -> None:
    assert {p.name: bad for p in FILES if (bad := forbidden(p, p.read_text()))} == {}


def test_the_import_rule_notices_a_violation() -> None:
    assert forbidden(ROOT / "engine.py", "import ops.model") == {"ops"}
    assert forbidden(ROOT / "engine.py", "def f():\n    from genes.x import y") == {"genes"}
    assert forbidden(ROOT / "juju" / "ports.py", "import ops, genes") == {"genes"}


def test_the_core_test_covers_the_adapter_too() -> None:
    assert ROOT / "juju" / "_charm.py" in FILES


def test_framework_mentions_no_media_app() -> None:
    assert [p.name for p in FILES if re.search(APPS, p.read_text(), re.IGNORECASE)] == []
