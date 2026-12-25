# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import importlib.util
import zipfile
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


def test_runtime_goes_in_front_of_the_normal_dispatch(tmp_path: Path) -> None:
    packed = tmp_path / "a.charm"
    with zipfile.ZipFile(packed, "w") as charm:
        entry = zipfile.ZipInfo("dispatch")
        entry.external_attr = 0o755 << 16
        charm.writestr(entry, "normal")
        charm.writestr("src/charm.py", "code")

    build.add_runtime(packed, "fast")

    with zipfile.ZipFile(packed) as charm:
        content = {entry.filename: charm.read(entry) for entry in charm.infolist()}
        modes = {charm.getinfo(n).external_attr >> 16 for n in ("dispatch", "dispatch-plain")}
    assert content == {
        "dispatch": b"fast",
        "dispatch-plain": b"normal",
        "src/charm.py": b"code",
    }
    assert modes == {0o755}


def test_only_opt_adds_the_runtime(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = repo / "arrna/juju/runtime/dispatch"
    script.parent.mkdir(parents=True)
    script.write_text("fast BUILD_ID")

    def charmcraft(command: list[str], cwd: Path, check: bool) -> None:
        with zipfile.ZipFile(cwd / "a.charm", "w") as charm:
            charm.writestr("dispatch", "normal")

    def dispatch(*, opt: bool) -> str:
        [file] = build.pack(repo / "charms/a", opt=opt)
        with zipfile.ZipFile(file) as charm:
            return charm.read("dispatch").decode()

    monkeypatch.setattr(build.subprocess, "run", charmcraft)
    monkeypatch.setattr(build, "ROOT", repo)
    monkeypatch.setattr(build.stage, "__defaults__", (repo,))

    assert dispatch(opt=False) == "normal"
    name, version = dispatch(opt=True).split()
    assert (name, len(version)) == ("fast", 16)


def test_charm_without_arrna_packs_but_gets_no_runtime(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def charmcraft(command: list[str], cwd: Path, check: bool) -> None:
        (cwd / "a.charm").write_text("packed")

    monkeypatch.setattr(build.subprocess, "run", charmcraft)
    monkeypatch.setattr(build.stage, "__defaults__", (repo,))

    assert [f.name for f in build.pack(repo / "charms/a")] == ["a.charm"]
    with pytest.raises(SystemExit, match="cannot get the fast runtime"):
        build.pack(repo / "charms/a", opt=True)


def test_the_charm_part_is_cleaned_before_each_pack(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []

    def charmcraft(command: list[str], cwd: Path, check: bool) -> None:
        commands.append(command)
        (cwd / "a.charm").write_text("packed")

    monkeypatch.setattr(build.subprocess, "run", charmcraft)
    monkeypatch.setattr(build.stage, "__defaults__", (repo,))

    build.pack(repo / "charms/a")

    assert commands == [["charmcraft", "clean", "charm"], ["charmcraft", "pack"]]
