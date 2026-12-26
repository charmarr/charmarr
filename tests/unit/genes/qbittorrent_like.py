# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A qBittorrent-like recipe on in-memory fakes, and a fake qBittorrent API."""

import base64
import hashlib
import json
import re
import secrets
from collections.abc import Sequence
from itertools import pairwise
from typing import Any
from urllib.parse import urlsplit

from arrna import Gene, Peers, Report
from arrna._peers import gather_peers
from arrna.ports import ExecResult, HttpResponse, PortError
from arrna.testing import App
from genes import qbittorrent, storage_client, topology, vpn_client
from genes.qbittorrent.facts import CONFIG_FILE
from genes.vpn_client.facts import EgressSettings

PREFERENCES = {"save_path": "/downloads", "auto_tmm_enabled": False}
STORAGE = {"pvc_name": "shared", "mount_path": "/data", "puid": 1001, "pgid": 1002}


def recipe() -> list[Gene]:
    return [
        storage_client.gene(containers=("qbittorrent",)),
        vpn_client.gene(required=True),
        qbittorrent.GENE,
        qbittorrent.READINESS,
        topology.gene((topology.Relation(name="download-client", role="provides"),)),
    ]


class FakeQBittorrent:
    """Answers while the service runs. Changing the password stores its hash in the config."""

    def __init__(self, app: App) -> None:
        self._app = app
        self.preferences: dict[str, Any] = dict(PREFERENCES)
        self.categories: dict[str, str] = {}
        self.posts: list[tuple[str, dict[str, str]]] = []
        self.refusing = False
        self.down = False

    def answer(self, method: str, url: str, body: Any) -> HttpResponse:
        if self.down or not self._app.fakes.services.running("qbittorrent", "qbittorrent"):
            raise PortError("Connection refused")
        match urlsplit(url).path.removeprefix("/api/v2"):
            case "/app/version":
                return HttpResponse(status=200, body="v5.2.3")
            case "/app/preferences":
                return HttpResponse(status=200, body=json.dumps(self.preferences))
            case "/torrents/categories":
                found = {n: {"name": n, "savePath": p} for n, p in self.categories.items()}
                return HttpResponse(status=200, body=json.dumps(found))
        return HttpResponse(status=404)

    def run(self, container: str, command: Sequence[str], **_: Any) -> ExecResult:
        if command[0] != "curl":
            return ExecResult(code=0)
        files = self._app.fakes.files
        form = {
            name: files.read(container, file) or ""
            for flag, argument in pairwise(command)
            if flag == "--data-urlencode"
            for name, _, file in [argument.partition("@")]
        }
        path = urlsplit(command[-1]).path.removeprefix("/api/v2")
        self.posts.append((path, form))
        if self.refusing:
            return ExecResult(code=0, stdout="500")
        if path == "/torrents/createCategory":
            if form["category"] in self.categories:
                return ExecResult(code=0, stdout="409")
            self.categories[form["category"]] = form["savePath"]
        else:
            changes = json.loads(form["json"])
            if "web_ui_password" in changes:
                self._store(changes.pop("web_ui_password"))
            self.preferences.update(changes)
        return ExecResult(code=0, stdout="200")

    def _store(self, password: str) -> None:
        salt = secrets.token_bytes(16)
        raw = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, 100000)
        stored = f"{base64.b64encode(salt).decode()}:{base64.b64encode(raw).decode()}"
        files = self._app.fakes.files
        text = files.read("qbittorrent", CONFIG_FILE) or ""
        files.content["qbittorrent", CONFIG_FILE] = _store_as_5_3(text, stored)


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


class QBittorrent:
    """The recipe, its fakes, and what is related to it."""

    def __init__(self, *, unsafe: bool = True) -> None:
        self.app = App(
            "qbittorrent",
            recipe(),
            containers=("qbittorrent", "qbittorrent-exporter"),
            model="media",
            settings=[EgressSettings(unsafe_mode=unsafe)],
        )
        self.api = FakeQBittorrent(self.app)
        self.app.fakes.http.answer = self.api.answer
        self.app.fakes.exec = self.api  # pyright: ignore[reportAttributeAccessIssue]
        self.app.fakes.files.make_dir("qbittorrent", "/config", uid=0, gid=0)
        self.managers: dict[str, str] = {}
        self.storage = json.dumps(STORAGE)

    def run(self, **options: Any) -> Report:
        related = {"media-storage": ("storage",), "download-client": tuple(self.managers)}
        base = self.app.base(related)
        published = {
            "media-storage": {"storage": self.storage},
            "download-client": self.managers,
        }
        for need in self.app.recipe.needs:
            found = published.get(need.endpoint, {})
            base[Peers[need.model]] = gather_peers(need, found.items(), lambda _: None)
        return self.app.run(base, **options)

    def settle(self) -> Report:
        """Run like Juju would: again after the pod restarted, until nothing changes."""
        for _ in range(5):
            report = self.run()
            if report.pod_outdated:
                self.app.fakes.kube.restart_pod("qbittorrent")
            elif not report.changed:
                return report
        raise AssertionError("Still changing")

    def conf(self) -> str:
        return self.app.fakes.files.read("qbittorrent", CONFIG_FILE) or ""

    def manage(self, manager: str, name: str | None = None) -> None:
        name = name or manager
        self.managers[name] = json.dumps({"manager": manager, "instance_name": name})

    @property
    def running(self) -> bool:
        return self.app.fakes.services.running("qbittorrent", "qbittorrent")

    @property
    def password(self) -> str:
        return self.app.fakes.secrets.stored["credentials"]["password"]
