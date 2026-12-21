# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Mounts the shared media storage and runs the workload as the user that owns it."""

from arrna import Desired, Gene, Need
from genes.storage_client import decide
from genes.storage_client.facts import MediaStorageData, RunAs, SharedStorage

ENDPOINT = "media-storage"


def gene(*, containers: tuple[str, ...]) -> Gene:
    def mount(storage: SharedStorage, run: RunAs) -> Desired:
        return decide.mount(containers, storage, run)

    return Gene(
        name="storage_client",
        needs=(Need(endpoint=ENDPOINT, model=MediaStorageData, required=True),),
        derive=(decide.run_as, decide.shared_storage),
        decide=mount,
    )
