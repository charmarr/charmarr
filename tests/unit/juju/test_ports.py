# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""What the real ports send and how they fail. Pebble and Juju are covered by the toy charm."""

import json
import os
import sys
import time
from contextlib import suppress
from pathlib import Path

import httpx
import ops
import pytest

from arrna.juju.facts import active_relations
from arrna.juju.ports import (
    LocalProcess,
    PebbleExec,
    PebbleFiles,
    RealHttp,
    RealKube,
    StorageMemory,
    plural,
)
from arrna.ports import PortError


def kube(answer: httpx.Response | Exception, seen: list[httpx.Request]) -> RealKube:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    port = RealKube()
    port.__dict__["_client"] = httpx.Client(
        base_url="https://kube", transport=httpx.MockTransport(handle)
    )
    return port


MANIFEST = {
    "apiVersion": "apps/v1",
    "kind": "Deployment",
    "metadata": {"name": "a", "namespace": "n"},
}


def test_kube_requests() -> None:
    seen: list[httpx.Request] = []
    port = kube(httpx.Response(200, json=MANIFEST), seen)

    assert port.get("v1", "PersistentVolume", "pv", None) == MANIFEST
    port.find("batch/v1", "Job", "n", {"a": "1", "b": "2"})
    port.apply(MANIFEST)
    port.patch("apps/v1", "StatefulSet", "s", "n", {"spec": {}})
    port.delete("networking.k8s.io/v1", "NetworkPolicy", "p", "n")

    assert [(r.method, str(r.url).removeprefix("https://kube")) for r in seen] == [
        ("GET", "/api/v1/persistentvolumes/pv"),
        ("GET", "/apis/batch/v1/namespaces/n/jobs?labelSelector=a%3D1%2Cb%3D2"),
        ("PATCH", "/apis/apps/v1/namespaces/n/deployments/a?fieldManager=arrna&force=true"),
        ("PATCH", "/apis/apps/v1/namespaces/n/statefulsets/s?fieldManager=arrna"),
        ("DELETE", "/apis/networking.k8s.io/v1/namespaces/n/networkpolicies/p"),
    ]
    assert seen[2].headers["content-type"] == "application/apply-patch+yaml"
    assert seen[3].headers["content-type"] == "application/strategic-merge-patch+json"
    assert json.loads(seen[2].content) == MANIFEST


def test_kube_find_returns_the_items() -> None:
    port = kube(httpx.Response(200, json={"items": [MANIFEST]}), [])

    assert port.find("apps/v1", "Deployment", "n", {"a": "1"}) == [MANIFEST]


def test_kube_missing_object() -> None:
    port = kube(httpx.Response(404, json={"message": "not found"}), [])

    assert port.get("v1", "Pod", "p", "n") is None
    port.delete("v1", "Pod", "p", "n")
    with pytest.raises(PortError, match="refused to patch Pod p: not found"):
        port.patch("v1", "Pod", "p", "n", {})


@pytest.mark.parametrize(
    ("answer", "message", "needs_human"),
    [
        (httpx.Response(403), "Not allowed to get Pod p. Deploy with --trust", True),
        (
            httpx.Response(
                403, json={"message": 'pods "p" is forbidden: User "u" cannot get resource "pods"'}
            ),
            "Not allowed to get Pod p. Deploy with --trust",
            True,
        ),
        (
            httpx.Response(403, json={"message": 'pods "p" is forbidden: only bigger, please'}),
            'refused to get Pod p: pods "p" is forbidden: only bigger',
            False,
        ),
        (httpx.Response(500, text="oops"), "refused to get Pod p: status 500", False),
        (httpx.ConnectError("x"), r"No answer from Kubernetes \(ConnectError\)", False),
    ],
)
def test_kube_failures(
    answer: httpx.Response | Exception, message: str, needs_human: bool
) -> None:
    with pytest.raises(PortError, match=message) as error:
        kube(answer, []).get("v1", "Pod", "p", "n")

    assert error.value.needs_human == needs_human


def test_kube_without_a_service_account(tmp_path: Path) -> None:
    with pytest.raises(PortError, match="No Kubernetes service account"):
        RealKube(tmp_path).get("v1", "Pod", "p", "n")


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        ("Pod", "pods"),
        ("StorageClass", "storageclasses"),
        ("NetworkPolicy", "networkpolicies"),
        ("Gateway", "gateways"),
        ("Endpoints", "endpoints"),
    ],
)
def test_plural(kind: str, name: str) -> None:
    assert plural(kind) == name


def test_http_error_does_not_show_the_url() -> None:
    with pytest.raises(PortError) as error:
        RealHttp(timeout=1).request("GET", "http://user:pw@127.0.0.1:1/api?apikey=hunter2")

    assert str(error.value) == "No answer from 127.0.0.1:1 (ConnectError)"


class BrokenUnit:
    """A container in which everything fails with the same error."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    def get_container(self, name: str) -> "BrokenUnit":
        return self

    def __getattr__(self, name: str) -> object:
        def fail(*_: object, **__: object) -> None:
            raise self._error

        return fail


def test_pebble_failure_does_not_show_the_output() -> None:
    error = ops.pebble.ChangeError("password is hunter2", None)  # type: ignore[arg-type]
    files = PebbleFiles(BrokenUnit(error))  # type: ignore[arg-type]

    with pytest.raises(PortError) as raised:
        files.read("web", "/x")

    assert str(raised.value) == "web: cannot read /x (ChangeError)"


def test_failing_command_is_a_result() -> None:
    error = ops.pebble.ExecError(["false"], 3, "out", "err")

    result = PebbleExec(BrokenUnit(error)).run("web", ["false"])  # type: ignore[arg-type]

    assert (result.code, result.stdout, result.stderr) == (3, "out", "err")


def test_background_process_is_started_once_and_replaced_when_it_changes(tmp_path: Path) -> None:
    first, second = ([sys.executable, "-c", f"import time; time.sleep({n})"] for n in (60, 61))
    process = LocalProcess(tmp_path, "app/0")

    def pid() -> int:
        return json.loads((tmp_path / "job.pid").read_text())["pid"]

    try:
        assert process.ensure("job", first)
        _wait_until_started(pid())
        original = pid()
        assert not LocalProcess(tmp_path, "app/0").ensure("job", first)

        assert process.ensure("job", second)
        assert pid() != original
        with suppress(ChildProcessError):  # Python may have collected it already.
            os.waitpid(original, 0)
        assert not Path(f"/proc/{original}").exists()
    finally:
        os.kill(pid(), 9)
        os.waitpid(pid(), 0)


def _wait_until_started(pid: int) -> None:
    for _ in range(100):
        if b"sleep" in Path(f"/proc/{pid}/cmdline").read_bytes():
            return
        time.sleep(0.02)


def test_file_is_only_written_when_it_changes(tmp_path: Path) -> None:
    process = LocalProcess(tmp_path / "new", "app/0")

    assert process.write("f", "x")
    assert not process.write("f", "x")
    assert Path(process.path("f")).read_text() == "x"


class _Unprovisioned:
    def __init__(self, problem: Exception | None) -> None:
        self._problem = problem

    @property
    def location(self) -> Path:
        if self._problem:
            raise self._problem
        return Path("")


class _Model:
    def __init__(self, problem: Exception | None) -> None:
        self.storages = {"config": [_Unprovisioned(problem)]}


@pytest.mark.parametrize(
    "problem",
    [
        ops.ModelError('filesystem attachment "2" on "unit a/0" not provisioned'),
        # ops 3 reads `storage-get --format=json`, which may lack the location.
        KeyError("location"),
        None,
    ],
)
def test_memory_on_a_storage_not_provisioned_yet_waits(problem: Exception | None) -> None:
    memory = StorageMemory(_Model(problem), "config")  # type: ignore[arg-type]

    with pytest.raises(PortError, match="Waiting for storage config"):
        memory.get("x")


class _Relation:
    def __init__(self, app: str | None, *, active: bool = True) -> None:
        self.app = app
        self.active = active


class _Charm:
    def __init__(self, *relations: _Relation) -> None:
        self.model = type("Model", (), {"relations": {"x": list(relations)}})()


def test_relations_without_a_remote_app_or_on_their_way_out_are_left_out() -> None:
    usable = _Relation("a")
    charm = _Charm(usable, _Relation(None), _Relation("b", active=False))

    assert active_relations(charm, "x") == [usable]  # type: ignore[arg-type]
