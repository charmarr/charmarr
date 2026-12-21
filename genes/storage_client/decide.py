# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Desired, Peers, Unknown
from arrna.effects import PodPart
from genes.storage_client.facts import MediaStorageData, RunAs, SharedStorage

VOLUME = "charmarr-shared-data"


def _provider(peers: Peers[MediaStorageData]) -> MediaStorageData | None:
    return peers.ready[0].data if peers.ready else None


def run_as(peers: Peers[MediaStorageData]) -> RunAs | Unknown:
    data = _provider(peers)
    if data is None:
        return Unknown(reason="Waiting for media-storage data")
    return RunAs(uid=data.puid, gid=data.pgid)


def shared_storage(peers: Peers[MediaStorageData]) -> SharedStorage | Unknown:
    data = _provider(peers)
    if data is None:
        return Unknown(reason="Waiting for media-storage data")
    return SharedStorage(pvc=data.pvc_name, mount_path=data.mount_path)


def mount(containers: tuple[str, ...], storage: SharedStorage, run: RunAs) -> Desired:
    mounts = (
        PodPart(kind="mount", target=name, name=storage.mount_path, value={"name": VOLUME})
        for name in containers
    )
    return Desired.of(
        PodPart(
            kind="volume", name=VOLUME, value={"persistentVolumeClaim": {"claimName": storage.pvc}}
        ),
        *mounts,
        PodPart(kind="pod-field", name="securityContext", value={"fsGroup": run.gid}),
    )
