# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Download clients related to an *arr app, configured in it."""

from arrna import Desired, Gene, Identity, Need, Peers
from genes.arr_app.facts import ArrApi
from genes.download_clients import decide
from genes.download_clients.facts import DownloadClientData, DownloadClients
from genes.download_clients.handlers import download_clients


def gene(*, manager: str, category_field: str) -> Gene:
    """`category_field` is the app's name for the download category, such as movieCategory."""

    def request(me: Identity) -> Desired:
        return decide.request(manager, me)

    def clients(me: Identity, peers: Peers[DownloadClientData], api: ArrApi) -> Desired:
        return decide.clients(category_field, me, peers, api)

    return Gene(
        name="download_clients",
        needs=(
            Need(
                endpoint=decide.ENDPOINT,
                model=DownloadClientData,
                secrets=("api_key_secret_id", "credentials_secret_id"),
            ),
        ),
        decide=(request, clients),
        handlers={DownloadClients: download_clients},
    )
