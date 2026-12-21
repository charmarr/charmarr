# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[3]
_spec = importlib.util.spec_from_file_location("build_tool", ROOT / "tools" / "build.py")
assert _spec and _spec.loader
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    files = {
        "arrna/engine.py": "",
        "arrna/testing/fakes.py": "",
        "genes/one/decide.py": "from genes.two.facts import X",
        "genes/two/facts.py": "",
        "genes/unused/facts.py": "",
        "charms/a/charmcraft.yaml": "name: a",
        "charms/a/src/charm.py": "from arrna import Gene\nfrom genes import one",
        "charms/a/tests/test_x.py": "",
        "charms/a/old.charm": "",
    }
    for name, content in files.items():
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)
    return tmp_path


def staged(repo: Path) -> list[str]:
    folder = build.stage(repo / "charms/a", repo)
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())


def test_stages_only_what_the_charm_needs(repo: Path) -> None:
    (repo / "build/a").mkdir(parents=True)
    (repo / "build/a/leftover").write_text("")

    assert staged(repo) == [
        "charmcraft.yaml",
        "src/arrna/engine.py",
        "src/charm.py",
        "src/genes/one/decide.py",
        "src/genes/two/facts.py",
    ]


@pytest.mark.parametrize(
    ("file", "changes"),
    [
        ("arrna/engine.py", True),
        ("genes/two/facts.py", True),
        ("genes/unused/facts.py", False),
        ("charms/a/tests/test_x.py", False),
    ],
)
def test_hash_changes_with_the_packed_code_only(repo: Path, file: str, changes: bool) -> None:
    before = build.content_hash(build.stage(repo / "charms/a", repo))
    (repo / file).write_text("# changed")

    assert (build.content_hash(build.stage(repo / "charms/a", repo)) != before) == changes


def test_missing_gene_is_an_error(repo: Path) -> None:
    (repo / "charms/a/src/charm.py").write_text("import genes.nope")

    with pytest.raises(SystemExit, match="genes/nope, which does not exist"):
        build.stage(repo / "charms/a", repo)
