# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from pydantic import SecretStr

from arrna import Desired, Identity, Peer, Peers
from arrna.effects import Publish
from genes.arr_app.facts import ArrApi
from genes.download_clients.facts import DownloadClientData, DownloadClientRequest, DownloadClients

ENDPOINT = "download-client"

_KIND = {
    "qbittorrent": ("torrent", "QBittorrent", "QBittorrentSettings"),
    "sabnzbd": ("usenet", "Sabnzbd", "SabnzbdSettings"),
}


def request(manager: str, me: Identity) -> Desired:
    values = {"manager": manager, "instance_name": me.app}
    return Desired.of(Publish(endpoint=ENDPOINT, model=DownloadClientRequest, values=values))


def clients(
    category_field: str, me: Identity, peers: Peers[DownloadClientData], api: ArrApi
) -> Desired:
    wanted = {p.data.instance_name: client(p, category_field, me.app) for p in peers.ready}
    # A client whose data we cannot read yet may still be wanted, so nothing is removed.
    return Desired.of(DownloadClients(api=api, clients=wanted, prune=not peers.pending))


def client(peer: Peer[DownloadClientData], category_field: str, category: str) -> dict[str, Any]:
    data = peer.data
    protocol, implementation, contract = _KIND[data.client]
    url = urlsplit(data.api_url)
    if data.client == "qbittorrent":
        login = _secret(peer.secrets["credentials_secret_id"])
        auth = [
            {"name": "username", "value": login["username"]},
            {"name": "password", "value": login["password"]},
        ]
    else:
        auth = [{"name": "apiKey", "value": _secret(peer.secrets["api_key_secret_id"])["api-key"]}]
    return {
        "enable": True,
        "protocol": protocol,
        "priority": 1,
        "name": data.instance_name,
        "implementation": implementation,
        "configContract": contract,
        "fields": [
            {"name": "host", "value": url.hostname},
            {"name": "port", "value": url.port or 8080},
            {"name": "useSsl", "value": url.scheme == "https"},
            {"name": "urlBase", "value": data.base_path or ""},
            *auth,
            {"name": category_field, "value": category},
        ],
        "tags": [],
    }


def _secret(content: Mapping[str, SecretStr]) -> dict[str, str]:
    return {name: value.get_secret_value() for name, value in content.items()}
