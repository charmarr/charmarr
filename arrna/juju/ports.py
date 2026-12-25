# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The real ports. Each call makes one attempt."""

import json
import logging
import os
import signal
import ssl
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import cache, cached_property
from importlib import import_module
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import ops

from arrna.juju.facts import DATA_KEY, active_relations
from arrna.juju.secrets import JujuSecrets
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

FIELD_MANAGER = "arrna"
SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")

# Both log every request, and a URL may contain a key.
for _library in ("httpx", "httpcore"):
    logging.getLogger(_library).setLevel(logging.WARNING)


@cache
def tls() -> ssl.SSLContext:
    """Loading the certificates takes longer than most requests, so do it once."""
    return httpx.create_ssl_context()


def preload() -> None:
    """Load what `httpx` would otherwise load during the first request."""
    tls()
    for module in ("httpcore", "encodings.idna"):
        import_module(module)


class RealHttp:
    def __init__(self, timeout: float = 5) -> None:
        self._timeout = timeout

    @cached_property
    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=self._timeout, verify=tls())

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        try:
            response = self._client.request(
                method,
                url,
                headers=dict(headers or {}),
                json=json,
                timeout=self._timeout if timeout is None else timeout,
            )
        except httpx.HTTPError as e:
            parts = urlsplit(url)
            where = f"{parts.hostname}:{parts.port}" if parts.port else parts.hostname
            raise PortError(f"No answer from {where} ({type(e).__name__})") from None
        return HttpResponse(status=response.status_code, body=response.text)


class _Pebble:
    def __init__(self, unit: ops.Unit) -> None:
        self._unit = unit

    @contextmanager
    def _container(self, name: str, doing: str) -> Iterator[ops.Container]:
        try:
            yield self._unit.get_container(name)
        except (ops.pebble.Error, TimeoutError) as e:
            # The error text can contain a service's output, so it stays out of the reason.
            raise PortError(f"{name}: cannot {doing} ({type(e).__name__})") from e


class PebbleFiles(_Pebble):
    def read(self, container: str, path: str) -> str | None:
        with self._container(container, f"read {path}") as c:
            try:
                with c.pull(path) as file:
                    return file.read()
            except ops.pebble.PathError as e:
                if e.kind == "not-found":
                    return None
                raise

    def write(
        self, container: str, path: str, content: str, *, uid: int, gid: int, mode: int
    ) -> None:
        with self._container(container, f"write {path}") as c:
            c.push(path, content, make_dirs=True, permissions=mode, user_id=uid, group_id=gid)

    def remove(self, container: str, path: str) -> None:
        with self._container(container, f"remove {path}") as c:
            c.remove_path(path, recursive=True)

    def owner(self, container: str, path: str) -> tuple[int, int] | None:
        with self._container(container, f"look at {path}") as c:
            try:
                info = c.list_files(path, itself=True)[0]
            except ops.pebble.APIError as e:
                if e.code == 404:
                    return None
                raise
            return (info.user_id or 0, info.group_id or 0)

    def set_owner(self, container: str, path: str, *, uid: int, gid: int) -> None:
        with self._container(container, f"change the owner of {path}") as c:
            c.exec(["chown", "-R", f"{uid}:{gid}", path]).wait()

    def make_dir(self, container: str, path: str, *, uid: int, gid: int) -> None:
        with self._container(container, f"create {path}") as c:
            c.make_dir(path, make_parents=True, user_id=uid, group_id=gid)


class PebbleExec(_Pebble):
    def run(
        self,
        container: str,
        command: Sequence[str],
        *,
        uid: int | None = None,
        gid: int | None = None,
        timeout: float | None = None,
    ) -> ExecResult:
        with self._container(container, f"run {command[0]}") as c:
            try:
                process = c.exec(list(command), user_id=uid, group_id=gid, timeout=timeout)
                stdout, stderr = process.wait_output()
            except ops.pebble.ExecError as e:
                return ExecResult(code=e.exit_code, stdout=e.stdout or "", stderr=e.stderr or "")
            return ExecResult(code=0, stdout=stdout or "", stderr=stderr or "")


class PebbleServices(_Pebble):
    wake_command = (
        "env",
        "PEBBLE_SOCKET=/charm/container/pebble.socket",
        "/charm/bin/pebble",
        "notify",
        "arrna.internal/watch",
    )

    def plan(self, container: str) -> Mapping[str, Any]:
        with self._container(container, "read the plan") as c:
            return c.get_plan().to_dict()

    def update(self, container: str, label: str, layer: Mapping[str, Any]) -> None:
        with self._container(container, f"start {label}") as c:
            c.add_layer(label, ops.pebble.Layer(dict(layer)), combine=True)  # type: ignore[arg-type]
            if layer.get("services"):
                c.replan()

    def running(self, container: str, service: str) -> bool:
        with self._container(container, "list services") as c:
            found = c.get_services(service).get(service)
            return found is not None and found.is_running()

    def start(self, container: str, service: str) -> None:
        with self._container(container, f"start {service}") as c:
            c.start(service)


class RealKube:
    """Talks to the Kubernetes API with the pod's own service account.

    Plain requests instead of a client library: only four calls are needed, and
    dictionaries keep fields that a library's models would drop.
    """

    def __init__(self, account: Path | None = None) -> None:
        self._account = account or SERVICE_ACCOUNT

    @cached_property
    def _client(self) -> httpx.Client:
        host = os.environ.get("KUBERNETES_SERVICE_HOST", "kubernetes.default.svc")
        port = os.environ.get("KUBERNETES_SERVICE_PORT", "443")
        try:
            token = (self._account / "token").read_text()
            trust = ssl.create_default_context(cafile=str(self._account / "ca.crt"))
        except OSError as e:
            raise PortError("No Kubernetes service account in the charm container") from e
        return httpx.Client(
            base_url=f"https://{f'[{host}]' if ':' in host else host}:{port}",
            headers={"Authorization": f"Bearer {token}"},
            verify=trust,
            trust_env=False,
            timeout=10,
        )

    def get(
        self, api_version: str, kind: str, name: str, namespace: str | None
    ) -> dict[str, Any] | None:
        return self._send("GET", api_version, kind, name, namespace)

    def find(
        self, api_version: str, kind: str, namespace: str | None, labels: Mapping[str, str]
    ) -> list[dict[str, Any]]:
        selector = ",".join(f"{key}={value}" for key, value in labels.items())
        found = self._send(
            "GET", api_version, kind, "", namespace, params={"labelSelector": selector}
        )
        return list((found or {}).get("items", []))

    def apply(self, manifest: Mapping[str, Any]) -> dict[str, Any]:
        metadata = manifest["metadata"]
        result = self._send(
            "PATCH",
            manifest["apiVersion"],
            manifest["kind"],
            metadata["name"],
            metadata.get("namespace"),
            # JSON is valid YAML, and this is the only type Kubernetes accepts for apply.
            content_type="application/apply-patch+yaml",
            body=manifest,
            force=True,
        )
        assert result is not None
        return result

    def patch(
        self,
        api_version: str,
        kind: str,
        name: str,
        namespace: str | None,
        patch: Mapping[str, Any],
    ) -> None:
        content_type = "application/strategic-merge-patch+json"
        self._send(
            "PATCH", api_version, kind, name, namespace, content_type=content_type, body=patch
        )

    def delete(self, api_version: str, kind: str, name: str, namespace: str | None) -> None:
        # Background removes what the object owns too, such as the pods of a Job.
        body = {"propagationPolicy": "Background"}
        self._send("DELETE", api_version, kind, name, namespace, body=body)

    def _send(
        self,
        method: str,
        api_version: str,
        kind: str,
        name: str,
        namespace: str | None,
        *,
        content_type: str = "application/json",
        body: Mapping[str, Any] | None = None,
        force: bool = False,
        params: Mapping[str, str] | None = None,
    ) -> dict[str, Any] | None:
        """Return the object, or None if there is none. Without a name, the list."""
        root = "apis" if "/" in api_version else "api"
        place = f"namespaces/{namespace}/" if namespace else ""
        params = dict(params or {})
        if method == "PATCH":
            params["fieldManager"] = FIELD_MANAGER
        if force:
            params["force"] = "true"
        what = f"{method.lower()} {kind} {name}".rstrip()
        path = f"/{root}/{api_version}/{place}{plural(kind)}"
        try:
            response = self._client.request(
                method,
                f"{path}/{name}" if name else path,
                params=params,
                content=json.dumps(body) if body is not None else None,
                headers={"Content-Type": content_type},
            )
        except httpx.HTTPError as e:
            raise PortError(f"No answer from Kubernetes ({type(e).__name__})") from e
        if response.status_code == 404 and method != "PATCH":
            return None
        # Admission checks refuse with 403 too, such as a resize the storage class cannot do.
        if response.status_code == 403 and _not_permitted(response):
            raise PortError(f"Not allowed to {what}. Deploy with --trust", needs_human=True)
        if response.is_error:
            raise PortError(f"Kubernetes refused to {what}: {_reason(response)}")
        return response.json()


def _not_permitted(response: httpx.Response) -> bool:
    """Whether RBAC refused: 'pods "p" is forbidden: User "u" cannot get resource ...'.

    Without a reason, assume so.
    """
    message = _reason(response)
    return "is forbidden: User " in message or message == f"status {response.status_code}"


def _reason(response: httpx.Response) -> str:
    try:
        return str(response.json()["message"])
    except (ValueError, KeyError, TypeError):
        return f"status {response.status_code}"


def plural(kind: str) -> str:
    name = kind.lower()
    if name == "endpoints":
        return name
    if name.endswith("y") and name[-2] not in "aeiou":
        return f"{name[:-1]}ies"
    return f"{name}es" if name.endswith(("s", "x", "ch", "sh")) else f"{name}s"


class LocalProcess:
    """Background processes in the charm container. They end with the pod."""

    def __init__(self, folder: Path, unit: str) -> None:
        self._folder = folder
        hook = "JUJU_DISPATCH_PATH=hooks/update-status ./dispatch"
        self.wake_command = ("juju-exec", unit, hook)

    def write(self, name: str, content: str) -> bool:
        file = self._folder / name
        if file.exists() and file.read_text() == content:
            return False
        _replace(file, content)
        return True

    def path(self, name: str) -> str:
        return str(self._folder / name)

    def ensure(self, name: str, command: Sequence[str]) -> bool:
        pid_file = self._folder / f"{name}.pid"
        old = _started_earlier(pid_file)
        if old and old["command"] == list(command):
            return False
        if old:
            os.kill(old["pid"], signal.SIGTERM)
        # Its own session and no shared pipes, otherwise Juju waits for it to end the hook.
        environment = {k: v for k, v in os.environ.items() if not k.startswith("JUJU_")}
        process = subprocess.Popen(
            list(command),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            cwd="/",
            env=environment,
        )
        _replace(pid_file, json.dumps({"pid": process.pid, "command": list(command)}))
        return True


def _started_earlier(pid_file: Path) -> dict[str, Any] | None:
    """Return our process if it still runs. The ID may belong to something else by now."""
    try:
        saved = json.loads(pid_file.read_text())
        running = Path(f"/proc/{saved['pid']}/cmdline").read_bytes()
    except (OSError, ValueError):
        return None
    return saved if running.decode().rstrip("\0").split("\0") == saved["command"] else None


def _replace(file: Path, content: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    draft = file.with_name(f"{file.name}.new")
    draft.write_text(content)
    draft.replace(file)


class JujuRelations:
    def __init__(self, charm: ops.CharmBase, secrets: JujuSecrets) -> None:
        self._charm = charm
        self._secrets = secrets

    def publish(self, endpoint: str, data: Mapping[str, Any]) -> bool:
        changed = False
        for relation in self._writable(endpoint):
            if self._published(relation) != data:
                text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
                relation.data[self._charm.app][DATA_KEY] = text
                changed = True
        return changed

    def clear(self, endpoint: str) -> bool:
        related = [r for r in self._writable(endpoint) if DATA_KEY in r.data[self._charm.app]]
        for relation in related:
            del relation.data[self._charm.app][DATA_KEY]
        return bool(related)

    def share_secret(self, endpoint: str, label: str) -> str:
        secret_id = self._secrets.id(label)
        for relation in self._writable(endpoint):
            # Data and grant are saved together, so an ID already published is already granted.
            if secret_id not in (self._published(relation) or {}).values():
                self._secrets.grant(label, relation)
        return secret_id

    def _writable(self, endpoint: str) -> list[ops.Relation]:
        """Only the leader may write app data."""
        return active_relations(self._charm, endpoint) if self._charm.unit.is_leader() else []

    def _published(self, relation: ops.Relation) -> Mapping[str, Any] | None:
        try:
            return json.loads(relation.data[self._charm.app].get(DATA_KEY, ""))
        except ValueError:
            return None


class JujuUnit:
    def __init__(self, unit: ops.Unit) -> None:
        self._unit = unit

    def ports(self) -> frozenset[int]:
        return frozenset(p.port for p in self._unit.opened_ports() if p.port is not None)

    def set_ports(self, ports: frozenset[int]) -> None:
        self._unit.set_ports(*sorted(ports))


class StorageMemory:
    """A small file on a Juju storage, which the charm container mounts too."""

    def __init__(self, model: ops.Model, storage: str) -> None:
        self._model = model
        self._storage = storage

    @cached_property
    def _file(self) -> Path:
        attached = self._model.storages[self._storage]
        if not attached:
            raise PortError(f"Waiting for storage {self._storage}")
        try:
            location = attached[0].location
        except (ops.ModelError, KeyError) as e:
            # Juju lists the storage before its volume is provisioned.
            raise PortError(f"Waiting for storage {self._storage}") from e
        # An empty location, which Path reads as the working directory.
        if location == Path():
            raise PortError(f"Waiting for storage {self._storage}")
        return location / ".arrna.json"

    def _notes(self) -> dict[str, str]:
        try:
            return json.loads(self._file.read_text())
        except (OSError, ValueError):
            return {}

    def get(self, name: str) -> str | None:
        return self._notes().get(name)

    def set(self, name: str, value: str) -> None:
        self._save({**self._notes(), name: value})

    def forget(self, name: str) -> None:
        notes = self._notes()
        if notes.pop(name, None) is not None:
            self._save(notes)

    def _save(self, notes: dict[str, str]) -> None:
        try:
            _replace(self._file, json.dumps(notes))
        except OSError as e:
            raise PortError(f"Cannot write to storage {self._storage}: {e.strerror}") from e


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


def real_ports(charm: ops.CharmBase, secrets: JujuSecrets, memory: str) -> dict[type, Any]:
    ports: dict[type, Any] = {
        Http: RealHttp(),
        Files: PebbleFiles(charm.unit),
        Exec: PebbleExec(charm.unit),
        Services: PebbleServices(charm.unit),
        Kube: RealKube(),
        Process: LocalProcess(charm.charm_dir / ".arrna", charm.unit.name),
        Relations: JujuRelations(charm, secrets),
        Secrets: secrets,
        Unit: JujuUnit(charm.unit),
        Clock: SystemClock(),
    }
    if memory in charm.meta.storages:
        ports[Memory] = StorageMemory(charm.model, memory)
    return ports
