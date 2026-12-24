# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The outside world of the charm, at the HTTP level.

The charm reaches Plex, plex.tv and Kubernetes through `httpx`, so these fakes sit
underneath it.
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

PREFERENCES = "Library/Application Support/Plex Media Server/Preferences.xml"
FRESH = '<?xml version="1.0" encoding="utf-8"?>\n<Preferences ProcessedMachineIdentifier="machine-1"/>\n'


def _json(status: int, body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


class FakePlex:
    """Plex, as far as the charm uses it.

    Plex makes Preferences.xml when it first starts, and answers its API with the token
    stored in it.
    """

    def __init__(self, config: Path) -> None:
        self._preferences = config / PREFERENCES
        self.up = True
        self.sections: list[dict[str, str]] = []
        self.created: list[dict[str, str]] = []

    def start(self, text: str = FRESH) -> None:
        self._preferences.parent.mkdir(parents=True, exist_ok=True)
        self._preferences.write_text(text)

    def preferences(self) -> str:
        return self._preferences.read_text()

    def handle(self, request: httpx.Request) -> httpx.Response:
        if not self.up:
            raise httpx.ConnectError("Connection refused", request=request)
        if request.url.path == "/identity":
            return httpx.Response(200, text='<MediaContainer machineIdentifier="machine-1"/>')
        if request.url.path != "/library/sections":
            return httpx.Response(404)
        found = re.search(r'PlexOnlineToken="([^"]+)"', self.preferences())
        if not found or request.headers.get("X-Plex-Token") != found.group(1):
            return httpx.Response(401)
        if request.method == "POST":
            query = dict(request.url.params)
            self.created.append(query)
            self.sections.append(query)
            return httpx.Response(201, text="<MediaContainer/>")
        directories = "".join(
            f'<Directory key="{i}" title="{s["name"]}" type="{s["type"]}">'
            f'<Location path="{s["location"]}"/></Directory>'
            for i, s in enumerate(self.sections)
        )
        return httpx.Response(200, text=f"<MediaContainer>{directories}</MediaContainer>")


class FakePlexTv:
    """The service that swaps a claim token for the server's own."""

    def __init__(self) -> None:
        self.valid = {"claim-1": "online-1", "claim-2": "online-2"}
        self.exchanged: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        token = request.url.params["token"]
        self.exchanged.append(token)
        if token not in self.valid:
            return httpx.Response(401, text="Unauthorized")
        return httpx.Response(
            200,
            text=f"<user><authentication-token>{self.valid[token]}</authentication-token></user>",
        )


_KINDS = {
    "statefulsets": "StatefulSet",
    "pods": "Pod",
    "configmaps": "ConfigMap",
    "networkpolicies": "NetworkPolicy",
}

API_SERVER = {
    "metadata": {"name": "kubernetes", "namespace": "default"},
    "endpoints": [{"addresses": ["192.168.0.132"]}],
    "ports": [{"name": "https", "port": 6443}],
}


class KubeApi:
    """The Kubernetes API in front of ArrNA's fake cluster."""

    def __init__(self, cluster: FakeKube, app: str, namespace: str) -> None:
        self.cluster = cluster
        self._app = app
        self._namespace = namespace
        containers = [{"name": n} for n in ("charm", "plex", "plex-exporter")]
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
        if parts[-1] == "endpointslices":
            return _json(200, {"items": [API_SERVER]})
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
