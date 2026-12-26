# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The media managers related to Prowlarr, connected in it so it pushes its indexers to them.

A new API key makes Prowlarr push every indexer again, because it stores its own key inside each.
"""

from arrna import Action, Desired, Gene, Identity, Need, Peers
from genes.applications import decide
from genes.applications.facts import (
    Applications,
    ApplicationsSettings,
    IndexerRequest,
    SyncIndexers,
)
from genes.applications.handlers import applications, sync_indexers
from genes.arr_app.facts import ArrApi, ArrApiKey
from genes.ingress.facts import UrlBase


def gene(*, port: int, api_key: str) -> Gene:
    """`api_key` is the label of the credential that holds the app's key."""

    # `key` is not read: asking for it waits until the secret exists, so it can be shared.
    def offer(me: Identity, base: UrlBase, key: ArrApiKey) -> Desired:
        return decide.offer(port, api_key, me, base)

    def connect(
        me: Identity, peers: Peers[IndexerRequest], settings: ApplicationsSettings, api: ArrApi
    ) -> Desired:
        return decide.applications(port, me, peers, settings, api)

    return Gene(
        name="applications",
        needs=(
            Need(
                endpoint=decide.ENDPOINT,
                model=IndexerRequest,
                secrets=("api_key_secret_id",),
            ),
        ),
        decide=(offer, connect),
        handlers={Applications: applications, SyncIndexers: sync_indexers},
        actions=(Action(name="sync-indexers", reruns=decide.SYNC),),
    )
