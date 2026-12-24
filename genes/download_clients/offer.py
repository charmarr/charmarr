# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The download client's side of `download-client`: how the media managers reach it.

Call `offer` from the gene that holds the client's credential, so it runs once the
secret exists.
"""

from typing import Literal

from arrna import Identity, Peers
from arrna.effects import Publish
from genes.download_clients.facts import DownloadClientData, DownloadClientRequest

ENDPOINT = "download-client"


def offer(
    me: Identity,
    *,
    client: Literal["qbittorrent", "sabnzbd"],
    port: int,
    credential: str,
    base_path: str | None = None,
) -> Publish:
    """`credential` is the label of the secret the managers log in with.

    qBittorrent logs in with a username and password, SABnzbd with an API key.
    """
    torrent = client == "qbittorrent"
    field = "credentials_secret_id" if torrent else "api_key_secret_id"
    values = {
        "api_url": f"http://{me.service_host}:{port}",
        "client": client,
        "client_type": "torrent" if torrent else "usenet",
        "instance_name": me.app,
        "base_path": base_path,
    }
    return Publish(
        endpoint=ENDPOINT, model=DownloadClientData, values=values, secrets={field: credential}
    )


# Where each kind of media manager's downloads go, below the client's download folder.
FOLDERS = {
    "radarr": "movies",
    "sonarr": "tv",
    "lidarr": "music",
    "readarr": "books",
    "whisparr": "xxx",
}


def categories(peers: Peers[DownloadClientRequest], root: str) -> dict[str, str]:
    """The download folder of every media manager that uses the client, by its name."""
    return {
        peer.data.instance_name: f"{root}/{FOLDERS.get(peer.data.manager, 'other')}"
        for peer in peers.ready
    }
