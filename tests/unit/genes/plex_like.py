# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A Plex-like recipe on in-memory fakes, and fake Plex and plex.tv."""

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, urlsplit

from arrna import Gene, Peers, Report
from arrna._peers import gather_peers
from arrna.ports import HttpResponse, PortError
from arrna.testing import App
from genes import arr_app, media_server, plex, topology
from genes.media_manager.facts import MediaManagerData
from genes.plex.facts import PREFERENCES, PlexSettings

CONTAINERS = ("plex", "plex-exporter")
FRESH = '<?xml version="1.0" encoding="utf-8"?>\n<Preferences ProcessedMachineIdentifier="m-1"/>\n'


def recipe() -> list[Gene]:
    return [
        arr_app.run_as(uid=1000, gid=1000),
        media_server.transcoding(containers=("plex",)),
        plex.gene(),
        plex.readiness(),
        media_server.LIBRARIES,
        plex.libraries(),
        plex.exporter(),
        topology.gene((topology.Relation(name="media-server", role="provides"),)),
    ]


class FakePlex:
    """Answers while the service runs. Makes Preferences.xml when it first starts."""

    def __init__(self, app: App) -> None:
        self._app = app
        self.sections: list[dict[str, str]] = []
        self.created: list[dict[str, str]] = []
        self.down = False
        self.broken_list = False
        self.claims = {"claim-1": "online-1", "claim-2": "online-2"}
        self.exchanged: list[str] = []
        self.plex_tv_down = False

    def start_for_the_first_time(self, text: str = FRESH) -> None:
        self._app.fakes.files.write("plex", PREFERENCES, text, uid=1000, gid=1000, mode=0o600)

    def preferences(self) -> str:
        return self._app.fakes.files.read("plex", PREFERENCES) or ""

    def answer(self, method: str, url: str, body: Any) -> HttpResponse:
        parts = urlsplit(url)
        query = {name: values[0] for name, values in parse_qs(parts.query).items()}
        if parts.netloc == "plex.tv":
            return self._plex_tv(query)
        if self.down or not self._app.fakes.services.running("plex", "plex"):
            raise PortError("Connection refused")
        if parts.path == "/identity":
            return HttpResponse(status=200, body="<MediaContainer/>")
        if self.broken_list:
            return HttpResponse(status=200, body="not xml")
        if method == "POST":
            self.created.append(query)
            self.sections.append(query)
            return HttpResponse(status=201)
        directories = "".join(
            f'<Directory><Location path="{s["location"]}"/></Directory>' for s in self.sections
        )
        return HttpResponse(status=200, body=f"<MediaContainer>{directories}</MediaContainer>")

    def _plex_tv(self, query: dict[str, str]) -> HttpResponse:
        if self.plex_tv_down:
            raise PortError("No answer from plex.tv")
        self.exchanged.append(query["token"])
        if query["token"] not in self.claims:
            return HttpResponse(status=401)
        token = self.claims[query["token"]]
        return HttpResponse(
            status=200, body=f"<user><authentication-token>{token}</authentication-token></user>"
        )


class Plex:
    """The recipe, its fakes, and what is related to it."""

    def __init__(self, *, claim_token: str = "") -> None:
        self.app = App(
            "plex",
            recipe(),
            containers=CONTAINERS,
            model="media",
            settings=[PlexSettings(claim_token=claim_token)],  # type: ignore[arg-type]
        )
        self.app.fakes.files.make_dir("plex", "/config", uid=0, gid=0)
        self.api = FakePlex(self.app)
        self.app.fakes.http.answer = self.api.answer
        self._published: dict[str, dict[str, str]] = {}

    def relate_manager(
        self,
        name: str,
        manager: str,
        *folders: str,
        variant: str = "standard",
    ) -> None:
        data = MediaManagerData(
            api_url=f"http://{name}:7878",
            api_key_secret_id="secret:1",
            manager=manager,
            instance_name=name,
            quality_profiles=[],
            root_folders=list(folders),
            variant=variant,  # type: ignore[arg-type]
        )
        self._published.setdefault("media-manager", {})[name] = data.model_dump_json()

    def run(self, **options: Any) -> Report:
        base = self.app.base(
            {endpoint: tuple(sorted(apps)) for endpoint, apps in self._published.items()}
        )
        for need in self.app.recipe.needs:
            published: Mapping[str, str] = self._published.get(need.endpoint, {})
            base[Peers[need.model]] = gather_peers(need, published.items(), lambda _: None)
        return self.app.run(base, **options)

    def settle(self) -> Report:
        for _ in range(5):
            report = self.run()
            if not report.changed:
                return report
        raise AssertionError("Still changing")

    @property
    def fakes(self) -> Any:
        return self.app.fakes


def token_in(text: str) -> str | None:
    found = re.search(r'PlexOnlineToken="([^"]+)"', text)
    return found.group(1) if found else None
