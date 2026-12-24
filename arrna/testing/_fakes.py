# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""In-memory ports. Each counts its writes, so a test can prove that a second run writes nothing."""

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

from arrna.ports import (
    Clock,
    Exec,
    ExecResult,
    Files,
    Http,
    HttpResponse,
    Kube,
    Memory,
    PortError,
    Process,
    Relations,
    Secrets,
    Services,
    Unit,
)

type HttpAnswer = Callable[[str, str, Any], HttpResponse]


def _nobody(method: str, url: str, body: Any) -> HttpResponse:
    raise PortError(f"Nothing answers at {url}")


class FakeHttp:
    """Set `answer` to a function of method, URL and JSON body."""

    def __init__(self) -> None:
        self.answer: HttpAnswer = _nobody
        self.calls: list[tuple[str, str]] = []
        self.writes = 0

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        self.calls.append((method, url))
        response = self.answer(method, url, json)
        self.writes += method not in ("GET", "HEAD")
        return response


class FakeFiles:
    def __init__(self) -> None:
        self.content: dict[tuple[str, str], str] = {}
        self.owners: dict[tuple[str, str], tuple[int, int]] = {}
        self.writes = 0

    def read(self, container: str, path: str) -> str | None:
        return self.content.get((container, path))

    def write(
        self, container: str, path: str, content: str, *, uid: int, gid: int, mode: int
    ) -> None:
        self.content[container, path] = content
        self.owners[container, path] = (uid, gid)
        self.writes += 1

    def remove(self, container: str, path: str) -> None:
        self.content.pop((container, path), None)
        self.owners.pop((container, path), None)
        self.writes += 1

    def owner(self, container: str, path: str) -> tuple[int, int] | None:
        return self.owners.get((container, path))

    def set_owner(self, container: str, path: str, *, uid: int, gid: int) -> None:
        below = path.rstrip("/") + "/"
        for where, file in self.owners:
            if where == container and (file == path or file.startswith(below)):
                self.owners[where, file] = (uid, gid)
        self.writes += 1

    def make_dir(self, container: str, path: str, *, uid: int, gid: int) -> None:
        self.owners[container, path] = (uid, gid)
        self.writes += 1


class FakeExec:
    """Every command succeeds unless `results` says otherwise. Each counts as a write."""

    def __init__(self) -> None:
        self.results: dict[tuple[str, ...], ExecResult] = {}
        self.calls: list[tuple[str, ...]] = []
        self.writes = 0

    def run(
        self,
        container: str,
        command: Sequence[str],
        *,
        uid: int | None = None,
        gid: int | None = None,
        timeout: float | None = None,
    ) -> ExecResult:
        self.calls.append(tuple(command))
        self.writes += 1
        return self.results.get(tuple(command), ExecResult(code=0))


class FakeServices:
    wake_command = ("wake",)

    def __init__(self) -> None:
        self.plans: dict[str, dict[str, dict[str, Any]]] = {}
        self.up: set[tuple[str, str]] = set()
        self.restarts: list[str] = []
        self.writes = 0

    def plan(self, container: str) -> Mapping[str, Any]:
        return deepcopy(self.plans.get(container, {}))

    def update(self, container: str, label: str, layer: Mapping[str, Any]) -> None:
        plan = self.plans.setdefault(container, {"services": {}, "checks": {}})
        for section, entries in layer.items():
            plan[section].update(deepcopy(dict(entries)))
        for name in layer.get("services", {}):
            self.up.add((container, name))
            self.restarts.append(name)
        self.writes += 1

    def running(self, container: str, service: str) -> bool:
        return (container, service) in self.up

    def start(self, container: str, service: str) -> None:
        self.up.add((container, service))
        self.restarts.append(service)
        self.writes += 1


class FakeKube:
    """Objects by kind and name. Changing a StatefulSet's template makes its pod outdated.

    Call `restart_pod` to do what Kubernetes would do next.
    """

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], dict[str, Any]] = {}
        self.patches: list[Mapping[str, Any]] = []
        self.writes = 0
        self._version = 0

    def add_workload(self, app: str, *containers: str) -> None:
        # With the default Kubernetes writes in, as a real pod has it.
        template = {
            "spec": {
                "containers": [{"name": name} for name in containers],
                "dnsPolicy": "ClusterFirst",
            }
        }
        self.objects["StatefulSet", app] = {
            "metadata": {"name": app, "generation": 1},
            "spec": {"template": template},
            "status": {"observedGeneration": 1, "updateRevision": "1"},
        }
        self.restart_pod(app)

    def restart_pod(self, app: str) -> None:
        revision = self.objects["StatefulSet", app]["status"]["updateRevision"]
        labels = {"controller-revision-hash": revision}
        self.objects["Pod", f"{app}-0"] = {"metadata": {"name": f"{app}-0", "labels": labels}}

    def get(
        self, api_version: str, kind: str, name: str, namespace: str | None
    ) -> dict[str, Any] | None:
        return deepcopy(self.objects.get((kind, name)))

    def find(
        self, api_version: str, kind: str, namespace: str | None, labels: Mapping[str, str]
    ) -> list[dict[str, Any]]:
        return [
            deepcopy(obj)
            for (k, _), obj in sorted(self.objects.items())
            if k == kind and labels.items() <= (obj["metadata"].get("labels") or {}).items()
        ]

    def apply(self, manifest: Mapping[str, Any]) -> dict[str, Any]:
        key = (manifest["kind"], manifest["metadata"]["name"])
        merged = _merge_patch(self.objects.get(key, {}), manifest)
        self._version += 1
        merged["metadata"]["resourceVersion"] = str(self._version)
        self.objects[key] = merged
        self.writes += 1
        return deepcopy(merged)

    def patch(
        self,
        api_version: str,
        kind: str,
        name: str,
        namespace: str | None,
        patch: Mapping[str, Any],
    ) -> None:
        before = self.objects[kind, name]
        after = _merge_patch(before, patch)
        if kind == "StatefulSet" and after["spec"] != before["spec"]:
            after["metadata"]["generation"] += 1
            generation = after["metadata"]["generation"]
            after["status"] = {
                "observedGeneration": generation,
                "updateRevision": str(generation),
            }
        self.objects[kind, name] = after
        self.patches.append(patch)
        self.writes += 1

    def delete(self, api_version: str, kind: str, name: str, namespace: str | None) -> None:
        self.objects.pop((kind, name), None)
        self.writes += 1


def _merge_patch(target: Any, patch: Any) -> Any:
    """Return `target` with a strategic merge patch applied, as far as pods need it."""
    if isinstance(patch, Mapping):
        result = deepcopy(dict(target)) if isinstance(target, Mapping) else {}
        for key, value in patch.items():
            if key.startswith("$"):
                continue
            if value is None:
                result.pop(key, None)
            else:
                result[key] = _merge_patch(result.get(key), value)
        for key, order in patch.items():
            if key.startswith("$setElementOrder/") and (field := key.split("/", 1)[1]) in result:
                names = [item["name"] for item in order]
                result[field] = sorted(result[field], key=lambda item: names.index(item["name"]))
        return result
    if isinstance(patch, list) and patch and all(isinstance(i, Mapping) for i in patch):
        return _merge_list(target if isinstance(target, list) else [], patch)
    return deepcopy(patch)


def _merge_list(target: list[Any], patch: list[Mapping[str, Any]]) -> list[Any]:
    """Like Kubernetes, put what the patch adds before what was there."""
    result = deepcopy(target)
    added: list[Any] = []
    for entry in patch:
        key = "mountPath" if "mountPath" in entry else "name"
        index = next((i for i, item in enumerate(result) if item.get(key) == entry.get(key)), None)
        if entry.get("$patch") == "delete":
            if index is not None:
                del result[index]
        elif index is None:
            added.append(_merge_patch({}, entry))
        else:
            kept = {k: v for k, v in result[index].items() if k in entry.get("$retainKeys", [k])}
            result[index] = _merge_patch(kept, entry)
    return added + result


class FakeProcess:
    wake_command = ("wake",)

    def __init__(self) -> None:
        self.files: dict[str, str] = {}
        self.commands: dict[str, tuple[str, ...]] = {}
        self.writes = 0

    def write(self, name: str, content: str) -> bool:
        if self.files.get(name) == content:
            return False
        self.files[name] = content
        self.writes += 1
        return True

    def path(self, name: str) -> str:
        return f"/fake/{name}"

    def ensure(self, name: str, command: Sequence[str]) -> bool:
        if self.commands.get(name) == tuple(command):
            return False
        self.commands[name] = tuple(command)
        self.writes += 1
        return True


class FakeRelations:
    def __init__(self) -> None:
        self.published: dict[str, Mapping[str, Any]] = {}
        self.shared: set[tuple[str, str]] = set()
        self.writes = 0

    def publish(self, endpoint: str, data: Mapping[str, Any]) -> bool:
        if self.published.get(endpoint) == data:
            return False
        self.published[endpoint] = data
        self.writes += 1
        return True

    def clear(self, endpoint: str) -> bool:
        if endpoint not in self.published:
            return False
        del self.published[endpoint]
        self.writes += 1
        return True

    def share_secret(self, endpoint: str, label: str) -> str:
        self.shared.add((endpoint, label))
        return f"secret:{label}"


class FakeSecrets:
    def __init__(self) -> None:
        self.stored: dict[str, dict[str, str]] = {}
        self.writes = 0

    def read(self, label: str) -> Mapping[str, str] | None:
        return self.stored.get(label)

    def write(self, label: str, content: Mapping[str, str]) -> None:
        self.stored[label] = dict(content)
        self.writes += 1


class FakeUnit:
    def __init__(self) -> None:
        self.open: frozenset[int] = frozenset()
        self.writes = 0

    def ports(self) -> frozenset[int]:
        return self.open

    def set_ports(self, ports: frozenset[int]) -> None:
        self.open = ports
        self.writes += 1


class FakeMemory:
    def __init__(self) -> None:
        self.notes: dict[str, str] = {}
        self.writes = 0

    def get(self, name: str) -> str | None:
        return self.notes.get(name)

    def set(self, name: str, value: str) -> None:
        self.notes[name] = value
        self.writes += 1

    def forget(self, name: str) -> None:
        self.notes.pop(name, None)


class FakeClock:
    def __init__(self) -> None:
        self.time = datetime(2025, 1, 1, tzinfo=UTC)

    def now(self) -> datetime:
        return self.time

    def advance(self, by: timedelta) -> None:
        self.time += by


class Fakes:
    """One fake of everything."""

    def __init__(self) -> None:
        self.http = FakeHttp()
        self.files = FakeFiles()
        self.exec = FakeExec()
        self.services = FakeServices()
        self.kube = FakeKube()
        self.process = FakeProcess()
        self.relations = FakeRelations()
        self.secrets = FakeSecrets()
        self.unit = FakeUnit()
        self.memory = FakeMemory()
        self.clock = FakeClock()

    def ports(self) -> dict[type, Any]:
        return {
            Http: self.http,
            Files: self.files,
            Exec: self.exec,
            Services: self.services,
            Kube: self.kube,
            Process: self.process,
            Relations: self.relations,
            Secrets: self.secrets,
            Unit: self.unit,
            Memory: self.memory,
            Clock: self.clock,
        }

    @property
    def writes(self) -> int:
        return sum(getattr(port, "writes", 0) for port in self.ports().values())
