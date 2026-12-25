# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The outside world of the charm, as far as qBittorrent's tests need it.

The charm reaches qBittorrent through `httpx` and through `curl` run in its container, and
Kubernetes through `httpx`. Each is answered here like the real thing, so tests judge what
the charm leaves behind.
"""

import base64
import hashlib
import json
import re
import secrets
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from arrna.ports import ExecResult
from arrna.testing import FakeKube

type Route = Callable[[httpx.Request], httpx.Response]


def _json(status: int, body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


PREFERENCES = {
    "save_path": "/config/qBittorrent/downloads",
    "auto_tmm_enabled": False,
    "torrent_changed_tmm_enabled": True,
    "category_changed_tmm_enabled": False,
    "save_path_changed_tmm_enabled": False,
}


class FakeQBittorrent:
    """qBittorrent's WebUI, as far as the charm uses it.

    Requests from inside the pod need no login, as the charm's config makes it. Like the real
    app, changing the password through the API stores its hash in qBittorrent.conf at once.
    The charm POSTs with `curl` in the container, which `curl` answers.
    """

    def __init__(self, config: Path) -> None:
        self._file = config / "qBittorrent" / "config" / "qBittorrent.conf"
        self.up = True
        self.preferences: dict[str, Any] = dict(PREFERENCES)
        self.categories: dict[str, str] = {}
        self.writes: list[str] = []
        self.password_changes = 0
        self.curls: list[list[str]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if not self.up:
            raise httpx.ConnectError("Connection refused", request=request)
        match request.method, request.url.path:
            case "GET", "/api/v2/app/version":
                return httpx.Response(200, text="v5.2.3")
            case "GET", "/api/v2/app/preferences":
                return _json(200, self.preferences)
            case "GET", "/api/v2/torrents/categories":
                return _json(
                    200, {n: {"name": n, "savePath": p} for n, p in self.categories.items()}
                )
        return _json(404, {"message": "Not Found"})

    def curl(self, command: list[str], read: Callable[[str], str]) -> ExecResult:
        """`read` reads a file in the container, where the charm puts the form's values."""
        self.curls.append(command)
        if not self.up:
            return ExecResult(code=7, stdout="000")
        form = {}
        for flag, argument in pairwise(command):
            if flag == "--data-urlencode":
                name, _, file = argument.partition("@")
                form[name] = read(file)
        path = urlsplit(command[-1]).path.removeprefix("/api/v2")
        self.writes.append(path)
        match path:
            case "/app/setPreferences":
                self._set_preferences(json.loads(form["json"]))
            case "/torrents/createCategory":
                if form["category"] in self.categories:
                    return ExecResult(code=0, stdout="409")
                self.categories[form["category"]] = form["savePath"]
            case _:
                return ExecResult(code=0, stdout="404")
        return ExecResult(code=0, stdout="200")

    def _set_preferences(self, changes: dict[str, Any]) -> None:
        if "web_ui_password" in changes:
            self.password_changes += 1
            self._store_password(changes.pop("web_ui_password"))
        changes.pop("web_ui_username", None)
        self.preferences.update(changes)

    def _store_password(self, password: str) -> None:
        salt = secrets.token_bytes(16)
        raw = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, 100000)
        hashed = f"{base64.b64encode(salt).decode()}:{base64.b64encode(raw).decode()}"
        text = self._file.read_text() if self._file.exists() else ""
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.write_text(_store_as_5_3(text, hashed))


def _store_as_5_3(text: str, hashed: str) -> str:
    """The hash where qBittorrent 5.3 writes it: quoted, in [WebUI]. Old copies stay."""
    line = f'Password_PBKDF2="@ByteArray({hashed})"'
    section = re.search(r"^\[WebUI\]\n(?:(?!\[).*\n?)*", text, re.MULTILINE)
    if section is None:
        return f"{text}\n[WebUI]\n{line}\n".lstrip("\n")
    body, found = re.subn(r"^Password_PBKDF2=.*$", lambda _: line, section[0], flags=re.MULTILINE)
    if not found:
        body = body.replace("\n", f"\n{line}\n", 1)
    return text[: section.start()] + body + text[section.end() :]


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
        containers = [{"name": n} for n in ("charm", "qbittorrent", "qbittorrent-exporter")]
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
