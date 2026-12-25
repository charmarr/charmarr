#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Packs a charm together with the shared code it imports.

Charmcraft only sees the charm's own directory, so everything is copied into
`build/<charm>/` first.

    tools/build.py charms/radarr-k8s          pack, and put the .charm next to charmcraft.yaml
    tools/build.py --hash charms/radarr-k8s   print a hash that changes when the charm does
    tools/build.py --opt charms/radarr-k8s    pack with the fast runtime, for the -opt tracks
    tools/build.py --shared charms/radarr-k8s print the shared folders it packs, such as genes/arr_app
"""

import argparse
import ast
import hashlib
import shutil
import subprocess
import zipfile
from copy import copy
from pathlib import Path

RUNTIME = Path("src/arrna/juju/runtime/dispatch")
ROOT = Path(__file__).resolve().parent.parent
LEFT_OUT = shutil.ignore_patterns(
    "*.charm", ".*", "__pycache__", "*.egg-info", "tests", "terraform", "tox.ini", "htmlcov"
)


def shared_code(charm: Path, root: Path) -> list[Path]:
    """Return arrna and the genes a charm needs, following imports from gene to gene."""
    found: dict[Path, None] = {}
    waiting = sorted((charm / "src").rglob("*.py"))
    while waiting:
        for part in sorted(_imported(waiting.pop(), root)):
            if part not in found:
                found[part] = None
                waiting += part.rglob("*.py")
    return sorted(found)


def _imported(file: Path, root: Path) -> set[Path]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(file.read_text())):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names |= {f"{node.module}.{alias.name}" for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level > 1:
            raise SystemExit(f"{file}: import other genes by their full name")
    parts = set()
    for package, *rest in (name.split(".") for name in names):
        if package == "arrna":
            parts.add(root / "arrna")
        elif package == "genes" and rest:
            parts.add(root / "genes" / rest[0])
    for part in parts:
        if not part.is_dir():
            raise SystemExit(f"{file} imports {part.relative_to(root)}, which does not exist")
    return parts


def stage(charm: Path, root: Path = ROOT) -> Path:
    """Copy everything into the staging directory and return it."""
    target = root / "build" / charm.name
    # Keep the directory itself: charmcraft reuses its build container by the directory's identity.
    target.mkdir(parents=True, exist_ok=True)
    for old in target.iterdir():
        shutil.rmtree(old) if old.is_dir() else old.unlink()
    shutil.copytree(charm, target, ignore=LEFT_OUT, dirs_exist_ok=True)
    for part in shared_code(charm, root):
        ignore = shutil.ignore_patterns("__pycache__", "testing")
        shutil.copytree(part, target / "src" / part.relative_to(root), ignore=ignore)
    return target


def content_hash(folder: Path) -> str:
    digest = hashlib.sha256()
    for file in sorted(p for p in folder.rglob("*") if p.is_file()):
        content = hashlib.sha256(file.read_bytes()).hexdigest()
        digest.update(f"{file.relative_to(folder)} {content}\n".encode())
    return digest.hexdigest()


def add_runtime(packed: Path, script: str) -> None:
    """Put `script` in front of charmcraft's dispatch, which stays as dispatch-plain."""
    draft = packed.with_suffix(".new")
    with (
        zipfile.ZipFile(packed) as old,
        zipfile.ZipFile(draft, "w", zipfile.ZIP_DEFLATED) as new,
    ):
        for entry in old.infolist():
            content = old.read(entry)
            if entry.filename == "dispatch":
                new.writestr(copy(entry), script)
                entry.filename = "dispatch-plain"
            new.writestr(entry, content)
    draft.replace(packed)


def pack(charm: Path, *, opt: bool = False) -> list[Path]:
    staged = stage(charm)
    if opt and not (staged / RUNTIME).exists():
        raise SystemExit(f"{charm.name} does not use arrna, so it cannot get the fast runtime")
    # charmcraft keeps the part's old output, so a file deleted from the charm would still ship.
    subprocess.run(["charmcraft", "clean", "charm"], cwd=staged, check=True)
    subprocess.run(["charmcraft", "pack"], cwd=staged, check=True)
    if opt:
        script = (staged / RUNTIME).read_text().replace("BUILD_ID", content_hash(staged)[:16])
        for file in staged.glob("*.charm"):
            add_runtime(file, script)
    return [Path(shutil.move(file, charm / file.name)) for file in sorted(staged.glob("*.charm"))]


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("charm", type=Path, help="directory with charmcraft.yaml")
    parser.add_argument("--hash", action="store_true", help="only print the content hash")
    parser.add_argument("--opt", action="store_true", help="add the fast runtime")
    parser.add_argument("--shared", action="store_true", help="only list the shared code it packs")
    options = parser.parse_args()
    charm = options.charm.resolve()
    if not (charm / "charmcraft.yaml").exists():
        raise SystemExit(f"{charm} has no charmcraft.yaml")
    if options.shared:
        for part in shared_code(charm, ROOT):
            print(part.relative_to(ROOT))
        return
    if options.hash:
        print(content_hash(stage(charm)))
        return
    for file in pack(charm, opt=options.opt):
        print(file)


if __name__ == "__main__":
    main()
