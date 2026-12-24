# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Literal

from arrna import Identity
from genes.download_clients.facts import DownloadClientData
from genes.download_clients.offer import offer

ME = Identity(
    app="qbittorrent",
    model="media",
    unit="qbittorrent/0",
    leader=True,
    planned_units=1,
    service_host="qbittorrent.media.svc.cluster.local",
)


def published(
    client: Literal["qbittorrent", "sabnzbd"], base_path: str | None = None
) -> DownloadClientData:
    effect = offer(ME, client=client, port=8080, credential="credentials", base_path=base_path)
    ids = dict.fromkeys(effect.secrets, "secret:1")
    return DownloadClientData.model_validate({**effect.values, **ids})


def test_qbittorrent_offers_a_login_at_its_root() -> None:
    effect = offer(ME, client="qbittorrent", port=8080, credential="credentials")

    assert effect.secrets == {"credentials_secret_id": "credentials"}
    data = published("qbittorrent")
    assert data.api_url == "http://qbittorrent.media.svc.cluster.local:8080"
    assert (data.client_type, data.instance_name, data.base_path) == (
        "torrent",
        "qbittorrent",
        None,
    )


def test_sabnzbd_offers_an_api_key_under_its_url_base() -> None:
    effect = offer(ME, client="sabnzbd", port=8080, credential="api-key", base_path="/sabnzbd")

    assert effect.secrets == {"api_key_secret_id": "api-key"}
    data = published("sabnzbd", base_path="/sabnzbd")
    assert (data.client_type, data.base_path) == ("usenet", "/sabnzbd")
