# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Related apps, both sides running their own genes, end up configured in each other.

Each app answers only its own HTTP calls, so these check what relation data carries.
"""

from typing import Any

import pytest
from jellyfin_like import Jellyfin
from plex_like import Plex
from prowlarr_like import Prowlarr
from qbittorrent_like import QBittorrent
from sabnzbd_like import Sabnzbd
from seerr_like import Seerr
from stack import Stack
from test_flaresolverr import FlareSolverr

from radarr_like import Radarr


def key(app: Any) -> str:
    return app.fakes.secrets.stored["api-key"]["api-key"]


def settle(stack: Stack) -> dict[str, Any]:
    """Settle, then check that another round writes nothing, so neither side undoes the other."""
    reports = stack.settle()
    writes = stack.writes
    stack.settle()
    assert stack.writes == writes
    return reports


def fields(item: dict[str, Any]) -> dict[str, Any]:
    return {field["name"]: field["value"] for field in item["fields"]}


def test_radarr_uses_qbittorrent_with_the_login_qbittorrent_set(radarr: Radarr) -> None:
    qbit = QBittorrent()
    stack = Stack(radarr, qbit)
    stack.relate("radarr:download-client", "qbittorrent:download-client")

    settle(stack)

    (client,) = radarr.arr.clients.values()
    address = (fields(client)["host"], fields(client)["port"], fields(client)["useSsl"])
    assert address == ("qbittorrent.media.svc.cluster.local", 8080, False)
    assert (fields(client)["username"], fields(client)["password"]) == ("charmarr", qbit.password)
    assert fields(client)["movieCategory"] == "radarr"
    assert "radarr" in qbit.api.categories


def test_radarr_uses_sabnzbd_with_the_key_sabnzbd_made(radarr: Radarr) -> None:
    sab = Sabnzbd(unsafe_mode=True)
    stack = Stack(radarr, sab)
    stack.relate("radarr:download-client", "sabnzbd:download-client")

    settle(stack)

    (client,) = radarr.arr.clients.values()
    address = (fields(client)["host"], fields(client)["port"], fields(client)["urlBase"])
    assert address == ("sabnzbd.media.svc.cluster.local", 8080, "/sabnzbd")
    assert fields(client)["apiKey"] == sab.api.key()
    assert fields(client)["movieCategory"] == "radarr"
    assert sab.api.categories["radarr"] == "movies"


def test_prowlarr_manages_radarr_with_the_key_radarr_shared(
    radarr: Radarr, prowlarr: Prowlarr
) -> None:
    stack = Stack(radarr, prowlarr)
    stack.relate("radarr:media-indexer", "prowlarr:media-indexer")

    settle(stack)

    (application,) = prowlarr.api.applications.values()
    assert application["implementation"] == "Radarr"
    assert fields(application)["baseUrl"] == "http://radarr.media.svc.cluster.local:7878/radarr"
    assert fields(application)["apiKey"] == key(radarr) == radarr.arr.setting("ApiKey")


def test_prowlarr_sends_requests_through_flaresolverr(prowlarr: Prowlarr) -> None:
    stack = Stack(prowlarr, FlareSolverr())
    stack.relate("prowlarr:flaresolverr", "flaresolverr:flaresolverr")

    settle(stack)

    (proxy,) = prowlarr.api.proxies.values()
    assert proxy["implementation"] == "FlareSolverr"
    assert fields(proxy)["host"] == "http://flaresolverr.media.svc.cluster.local:8191"


@pytest.mark.parametrize("server", [Jellyfin, Plex])
def test_media_servers_get_a_library_for_radarrs_folder(radarr: Radarr, server: type) -> None:
    media = server()
    if isinstance(media, Plex):
        media = Plex(claim_token="claim-1")
        media.settle()
        media.api.start_for_the_first_time()
    stack = Stack(radarr, media)
    stack.relate(f"{media.app.name}:media-manager", "radarr:media-manager")

    settle(stack)

    if isinstance(media, Plex):
        locations = [library["location"] for library in media.api.created]
    else:
        locations = [location for _, _, location in media.api.libraries]
    assert locations == ["/data/media/movies"]


class JellyfinLogins:
    """Seerr's login to Jellyfin, answered by the Jellyfin fake."""

    def __init__(self, jellyfin: Jellyfin) -> None:
        self._jellyfin = jellyfin

    def get(self, login: tuple[str, str], default: bool | None = None) -> bool:
        return login == self._jellyfin.api.user


def test_seerr_finishes_its_setup_with_the_login_jellyfin_shared() -> None:
    seerr, jellyfin = Seerr(), Jellyfin()
    seerr.api.jellyfin_users = JellyfinLogins(jellyfin)  # type: ignore[assignment]
    stack = Stack(seerr, jellyfin)
    stack.relate("seerr:media-server", "jellyfin:media-server")

    settle(stack)

    assert jellyfin.api.user
    assert seerr.api.initialized
    assert seerr.api.admin == jellyfin.api.user[0]


def test_seerr_set_up_through_jellyfin_requests_from_radarr(radarr: Radarr) -> None:
    seerr, jellyfin = Seerr(), Jellyfin()
    seerr.api.jellyfin_users = JellyfinLogins(jellyfin)  # type: ignore[assignment]
    stack = Stack(radarr, seerr, jellyfin)
    stack.relate("seerr:media-server", "jellyfin:media-server")
    stack.relate("seerr:media-manager", "radarr:media-manager")
    stack.relate("jellyfin:media-manager", "radarr:media-manager")

    settle(stack)

    (server,) = seerr.api.servers["radarr"]
    assert (server["hostname"], server["port"]) == ("radarr.media.svc.cluster.local", 7878)
    assert server["apiKey"] == key(radarr)
    assert server["activeDirectory"] == "/data/media/movies"
    assert [location for _, _, location in jellyfin.api.libraries] == ["/data/media/movies"]


def test_seerr_finishes_its_setup_with_plex_by_hand_only() -> None:
    seerr, plex = Seerr(), Plex()
    stack = Stack(seerr, plex)
    stack.relate("seerr:media-server", "plex:media-server")

    reports = settle(stack)

    assert not seerr.api.initialized
    assert reports["seerr"].waiting
