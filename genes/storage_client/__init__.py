# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Mounts the shared media storage and runs the workload as the user that owns it.

Without the relation, the storage is taken out of the pod again.
"""

from arrna import Desired, Gene, Need, Peers
from genes.storage_client import decide, observe
from genes.storage_client.facts import MediaStorageData, Mounted

ENDPOINT = "media-storage"


def gene(*, containers: tuple[str, ...]) -> Gene:
    def mount(peers: Peers[MediaStorageData], now: Mounted) -> Desired:
        return decide.mount(containers, peers, now)

    return Gene(
        name="storage_client",
        needs=(Need(endpoint=ENDPOINT, model=MediaStorageData),),
        observe=observe.mounted,
        derive=decide.run_as,
        decide=mount,
    )
