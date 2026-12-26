# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The outside world of the charm, at the HTTP level.

Today's charm and the ArrNA charm reach Prowlarr and Kubernetes through `httpx`,
so the same tests can judge both.
"""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from arrna.testing import FakeKube

type Route = Callable[[httpx.Request], httpx.Response]


def _json(status: int, body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


# Prowlarr never shows a stored secret back.
SECRET_FIELDS = ("apiKey",)
MASK = "********"


def masked(item: dict[str, Any]) -> dict[str, Any]:
    fields = [
        {**field, "value": MASK} if field["name"] in SECRET_FIELDS else field
        for field in item.get("fields", [])
    ]
    return {**item, "fields": fields}


class FakeProwlarr:
    """Prowlarr's API, as far as the charm uses it.

    Like the real app, it takes only the key in its config.xml, and serves under
    the URL base set there.
    """

    def __init__(self, config: Path) -> None:
        self._config = config / "config.xml"
        self.up = True
        self.applications: dict[int, dict[str, Any]] = {}
        self.proxies: dict[int, dict[str, Any]] = {}
        self.tags: list[dict[str, Any]] = []
        self.commands: list[dict[str, Any]] = []
        self.writes: list[tuple[str, str]] = []
        self.refuse_proxy_updates = False
        self.proxy_update_attempts = 0
        self._next_id = 1

    def _setting(self, name: str) -> str | None:
        if not self._config.exists():
            return None
        found = re.search(rf"<{name}>([^<]*)</{name}>", self._config.read_text())
        return found.group(1) if found else None

    def handle(self, request: httpx.Request) -> httpx.Response:
        if not self.up:
            raise httpx.ConnectError("Connection refused", request=request)
        base = self._setting("UrlBase") or ""
        path = request.url.path
        if not path.startswith(f"{base}/"):
            return _json(404, {"message": "Not Found"})
        path = path.removeprefix(base)
        if path == "/ping":
            return _json(200, {"status": "OK"})
        key = request.headers.get("X-Api-Key") or request.url.params.get("apikey")
        if key is None or key != self._setting("ApiKey"):
            return _json(401, {"message": "Unauthorized"})
        if request.method != "GET":
            self.writes.append((request.method, path))
        return self._api(request.method, path.removeprefix("/api/v1"), request)

    def _api(self, method: str, path: str, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        match method, path.rstrip("/").split("/")[1:]:
            case "GET", ["config", "host"]:
                port = int(self._setting("Port") or 9696)
                urlbase = self._setting("UrlBase")
                return _json(200, {"id": 1, "bindAddress": "*", "port": port, "urlBase": urlbase})
            case "GET", ["applications"]:
                return _json(200, [masked(a) for a in self.applications.values()])
            case "GET", ["applications", number]:
                return _json(200, masked(self.applications[int(number)]))
            case "POST", ["applications"]:
                return _json(201, self._add(self.applications, body))
            case "PUT", ["applications", number]:
                self.applications[int(number)] = {**body, "id": int(number)}
                return _json(202, self.applications[int(number)])
            case "DELETE", ["applications", number]:
                del self.applications[int(number)]
                return _json(200, {})
            case "GET", ["tag"]:
                return _json(200, self.tags)
            case "POST", ["tag"]:
                tag = {"id": self._take_id(), "label": body["label"]}
                self.tags.append(tag)
                return _json(201, tag)
            case "GET", ["indexerProxy"]:
                return _json(200, list(self.proxies.values()))
            case "POST", ["indexerProxy"]:
                return _json(201, self._add(self.proxies, body))
            case "PUT", ["indexerProxy", number]:
                self.proxy_update_attempts += 1
                if self.refuse_proxy_updates:
                    return _json(400, {"message": "Bad Request"})
                self.proxies[int(number)] = {**body, "id": int(number)}
                return _json(202, self.proxies[int(number)])
            case "DELETE", ["indexerProxy", number]:
                del self.proxies[int(number)]
                return _json(200, {})
            case "POST", ["command"]:
                self.commands.append(body)
                return _json(201, {"name": body["name"]})
        return _json(404, {"message": f"No route for {method} {path}"})

    def _take_id(self) -> int:
        self._next_id += 1
        return self._next_id - 1

    def _add(self, items: dict[int, dict[str, Any]], body: dict[str, Any]) -> dict[str, Any]:
        number = self._take_id()
        items[number] = {**body, "id": number}
        return items[number]

    @property
    def forced_syncs(self) -> int:
        return len(
            [
                c
                for c in self.commands
                if c == {"name": "ApplicationIndexerSync", "forceSync": True}
            ]
        )


_KINDS = {
    "statefulsets": "StatefulSet",
    "pods": "Pod",
    "configmaps": "ConfigMap",
    "networkpolicies": "NetworkPolicy",
}


class KubeApi:
    """The Kubernetes API in front of ArrNA's fake cluster."""

    def __init__(self, cluster: FakeKube, app: str, namespace: str) -> None:
        self.cluster = cluster
        self._app = app
        self._namespace = namespace
        containers = [{"name": n} for n in ("charm", "prowlarr", "scraparr")]
        labels = {"app.kubernetes.io/name": app}
        cluster.objects["StatefulSet", app] = {
            "apiVersion": "apps/v1",
            "kind": "StatefulSet",
            "metadata": {"name": app, "namespace": namespace, "generation": 1},
            "spec": {
                "selector": {"matchLabels": labels},
                "serviceName": f"{app}-endpoints",
                "template": {"metadata": {"labels": labels}, "spec": {"containers": containers}},
            },
            "status": {"observedGeneration": 1, "updateRevision": "1", "replicas": 1},
        }
        self.restart_pod()

    def restart_pod(self) -> None:
        """Do what Kubernetes does after the pod template changed."""
        self.cluster.restart_pod(self._app)
        self.cluster.objects["Pod", f"{self._app}-0"].update(apiVersion="v1", kind="Pod")

    def pod_is_current(self) -> bool:
        labels = self.cluster.objects["Pod", f"{self._app}-0"]["metadata"]["labels"]
        return labels["controller-revision-hash"] == self.statefulset()["status"]["updateRevision"]

    def statefulset(self) -> dict[str, Any]:
        return self.cluster.objects["StatefulSet", self._app]

    def pod_spec(self) -> dict[str, Any]:
        return self.statefulset()["spec"]["template"]["spec"]

    def container(self, name: str) -> dict[str, Any] | None:
        return next((c for c in self.pod_spec()["containers"] if c["name"] == name), None)

    def handle(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        try:
            kind = _KINDS[parts[-2]]
            name = parts[-1]
            api_version = "v1" if parts[0] == "api" else "/".join(parts[1:3])
        except (IndexError, KeyError):
            return _json(404, _status(404, f"unknown path {request.url.path}"))
        current = self.cluster.objects.get((kind, name))
        if request.method == "GET":
            return _json(200, current) if current else _json(404, _status(404, "not found"))
        if request.method == "DELETE":
            if current is None:
                return _json(404, _status(404, "not found"))
            self.cluster.delete(api_version, kind, name, self._namespace)
            return _json(200, _status(200, "deleted"))
        body = json.loads(request.content)
        content_type = request.headers.get("content-type", "")
        if "apply-patch" in content_type:
            result = self.cluster.apply({**body, "apiVersion": api_version, "kind": kind})
            return _json(200, result)
        if "strategic-merge-patch" in content_type or "merge-patch" in content_type:
            if current is None:
                return _json(404, _status(404, "not found"))
            self.cluster.patch(api_version, kind, name, self._namespace, body)
            return _json(200, self.cluster.objects[kind, name])
        return _json(415, _status(415, f"unsupported patch type {content_type}"))


def _status(code: int, message: str) -> dict[str, Any]:
    return {
        "kind": "Status",
        "apiVersion": "v1",
        "status": "Failure",
        "code": code,
        "message": message,
        "reason": "NotFound" if code == 404 else "",
    }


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
