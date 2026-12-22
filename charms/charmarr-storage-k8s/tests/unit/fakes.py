# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The outside world of the charm, at the HTTP level.

Today's charm and the ArrNA charm reach Kubernetes through `httpx`, so the same
tests can judge both.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from arrna.testing import FakeKube

type Route = Callable[[httpx.Request], httpx.Response]
type JobResult = Literal["passed", "failed"] | None

_KINDS = {
    "persistentvolumeclaims": "PersistentVolumeClaim",
    "persistentvolumes": "PersistentVolume",
    "jobs": "Job",
}


def _json(status: int, body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


def _status(code: int, message: str) -> dict[str, Any]:
    reasons = {403: "Forbidden", 404: "NotFound", 409: "AlreadyExists"}
    return {
        "kind": "Status",
        "apiVersion": "v1",
        "status": "Failure",
        "code": code,
        "message": message,
        "reason": reasons.get(code, ""),
    }


class Clock:
    """Time that only moves when a test or a sleep moves it."""

    def __init__(self) -> None:
        self.now = 1_000_000.0
        self.slept = 0.0

    def sleep(self, seconds: float) -> None:
        self.slept += seconds
        self.now += seconds


class KubeApi:
    """The Kubernetes API in front of ArrNA's fake cluster, with what controllers do.

    A new PVC gets `pvc_phase`, as if the storage provisioner had answered. A new
    Job finishes with `job_result`, or keeps running if that is None.
    """

    def __init__(self, cluster: FakeKube, namespace: str, clock: Clock) -> None:
        self.cluster = cluster
        self._namespace = namespace
        self._clock = clock
        self.pvc_phase = "Bound"
        self.job_result: JobResult = "passed"
        self.refuse_resize = False
        self.writes: list[tuple[str, str, str]] = []
        self._finished: dict[str, float] = {}

    # --- what tests look at

    def get(self, kind: str, name: str) -> dict[str, Any] | None:
        return self.cluster.objects.get((kind, name))

    def names(self, kind: str) -> list[str]:
        return sorted(name for k, name in self.cluster.objects if k == kind)

    def jobs(self) -> list[dict[str, Any]]:
        return [self.cluster.objects["Job", name] for name in self.names("Job")]

    # --- what controllers do

    def finish_jobs(self, result: Literal["passed", "failed"]) -> None:
        for job in self.jobs():
            if not job.get("status"):
                self._finish(job, result)

    def later(self, seconds: float) -> None:
        """Let time pass. Finished Jobs past their ttlSecondsAfterFinished are removed."""
        self._clock.now += seconds
        for name, finished in list(self._finished.items()):
            ttl = self.cluster.objects["Job", name]["spec"].get("ttlSecondsAfterFinished")
            if ttl is not None and self._clock.now - finished >= ttl:
                self.cluster.objects.pop(("Job", name), None)
                del self._finished[name]

    def set_phase(self, kind: str, name: str, phase: str) -> None:
        self.cluster.objects[kind, name]["status"] = {"phase": phase}

    def _finish(self, job: dict[str, Any], result: Literal["passed", "failed"]) -> None:
        job["status"] = {"succeeded": 1} if result == "passed" else {"failed": 1}
        self._finished[job["metadata"]["name"]] = self._clock.now

    def _created(self, kind: str, obj: dict[str, Any]) -> None:
        created = datetime.fromtimestamp(self._clock.now, UTC)
        obj["metadata"]["creationTimestamp"] = created.strftime("%Y-%m-%dT%H:%M:%SZ")
        if kind == "PersistentVolumeClaim" and not obj.get("status"):
            obj["status"] = {"phase": self.pvc_phase}
        elif kind == "PersistentVolume" and not obj.get("status"):
            obj["status"] = {"phase": "Bound"}
        elif kind == "Job" and self.job_result is not None:
            self._finish(obj, self.job_result)

    # --- the API

    def handle(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        try:
            plural = parts[-2] if parts[-1] not in _KINDS else parts[-1]
            kind = _KINDS[plural]
            name = parts[-1] if parts[-1] != plural else ""
            api_version = "v1" if parts[0] == "api" else "/".join(parts[1:3])
        except (IndexError, KeyError):
            return _json(404, _status(404, f"unknown path {request.url.path}"))
        current = self.cluster.objects.get((kind, name)) if name else None
        if request.method == "GET" and not name:
            return _json(200, {"items": self._list(kind, request.url.params.get("labelSelector"))})
        if request.method == "GET":
            return _json(200, current) if current else _json(404, _status(404, "not found"))
        response = self._write(request, api_version, kind, name, current)
        if response.status_code < 400:
            self.writes.append((request.method, kind, name))
        return response

    def _list(self, kind: str, selector: str | None) -> list[dict[str, Any]]:
        wanted = dict(pair.split("=", 1) for pair in selector.split(",")) if selector else {}
        return [
            obj
            for (k, _), obj in sorted(self.cluster.objects.items())
            if k == kind and wanted.items() <= (obj["metadata"].get("labels") or {}).items()
        ]

    def _write(
        self,
        request: httpx.Request,
        api_version: str,
        kind: str,
        name: str,
        current: dict[str, Any] | None,
    ) -> httpx.Response:
        if request.method == "DELETE":
            if current is None:
                return _json(404, _status(404, "not found"))
            self.cluster.delete(api_version, kind, name, self._namespace)
            self._finished.pop(name, None)
            return _json(200, _status(200, "deleted"))
        body = json.loads(request.content)
        if request.method == "POST":
            name = body["metadata"]["name"]
            if (kind, name) in self.cluster.objects:
                return _json(409, _status(409, "already exists"))
            return self._apply(api_version, kind, body)
        content_type = request.headers.get("content-type", "")
        if "apply-patch" in content_type:
            return self._apply(api_version, kind, body)
        if "merge-patch" in content_type:
            if current is None:
                return _json(404, _status(404, "not found"))
            if kind == "PersistentVolumeClaim" and self.refuse_resize:
                # What Kubernetes answers when the storage class cannot grow claims.
                message = (
                    f'persistentvolumeclaims "{name}" is forbidden: only dynamically provisioned '
                    "pvc can be resized and the storageclass that provisions the pvc must "
                    "support resize"
                )
                return _json(403, _status(403, message))
            self.cluster.patch(api_version, kind, name, self._namespace, body)
            self._bind_freed(kind, self.cluster.objects[kind, name])
            return _json(200, self.cluster.objects[kind, name])
        return _json(415, _status(415, f"unsupported patch type {content_type}"))

    def _apply(self, api_version: str, kind: str, body: dict[str, Any]) -> httpx.Response:
        name = body["metadata"]["name"]
        new = (kind, name) not in self.cluster.objects
        self.cluster.apply({**body, "apiVersion": api_version, "kind": kind})
        obj = self.cluster.objects[kind, name]
        if new:
            self._created(kind, obj)
        self._bind_freed(kind, obj)
        return _json(200, obj)

    def _bind_freed(self, kind: str, obj: dict[str, Any]) -> None:
        """A released volume without a claimRef becomes available, and the claim binds it."""
        released = obj.get("status", {}).get("phase") == "Released"
        if kind == "PersistentVolume" and released and not obj["spec"].get("claimRef"):
            obj["status"] = {"phase": "Bound"}


class Network:
    """Routes every httpx request by host. Anything else has no answer."""

    def __init__(self, routes: dict[str, Route]) -> None:
        self._routes = routes
        self.unknown: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = urlsplit(str(request.url)).netloc
        route = self._routes.get(host)
        if route is None:
            self.unknown.append(host)
            raise httpx.ConnectError(f"No route to {host}", request=request)
        response = route(request)
        response.request = request
        return response
