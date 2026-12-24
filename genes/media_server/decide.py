# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Literal

from arrna import Absent, Desired, Identity, Peers
from arrna.effects import PodPart, Publish
from genes.media_manager.facts import MediaManagerData
from genes.media_server.facts import (
    Libraries,
    Library,
    MediaServerData,
    TranscodingSettings,
)

ENDPOINT = "media-server"
MANAGERS = "media-manager"
DRI = "/dev/dri"
VOLUME = "dev-dri"

_NAMES = {"radarr": "Movies", "sonarr": "TV Shows"}
_ANIME = {"radarr": "Anime Movies", "sonarr": "Anime"}


def libraries(peers: Peers[MediaManagerData]) -> Libraries:
    found = {
        folder: Library(name=_name(p.data), kind=_kind(p.data.manager), path=folder)
        for p in sorted(peers.ready, key=lambda p: p.data.instance_name)
        for folder in p.data.root_folders
    }
    return Libraries(libraries=tuple(found[f] for f in sorted(found)))


def _name(data: MediaManagerData) -> str:
    if data.variant == "anime":
        return _ANIME.get(data.manager, "Anime")
    base = _NAMES.get(data.manager, "Media")
    return f"{base} (4K)" if data.variant == "4k" else base


def _kind(manager: str) -> Literal["movies", "shows"]:
    return "shows" if manager == "sonarr" else "movies"


def transcoding(containers: tuple[str, ...], settings: TranscodingSettings) -> Desired:
    """The node's GPU in the app's containers, or out of the pod when the option is off."""
    parts = (
        PodPart(kind="volume", name=VOLUME, value={"hostPath": {"path": DRI}}),
        *(PodPart(kind="mount", target=c, name=DRI, value={"name": VOLUME}) for c in containers),
    )
    if settings.hardware_transcoding:
        return Desired.of(*parts)
    return Desired.of(*(Absent(effect=part) for part in parts))


def offer(
    me: Identity,
    *,
    server: Literal["plex", "jellyfin"],
    port: int,
    credential: str | None = None,
) -> Publish:
    """How request managers reach the server. `credential` labels the admin login, if shared."""
    values = {"name": me.app, "api_url": f"http://{me.service_host}:{port}", "server": server}
    secrets = {"credentials_secret_id": credential} if credential else {}
    return Publish(endpoint=ENDPOINT, model=MediaServerData, values=values, secrets=secrets)
