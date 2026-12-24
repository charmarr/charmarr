# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""qBittorrent: its login, config, service, categories and exporter.

The app runs only when `EgressAllowed` says so (see `genes.vpn_client`), so it never reaches
the internet outside the VPN unless the operator chose `unsafe-mode`. Provides `QBittorrentApi`
once the app answers.
"""

from arrna import Action, Credential, Gene, Need
from genes import arr_exporter
from genes.download_clients.facts import DownloadClientRequest
from genes.download_clients.offer import ENDPOINT
from genes.qbittorrent import decide
from genes.qbittorrent.effects import QBittorrentConfig, QBittorrentSetup
from genes.qbittorrent.facts import CONTAINER, EXPORTER, EXPORTER_PORT, LOGIN, Login
from genes.qbittorrent.handlers import qbittorrent_config, qbittorrent_setup

GENE = Gene(
    name="qbittorrent",
    needs=(Need(endpoint=ENDPOINT, model=DownloadClientRequest),),
    credentials=(
        Credential(
            label=LOGIN, fact=Login, create=decide.new_login, rotation="credential-rotation"
        ),
    ),
    observe=decide.observe_api,
    decide=(decide.workload, decide.setup, decide.exporter),
    handlers={QBittorrentConfig: qbittorrent_config, QBittorrentSetup: qbittorrent_setup},
    actions=(Action(name="rotate-credentials", rotates=LOGIN),),
    offers=arr_exporter.offers(container=EXPORTER, port=EXPORTER_PORT),
    containers=(CONTAINER, EXPORTER),
    storages=("config",),
)

# On every unit, so Kubernetes sends traffic only to a unit that answers.
READINESS = Gene(name="qbittorrent_readiness", decide=decide.readiness, every_unit=True)
