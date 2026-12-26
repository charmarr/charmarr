# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Handlers for the common effects. Each reads first and writes only the difference."""

import shlex
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from pydantic import SecretStr, ValidationError

from arrna._fingerprint import fingerprint
from arrna._pod import STATEFUL_SET
from arrna.contract import Effect, EffectFailed, Function, Handler, Identity
from arrna.effects import (
    EnsureDir,
    EnsureOwner,
    EnsureUser,
    HttpProbe,
    KubeObject,
    Metrics,
    OpenPorts,
    PodPart,
    Publish,
    ReadyCheck,
    RunService,
    Watch,
    WriteFile,
)
from arrna.ports import Files, Kube, Process, Relations, Services, Unit

METRICS_PORT = 9099
METRICS_FILE = "metrics.prom"
_METRICS_SERVER = Path(__file__).resolve().with_name("_metrics_server.py")
_WATCH_SCRIPT = Path(__file__).resolve().with_name("_watch.sh")
RESTART_KEY = "__ARRNA_RESTART_ON"


# --- PUBLISH


def publish(effect: Publish, relations: Relations) -> bool:
    ids = {
        field: relations.share_secret(effect.endpoint, label)
        for field, label in effect.secrets.items()
    }
    try:
        data = effect.model.model_validate({**effect.values, **ids})
    except ValidationError as e:
        fields = ", ".join(".".join(map(str, error["loc"])) for error in e.errors())
        raise TypeError(f"{effect.model.__name__} for {effect.endpoint}: bad {fields}") from None
    return relations.publish(effect.endpoint, data.model_dump(mode="json"))


def unpublish(effect: Publish, relations: Relations) -> bool:
    return relations.clear(effect.endpoint)


def open_ports(present: tuple[OpenPorts, ...], absent: tuple[OpenPorts, ...], unit: Unit) -> bool:
    ports = frozenset(port for effect in present for port in effect.ports)
    if unit.ports() == ports:
        return False
    unit.set_ports(ports)
    return True


def metrics(present: tuple[Metrics, ...], absent: tuple[Metrics, ...], process: Process) -> bool:
    changed = process.write(METRICS_FILE, render_metrics(present))
    command = (sys.executable, str(_METRICS_SERVER), str(METRICS_PORT), process.path(METRICS_FILE))
    return process.ensure("metrics", command) or changed


def render_metrics(families: Iterable[Metrics]) -> str:
    lines: list[str] = []
    for family in families:
        lines += [f"# HELP {family.name} {family.help}", f"# TYPE {family.name} {family.type}"]
        for sample in family.samples:
            labels = ",".join(f'{k}="{_escape(v)}"' for k, v in sample.labels.items())
            lines.append(
                f"{family.name}{{{labels}}} {sample.value}"
                if labels
                else f"{family.name} {sample.value}"
            )
    return "\n".join(lines) + "\n"


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


# --- KUBE


def pod_parts(
    present: tuple[PodPart, ...], absent: tuple[PodPart, ...], kube: Kube, me: Identity
) -> bool:
    """Bring every part up to date with a single patch."""
    workload = kube.get(*STATEFUL_SET, me.app, me.model)
    if workload is None:
        raise EffectFailed(f"StatefulSet {me.app} not found")
    template = workload["spec"]["template"]
    missing = [part for part in present if not contains(_find(template, part), part.value)]
    # Kubernetes keeps an empty securityContext after its content is removed.
    leftover = [part for part in absent if _find(template, part) not in (None, {})]
    if not missing and not leftover:
        return False
    patch: dict[str, Any] = {}
    for part in missing:
        _put(patch, part, remove=False)
    for part in leftover:
        _put(patch, part, remove=True)
    _keep_order(patch, template)
    kube.patch(*STATEFUL_SET, me.app, me.model, {"spec": {"template": patch}})
    return True


def _keep_order(patch: dict[str, Any], template: Mapping[str, Any]) -> None:
    """Keep the containers that were there first, and add new ones after them.

    A strategic merge patch puts new list items first otherwise, and Juju reads the storage
    it attached from whichever container comes first, which must stay its own charm
    container: behind a sidecar, Juju takes its storage for unattached. Init containers keep
    the merge's order, which runs ours before Juju's charm-init: run first, charm-init fails
    on a recreated pod now and then.
    """
    spec = patch.get("spec") or {}
    if "containers" not in spec:
        return
    removed = {item["name"] for item in spec["containers"] if item.get("$patch") == "delete"}
    names = [item["name"] for item in (template.get("spec") or {}).get("containers") or ()]
    names += [item["name"] for item in spec["containers"] if item["name"] not in names]
    spec["$setElementOrder/containers"] = [{"name": name} for name in names if name not in removed]


_LISTS = {"volume": "volumes", "container": "containers", "init-container": "initContainers"}


def _named(items: Iterable[dict[str, Any]] | None, key: str, name: str) -> dict[str, Any] | None:
    return next((item for item in items or () if item.get(key) == name), None)


def _find(template: Mapping[str, Any], part: PodPart) -> Any:
    """Return the current value of a part, or None."""
    spec = template.get("spec") or {}
    match part.kind:
        case "volume" | "container" | "init-container":
            return _named(spec.get(_LISTS[part.kind]), "name", part.name)
        case "mount":
            container = _any_container(spec, part.target)
            return _named(container.get("volumeMounts"), "mountPath", part.name)
        case "container-field":
            return _any_container(spec, part.target).get(part.name)
        case "pod-field":
            return spec.get(part.name)
        case "annotation":
            return (template.get("metadata", {}).get("annotations") or {}).get(part.name)


def _any_container(spec: Mapping[str, Any], name: str) -> dict[str, Any]:
    return _named(spec.get("containers"), "name", name) or {}


def _put(patch: dict[str, Any], part: PodPart, *, remove: bool) -> None:
    """Add a part to a strategic merge patch."""
    if part.kind == "annotation":
        metadata = patch.setdefault("metadata", {}).setdefault("annotations", {})
        metadata[part.name] = None if remove else part.value
        return
    spec = patch.setdefault("spec", {})
    if part.kind == "pod-field":
        spec[part.name] = None if remove else part.value
    elif part.kind in _LISTS:
        entry = _entry(spec, _LISTS[part.kind], "name", part.name)
        entry.update({"$patch": "delete"} if remove else part.value or {})
        if part.kind == "volume" and not remove:
            # Otherwise a volume that changes type keeps its old type as well.
            entry["$retainKeys"] = ["name", *(part.value or {})]
    else:
        container = _entry(spec, "containers", "name", part.target)
        if part.kind == "container-field":
            container[part.name] = None if remove else part.value
        else:
            mount = _entry(container, "volumeMounts", "mountPath", part.name)
            mount.update({"$patch": "delete"} if remove else part.value or {})


def _entry(parent: dict[str, Any], field: str, key: str, name: str) -> dict[str, Any]:
    items = parent.setdefault(field, [])
    found = _named(items, key, name)
    if found is None:
        found = {key: name}
        items.append(found)
    return found


def contains(actual: Any, wanted: Any) -> bool:
    """Whether `actual` has everything in `wanted`. Kubernetes adds defaults of its own."""
    if isinstance(wanted, Mapping):
        return isinstance(actual, Mapping) and all(
            key in actual and contains(actual[key], value) for key, value in wanted.items()
        )
    if isinstance(wanted, list | tuple):
        return (
            isinstance(actual, list | tuple)
            and len(actual) == len(wanted)
            and all(contains(a, w) for a, w in zip(actual, wanted, strict=True))
        )
    return bool(actual == wanted)


def kube_object(effect: KubeObject, kube: Kube) -> bool:
    current = kube.get(*_address(effect))
    if current is not None and contains(current, effect.manifest):
        return False
    result = kube.apply(effect.manifest)
    # Kubernetes may write a value differently, such as 1024Mi for 1Gi. Then nothing changed.
    return current is None or _version(current) != _version(result)


def delete_kube_object(effect: KubeObject, kube: Kube) -> bool:
    current = kube.get(*_address(effect))
    if current is None or current["metadata"].get("deletionTimestamp"):
        return False
    kube.delete(*_address(effect))
    return True


def _address(effect: KubeObject) -> tuple[str, str, str, str | None]:
    manifest = effect.manifest
    metadata = manifest["metadata"]
    return manifest["apiVersion"], manifest["kind"], metadata["name"], metadata.get("namespace")


def _version(item: Mapping[str, Any]) -> Any:
    return item["metadata"].get("resourceVersion")


# --- FILES


def ensure_owner(effect: EnsureOwner, files: Files) -> bool:
    owner = files.owner(effect.container, effect.path)
    if owner is None:
        raise EffectFailed(f"{effect.path} does not exist")
    if owner == (effect.uid, effect.gid):
        return False
    files.set_owner(effect.container, effect.path, uid=effect.uid, gid=effect.gid)
    return True


def ensure_dir(effect: EnsureDir, files: Files) -> bool:
    if files.owner(effect.container, effect.path) is not None:
        return False
    files.make_dir(effect.container, effect.path, uid=effect.uid, gid=effect.gid)
    return True


def ensure_user(effect: EnsureUser, files: Files) -> bool:
    user = f"{effect.name}:x:{effect.uid}:{effect.gid}::{effect.home}:/bin/false"
    group = f"{effect.name}:x:{effect.gid}:"
    added = [
        _add_account(files, effect.container, "/etc/group", group, effect.gid),
        _add_account(files, effect.container, "/etc/passwd", user, effect.uid),
    ]
    return any(added)


def _add_account(files: Files, container: str, path: str, line: str, number: int) -> bool:
    lines = (files.read(container, path) or "").splitlines()
    if any(entry.split(":")[2:3] == [str(number)] for entry in lines):
        return False
    files.write(container, path, "\n".join([*lines, line]) + "\n", uid=0, gid=0, mode=0o644)
    return True


def write_file(effect: WriteFile, files: Files) -> bool:
    content = reveal(effect.content)
    if files.read(effect.container, effect.path) == content:
        return False
    files.write(
        effect.container,
        effect.path,
        content,
        uid=effect.uid,
        gid=effect.gid,
        mode=effect.mode,
    )
    return True


def remove_file(effect: WriteFile, files: Files) -> bool:
    if files.owner(effect.container, effect.path) is None:
        return False
    files.remove(effect.container, effect.path)
    return True


def reveal(value: str | SecretStr) -> str:
    return value.get_secret_value() if isinstance(value, SecretStr) else value


# --- SERVICES


def run_service(effect: RunService, services: Services) -> bool:
    service = _service(effect)
    if services.plan(effect.container).get("services", {}).get(effect.name) != service:
        services.update(effect.container, effect.name, {"services": {effect.name: service}})
        return True
    if not services.running(effect.container, effect.name):
        services.start(effect.container, effect.name)
        return True
    return False


def _service(effect: RunService) -> dict[str, Any]:
    environment = {name: reveal(value) for name, value in effect.environment.items()}
    if effect.restart_on:
        environment[RESTART_KEY] = fingerprint(effect.restart_on)
    service: dict[str, Any] = {
        "override": "replace",
        "command": effect.command,
        "startup": "enabled",
        "environment": environment,
        "user-id": effect.uid,
        "group-id": effect.gid,
        "working-dir": effect.working_dir,
    }
    return {name: value for name, value in service.items() if value not in (None, {})}


def ready_check(effect: ReadyCheck, services: Services) -> bool:
    check = {
        "override": "replace",
        "level": "ready",
        "http": {"url": effect.url},
        "period": f"{effect.period}s",
        "timeout": f"{effect.timeout}s",
        "threshold": effect.threshold,
    }
    current = services.plan(effect.container).get("checks", {}).get(effect.name)
    if current is not None and contains(current, check):
        return False
    services.update(effect.container, f"{effect.name}-check", {"checks": {effect.name: check}})
    return True


def watch(effect: Watch, services: Services, process: Process) -> bool:
    name = f"{effect.name}-watch"
    if not effect.container:
        return process.ensure(name, _watch_command(effect, process.wake_command))
    service = RunService(
        container=effect.container,
        name=name,
        command=shlex.join(_watch_command(effect, services.wake_command)),
    )
    return run_service(service, services)


def _watch_command(effect: Watch, wake: tuple[str, ...]) -> tuple[str, ...]:
    script = _WATCH_SCRIPT.read_text()
    port, probe = "", ()
    if isinstance(effect.probe, HttpProbe):
        # The kernel lists ports in hexadecimal.
        port = f"{effect.probe.port:04X}"
        probe = (f"http://localhost:{effect.probe.port}{effect.probe.path}",)
    else:
        probe = effect.probe.command
    # A changed value changes the command, and that restarts it.
    version = fingerprint(effect.restart_on)
    return ("sh", "-c", script, version, port, str(len(wake)), *wake, *probe)


HANDLERS: Mapping[type[Effect], Function | Handler] = {
    Publish: Handler(apply=publish, remove=unpublish),
    OpenPorts: open_ports,
    Metrics: metrics,
    PodPart: pod_parts,
    KubeObject: Handler(apply=kube_object, remove=delete_kube_object),
    EnsureOwner: ensure_owner,
    EnsureDir: ensure_dir,
    EnsureUser: ensure_user,
    WriteFile: Handler(apply=write_file, remove=remove_file),
    RunService: run_service,
    ReadyCheck: ready_check,
    Watch: watch,
}
