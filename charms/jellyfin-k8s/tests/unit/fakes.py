# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The outside world of the charm, as far as Jellyfin's tests need it.

The charm reaches Jellyfin and Kubernetes through `httpx`. Each is answered here like the real
thing, so tests judge what the charm leaves behind.
"""

import json
import re
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from arrna.testing import FakeKube

type Route = Callable[[httpx.Request], httpx.Response]

SYSTEM_XML = """\
<?xml version="1.0" encoding="utf-8"?>
<ServerConfiguration xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <LogFileRetentionDays>3</LogFileRetentionDays>
  <IsStartupWizardCompleted>{done}</IsStartupWizardCompleted>
  <EnableMetrics>{metrics}</EnableMetrics>
</ServerConfiguration>
"""


def _json(status: int, body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


class FakeJellyfin:
    """Jellyfin 10.11, as far as the charm uses it.

    It rejects what the real server rejects: the wizard's calls once the wizard is complete,
    `POST /Startup/User` before the default user was read, a login with the wrong password, and
    any other call without a session token or an API key. It seeds system.xml when it first
    answers, as the real one does when it starts.
    """

    def __init__(self, config: Path) -> None:
        self._file = config / "system.xml"
        self.up = True
        self.completed = False
        self.user: tuple[str, str] | None = None
        self.keys: dict[str, str] = {}
        self.sessions: set[str] = set()
        self.libraries: list[dict[str, str]] = []
        self.calls: list[tuple[str, str]] = []
        self.fail_on: str | None = None
        self.default_user_read = False

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [call for call in self.calls if call[0] != "GET"]

    def locations(self) -> list[str]:
        return [library["path"] for library in self.libraries]

    def set_admin_password(self, password: str) -> None:
        """What a person does in Jellyfin's UI. Sessions made with the old one end."""
        assert self.user is not None
        self.user = (self.user[0], password)
        self.sessions.clear()

    def seed(self) -> None:
        if not self._file.exists():
            self._file.write_text(SYSTEM_XML.format(done="false", metrics="false"))

    def _authorized(self, request: httpx.Request) -> bool:
        match = re.search(r'Token="([^"]+)"', request.headers.get("authorization", ""))
        return bool(match) and (match[1] in self.sessions or match[1] in self.keys)

    def handle(self, request: httpx.Request) -> httpx.Response:
        if not self.up:
            raise httpx.ConnectError("Connection refused", request=request)
        self.seed()
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        if self.fail_on == path:
            return _json(500, {})
        body = json.loads(request.content) if request.content else {}
        if method == "GET" and path == "/System/Info/Public":
            return _json(200, {"Version": "10.11.11", "StartupWizardCompleted": self.completed})
        if path.startswith("/Startup/"):
            return self._startup(method, path, body)
        if method == "POST" and path == "/Users/AuthenticateByName":
            if self.user != (body["Username"], body["Pw"]):
                return _json(401, {})
            token = secrets.token_hex(16)
            self.sessions.add(token)
            return _json(200, {"AccessToken": token})
        if not self._authorized(request):
            return _json(401, {})
        return self._authorized_call(request, method, path, body)

    def _startup(self, method: str, path: str, body: dict[str, Any]) -> httpx.Response:
        if self.completed:
            return _json(401, {})
        match method, path:
            case "GET", "/Startup/User":
                self.default_user_read = True
            case "POST", "/Startup/User":
                if not self.default_user_read:
                    return _json(404, {})
                self.user = (body["Name"], body["Password"])
            case "POST", "/Startup/Complete":
                self.completed = True
                self._file.write_text(
                    self._file.read_text().replace(
                        "<IsStartupWizardCompleted>false", "<IsStartupWizardCompleted>true"
                    )
                )
        return httpx.Response(
            204 if method == "POST" else 200, json={} if method == "GET" else None
        )

    def _authorized_call(
        self, request: httpx.Request, method: str, path: str, body: dict[str, Any]
    ) -> httpx.Response:
        params = request.url.params
        match method, path.removeprefix("/Auth/Keys/"):
            case "GET", "/Auth/Keys":
                items = [{"AppName": a, "AccessToken": t} for t, a in self.keys.items()]
                return _json(200, {"Items": items})
            case "POST", "/Auth/Keys":
                self.keys[secrets.token_hex(16)] = params["app"]
                return httpx.Response(204)
            case "DELETE", token if path.startswith("/Auth/Keys/"):
                self.keys.pop(token, None)
                return httpx.Response(204)
            case "GET", "/Library/VirtualFolders":
                return _json(
                    200,
                    [
                        {
                            "Name": lib["name"],
                            "CollectionType": lib["type"],
                            "Locations": [lib["path"]],
                        }
                        for lib in self.libraries
                    ],
                )
            case "POST", "/Library/VirtualFolders":
                (info,) = body["LibraryOptions"]["PathInfos"]
                self.libraries.append(
                    {
                        "name": params["name"],
                        "type": params["collectionType"],
                        "path": info["Path"],
                    }
                )
                return httpx.Response(204)
        return _json(404, {})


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
        containers = [{"name": n} for n in ("charm", "jellyfin")]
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
