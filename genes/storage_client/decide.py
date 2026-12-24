# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Absent, Blocked, Desired, Peers, Unknown
from arrna.contract import AnyEffect
from arrna.effects import PodPart
from genes.storage_client.facts import MediaStorageData, Mounted, RunAs

VOLUME = "charmarr-shared-data"
UNRELATED = "Waiting for media-storage relation"


def _provider(peers: Peers[MediaStorageData]) -> MediaStorageData | Blocked | Unknown:
    if peers.ready:
        return peers.ready[0].data
    if peers.pending:
        return Unknown(reason="Waiting for media-storage data")
    return Blocked(reason=UNRELATED)


def run_as(peers: Peers[MediaStorageData]) -> RunAs | Blocked | Unknown:
    data = _provider(peers)
    if isinstance(data, Blocked | Unknown):
        return data
    return RunAs(uid=data.puid, gid=data.pgid)


def _unmount(containers: tuple[str, ...], paths: tuple[str, ...]) -> list[AnyEffect]:
    return [
        Absent(effect=PodPart(kind="mount", target=name, name=path))
        for name in containers
        for path in paths
    ]


def mount(containers: tuple[str, ...], peers: Peers[MediaStorageData], now: Mounted) -> Desired:
    """Mount the shared storage, or take it out of the pod once the relation is gone."""
    data = _provider(peers)
    if isinstance(data, Unknown):
        # Related, but its data cannot be read yet: leave the pod as it is.
        return Desired()
    if isinstance(data, Blocked):
        return Desired.of(
            *_unmount(containers, now.paths),
            Absent(effect=PodPart(kind="volume", name=VOLUME)),
            Absent(effect=PodPart(kind="pod-field", name="securityContext")),
            status=data,
        )
    moved = tuple(p for p in now.paths if p != data.mount_path)
    return Desired.of(
        PodPart(
            kind="volume",
            name=VOLUME,
            value={"persistentVolumeClaim": {"claimName": data.pvc_name}},
        ),
        *(
            PodPart(kind="mount", target=name, name=data.mount_path, value={"name": VOLUME})
            for name in containers
        ),
        *_unmount(containers, moved),
        PodPart(kind="pod-field", name="securityContext", value={"fsGroup": data.pgid}),
    )
