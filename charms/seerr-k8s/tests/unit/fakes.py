# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The outside world of the charm, as far as Seerr's tests need it.

The charm reaches Seerr and Kubernetes through `httpx`. Each is answered here like the real
thing, so tests judge what the charm leaves behind.
"""

import json
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from arrna.testing import FakeKube

type Route = Callable[[httpx.Request], httpx.Response]


def _json(status: int, body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


class FakeSeerr:
    """Seerr 3, as far as the charm uses it.

    It writes settings.json with a key of its own when it starts, and keeps the key it read
    until it starts again, as the real one does. It answers the calls that need a user, or the
    key, with 403 until the administrator exists, and rejects a first-run login without
    `serverType`. Jellyfin's users are given by the test as `jellyfin_users`.
    """

    def __init__(self, config: Path) -> None:
        self._file = config / "settings.json"
        self.running = False
        self.key = ""
        self.initialized = False
        self.admin: str | None = None
        self.jellyfin_users: dict[tuple[str, str], bool] = {}
        self.jellyfin_libraries: list[dict[str, str]] = []
        self.enabled: list[str] = []
        self.servers: dict[str, list[dict[str, Any]]] = {"radarr": [], "sonarr": []}
        self.counts: dict[str, int] = {"pending": 2, "available": 7}
        self.calls: list[tuple[str, str]] = []
        self.fail_on: str | None = None
        self._next_id = 0

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [call for call in self.calls if call[0] not in ("GET", "HEAD")]

    @property
    def settings(self) -> dict[str, Any]:
        return json.loads(self._file.read_text())

    @property
    def key_in_file(self) -> str:
        return self.settings["main"]["apiKey"]

    def start(self) -> None:
        """The service started: write settings.json the first time, and read the key from it."""
        if not self._file.exists():
            self._file.write_text(
                json.dumps({"main": {"apiKey": secrets.token_urlsafe(24), "mediaServerType": 4}})
            )
        self.key = self.key_in_file
        self.running = True

    def set_up_by_hand(self, server: str, admin: str = "person") -> None:
        """What a person does in the web UI wizard."""
        settings = self.settings
        settings["main"]["mediaServerType"] = {"plex": 1, "jellyfin": 2}[server]
        self._file.write_text(json.dumps(settings))
        self.admin = admin
        self.initialized = True

    def handle(self, request: httpx.Request) -> httpx.Response:
        # Seerr reads the key at start, and between a new key in the file and the restart
        # that picks it up, nothing answers.
        if not self.running or self.key_in_file != self.key:
            raise httpx.ConnectError("Connection refused", request=request)
        method, path = request.method, request.url.path.removeprefix("/api/v1")
        self.calls.append((method, path))
        if self.fail_on == path:
            return _json(500, {})
        body = json.loads(request.content) if request.content else {}
        params = request.url.params
        match method, path:
            case "GET", "/status":
                return _json(200, {"version": "3.4.1"})
            case "GET", "/settings/public":
                return _json(200, {"initialized": self.initialized})
            case "POST", "/auth/jellyfin":
                return self._jellyfin_login(body)
        if request.headers.get("x-api-key") != self.key or self.admin is None:
            return _json(403, {})
        return self._admin(method, path, body, dict(params))

    def _jellyfin_login(self, body: dict[str, Any]) -> httpx.Response:
        if self.admin is not None:
            return _json(403, {})
        if body.get("serverType") != 2:
            return _json(500, {"message": "NO_ADMIN_USER"})
        if not self.jellyfin_users.get((body["username"], body["password"])):
            return _json(401, {})
        self.admin = body["username"]
        settings = self.settings
        settings["main"]["mediaServerType"] = 2
        self._file.write_text(json.dumps(settings))
        return _json(200, {"id": 1})

    def _admin(
        self, method: str, path: str, body: dict[str, Any], params: dict[str, str]
    ) -> httpx.Response:
        parts = path.strip("/").split("/")
        match method, path:
            case "POST", "/settings/jellyfin/library/sync":
                if not self.jellyfin_libraries:
                    return _json(404, {})
                return _json(200, self.jellyfin_libraries)
            case "PUT", _ if parts[:3] == ["settings", "jellyfin", "library"] and len(parts) == 4:
                if body != {"enabled": True}:
                    return _json(400, {})
                self.enabled.append(parts[3])
                return _json(200, {})
            case "POST", "/settings/initialize":
                self.initialized = True
                return _json(200, {"initialized": True})
            case "GET", "/request/count":
                return _json(200, self.counts)
        if parts[0] == "settings" and len(parts) > 1 and parts[1] in self.servers:
            return self._servers(method, parts, body)
        return _json(404, {})

    def _servers(self, method: str, parts: list[str], body: dict[str, Any]) -> httpx.Response:
        servers = self.servers[parts[1]]
        match method, len(parts):
            case "GET", 2:
                return _json(200, servers)
            case "POST", 2:
                self._next_id += 1
                servers.append({**body, "id": self._next_id})
                self._single_default(servers, self._next_id, body)
                return _json(201, servers[-1])
        found = next((s for s in servers if s["id"] == int(parts[2])), None)
        if found is None:
            return _json(404, {})
        if method == "PUT":
            found.update(body)
            self._single_default(servers, found["id"], body)
            return _json(200, found)
        servers.remove(found)
        return _json(200, found)

    @staticmethod
    def _single_default(servers: list[dict[str, Any]], keep: int, body: dict[str, Any]) -> None:
        """Seerr lets one server per tier be the default, the one saved last."""
        if body.get("isDefault"):
            for server in servers:
                if server["id"] != keep and bool(server.get("is4k")) == bool(body.get("is4k")):
                    server["isDefault"] = False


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
        containers = [{"name": n} for n in ("charm", "seerr")]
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
        cluster.objects["EndpointSlice", "kubernetes"] = {
            "metadata": {
                "name": "kubernetes",
                "namespace": "default",
                "labels": {"kubernetes.io/service-name": "kubernetes"},
            },
            "endpoints": [{"addresses": ["192.168.0.132"]}],
            "ports": [{"name": "https", "port": 6443}],
        }
        self.restart_pod()

    def _list(self, request: httpx.Request, kind: str) -> httpx.Response:
        selector = request.url.params.get("labelSelector", "")
        wanted = dict(pair.split("=", 1) for pair in selector.split(",") if pair)
        items = [
            found
            for (found_kind, _), found in self.cluster.objects.items()
            if found_kind == kind and wanted.items() <= found["metadata"].get("labels", {}).items()
        ]
        return _json(200, {"items": items})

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
        if parts[-1] == "endpointslices":
            return self._list(request, "EndpointSlice")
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
