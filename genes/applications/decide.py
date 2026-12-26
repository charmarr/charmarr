# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any

from arrna import Desired, Identity, Once, Peer, Peers
from arrna.effects import Publish
from genes.applications.facts import (
    Applications,
    ApplicationsSettings,
    IndexerOffer,
    IndexerRequest,
    SyncIndexers,
)
from genes.arr_app.facts import ArrApi
from genes.ingress.facts import UrlBase

ENDPOINT = "media-indexer"
SYNC = "indexer-sync"

# What each media manager is called in Prowlarr.
_IMPLEMENTATIONS = {
    "radarr": ("Radarr", "RadarrSettings"),
    "sonarr": ("Sonarr", "SonarrSettings"),
    "lidarr": ("Lidarr", "LidarrSettings"),
    "readarr": ("Readarr", "ReadarrSettings"),
    "whisparr": ("Whisparr", "WhisparrSettings"),
}

_SYNC_LEVELS = {"full-sync": "fullSync", "add-remove-only": "addOnly", "disabled": "disabled"}

# Newznab categories, the defaults of Prowlarr's application schema.
# https://wiki.servarr.com/en/prowlarr/settings#categories
_CATEGORIES = {
    "radarr": [2000, 2010, 2020, 2030, 2040, 2045, 2050, 2060, 2070, 2080, 2090],
    "sonarr": [5000, 5010, 5020, 5030, 5040, 5045, 5050, 5060, 5070, 5080, 5090],
    "lidarr": [3000, 3010, 3020, 3030, 3040, 3050, 3060],
    "readarr": [7000, 7010, 7020, 7030, 7040, 7050, 7060],
    "whisparr": [6000, 6010, 6020, 6030, 6040, 6045, 6050, 6060, 6070, 6080, 6090],
}


def offer(port: int, api_key: str, me: Identity, base: UrlBase) -> Desired:
    """Tell the media managers how to reach this app. `api_key` is the credential's label."""
    values = {
        "api_url": f"http://{me.service_host}:{port}",
        "indexer": "prowlarr",
        "base_path": base.path,
    }
    publish = Publish(
        endpoint=ENDPOINT,
        model=IndexerOffer,
        values=values,
        secrets={"api_key_secret_id": api_key},
    )
    return Desired.of(publish)


def applications(
    port: int,
    me: Identity,
    peers: Peers[IndexerRequest],
    settings: ApplicationsSettings,
    api: ArrApi,
) -> Desired:
    url = f"http://{me.service_host}:{port}"
    level = _SYNC_LEVELS[settings.sync_level]
    wanted = {p.data.instance_name: application(p, url, level) for p in peers.ready}
    return Desired.of(
        # A manager whose data we cannot read yet may still be wanted, so nothing is removed.
        Applications(api=api, applications=wanted, prune=not peers.pending),
        # Prowlarr stores its own key inside every indexer it pushed, so a new key needs a push.
        Once(name=SYNC, effect=SyncIndexers(api=api), inputs=(api.key,)),
    )


def application(peer: Peer[IndexerRequest], indexer_url: str, level: str) -> dict[str, Any]:
    data = peer.data
    implementation, contract = _IMPLEMENTATIONS[data.manager]
    base_url = data.api_url.rstrip("/") + (data.base_path or "")
    return {
        "name": data.instance_name,
        "syncLevel": level,
        "implementation": implementation,
        "configContract": contract,
        "fields": [
            {"name": "prowlarrUrl", "value": indexer_url},
            {"name": "baseUrl", "value": base_url},
            {
                "name": "apiKey",
                "value": peer.secrets["api_key_secret_id"]["api-key"].get_secret_value(),
            },
            {"name": "syncCategories", "value": _CATEGORIES[data.manager]},
        ],
        "tags": [],
    }
