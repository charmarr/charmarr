# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The outside world of the charm, at the HTTP level.

Today's charm and the ArrNA charm reach Kubernetes and gluetun through `httpx`,
so the same tests can judge both.
"""

import json
from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit

import httpx
from arrna.testing import FakeKube

_KINDS = {
    "statefulsets": "StatefulSet",
    "pods": "Pod",
    "services": "Service",
    "configmaps": "ConfigMap",
    "endpointslices": "EndpointSlice",
}


def _json(status: int, body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


def _status(code: int, message: str) -> dict[str, Any]:
    return {
        "kind": "Status",
        "apiVersion": "v1",
        "status": "Failure",
        "code": code,
        "message": message,
    }


class Clock:
    """Time that only moves when a sleep moves it."""

    def __init__(self) -> None:
        self.now = 1_000_000.0
        self.slept = 0.0

    def sleep(self, seconds: float) -> None:
        self.slept += seconds
        self.now += seconds


class KubeApi:
    """The Kubernetes API in front of ArrNA's fake cluster.

    `restart_pod` does what the StatefulSet controller does: the new pod runs
    the current template.
    """

    def __init__(self, cluster: FakeKube) -> None:
        self.cluster = cluster
        self.writes: list[tuple[str, str, str]] = []

    def get(self, kind: str, name: str) -> dict[str, Any] | None:
        return self.cluster.objects.get((kind, name))

    def restart_pod(self, app: str) -> None:
        self.cluster.restart_pod(app)
        template = self.cluster.objects["StatefulSet", app]["spec"]["template"]
        pod = self.cluster.objects["Pod", f"{app}-0"]
        pod["spec"] = deepcopy(template["spec"])
        pod["metadata"]["annotations"] = deepcopy(template.get("metadata", {}).get("annotations"))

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
            return _json(200, {"items": self._find(kind, request)})
        if request.method == "GET":
            return _json(200, current) if current else _json(404, _status(404, "not found"))
        if request.method != "PATCH":
            return _json(405, _status(405, f"unexpected {request.method}"))
        body = json.loads(request.content)
        content_type = request.headers.get("content-type", "")
        if "apply-patch" in content_type:
            self.cluster.apply({**body, "apiVersion": api_version, "kind": kind})
        elif "strategic-merge-patch" in content_type and current is not None:
            self.cluster.patch(api_version, kind, name, None, body)
        else:
            return _json(404, _status(404, "not found"))
        self.writes.append((request.method, kind, name))
        return _json(200, self.cluster.objects[kind, name])

    def _find(self, kind: str, request: httpx.Request) -> list[dict[str, Any]]:
        selector = request.url.params.get("labelSelector", "")
        labels = dict(pair.split("=", 1) for pair in selector.split(",") if pair)
        return self.cluster.find("", kind, None, labels)


class Gluetun:
    """Gluetun's control API on localhost:8000, and the internet behind its tunnel.

    `public_ip` is what gluetun reports, which it caches: it can stay set after
    the tunnel dies. `tunnel_up` is whether traffic really gets out.
    """

    def __init__(self) -> None:
        self.running = True
        self.public_ip = "203.0.113.7"
        self.tunnel_up = True

    def control(self, request: httpx.Request) -> httpx.Response:
        if not self.running:
            raise httpx.ConnectError("Connection refused", request=request)
        if request.url.path == "/v1/publicip/ip":
            return _json(200, {"public_ip": self.public_ip})
        if request.url.path == "/v1/vpn/status":
            # Gluetun says running whether or not its tunnel works.
            return _json(200, {"status": "running"})
        return _json(404, {})

    def internet(self, request: httpx.Request) -> httpx.Response:
        """Cloudflare's trace, as everything else, reached only through the tunnel."""
        if not self.tunnel_up:
            raise httpx.ConnectTimeout("Timed out", request=request)
        return httpx.Response(200, text=f"fl=1\nip={self.public_ip}\nloc=NL\n")


class Network:
    """Routes every httpx request: Kubernetes, gluetun's API, or the internet."""

    def __init__(self, kube: KubeApi, gluetun: Gluetun) -> None:
        self._routes = {"kube.test": kube.handle, "localhost:8000": gluetun.control}
        self._internet = gluetun.internet

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = urlsplit(str(request.url)).netloc.removesuffix(":443")
        response = self._routes.get(host, self._internet)(request)
        response.request = request
        return response
