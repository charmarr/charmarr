# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest
from conftest import HOSTPATH, NATIVE_NFS, PV, PVC, STORAGE_CLASS, Storage
from ops import testing

# Today's charm does this differently, on purpose. Remove the mark once the new charm passes.
CHANGE = pytest.mark.xfail(strict=True, reason="intended behaviour change, phase 5")


def test_storage_class_creates_the_claim(storage: Storage) -> None:
    config = {**STORAGE_CLASS, "access-mode": "ReadWriteOnce"}

    state = storage.reconcile(storage.state(config))

    claim = storage.pvc()
    assert claim is not None
    assert claim["spec"] == {
        "storageClassName": "fast",
        "accessModes": ["ReadWriteOnce"],
        "resources": {"requests": {"storage": "100Gi"}},
    }
    assert storage.pv() is None
    assert state.unit_status == testing.ActiveStatus()


def test_a_claim_waiting_for_its_first_consumer_is_fine(storage: Storage) -> None:
    storage.kube.pvc_phase = "Pending"

    state = storage.reconcile(storage.state(STORAGE_CLASS))

    assert state.unit_status == testing.ActiveStatus()


def test_a_bigger_size_grows_the_claim(storage: Storage) -> None:
    storage.reconcile(storage.state(STORAGE_CLASS))

    storage.reconcile(storage.state({**STORAGE_CLASS, "size": "200Gi"}))

    claim = storage.pvc()
    assert claim is not None
    assert claim["spec"]["resources"]["requests"]["storage"] == "200Gi"


def test_a_refused_resize_blocks(storage: Storage) -> None:
    storage.reconcile(storage.state(STORAGE_CLASS))
    storage.kube.refuse_resize = True

    state = storage.reconcile(storage.state({**STORAGE_CLASS, "size": "200Gi"}))

    assert state.unit_status == testing.BlockedStatus("PVC resize failed. Check logs for details.")


def test_native_nfs_creates_a_volume_and_a_claim_bound_to_it(storage: Storage) -> None:
    state = storage.reconcile(storage.state(NATIVE_NFS))

    volume = storage.pv()
    claim = storage.pvc()
    assert volume is not None and claim is not None
    assert volume["spec"] == {
        "capacity": {"storage": "100Gi"},
        "accessModes": ["ReadWriteMany"],
        "persistentVolumeReclaimPolicy": "Retain",
        "nfs": {"server": "10.0.0.5", "path": "/media"},
    }
    assert claim["spec"] == {
        "storageClassName": "",
        "accessModes": ["ReadWriteMany"],
        "resources": {"requests": {"storage": "100Gi"}},
        "volumeName": PV,
    }
    assert state.unit_status == testing.ActiveStatus()


def test_hostpath_creates_a_volume_on_the_host(storage: Storage) -> None:
    storage.reconcile(storage.state(HOSTPATH))

    volume = storage.pv()
    assert volume is not None
    assert volume["spec"]["hostPath"] == {"path": "/srv/media", "type": "Directory"}
    assert volume["spec"]["persistentVolumeReclaimPolicy"] == "Retain"


@pytest.mark.parametrize(
    ("config", "change", "field", "value"),
    [
        (NATIVE_NFS, {"nfs-server": "10.0.0.6"}, "nfs", {"server": "10.0.0.6", "path": "/media"}),
        (
            HOSTPATH,
            {"hostpath": "/mnt/media"},
            "hostPath",
            {"path": "/mnt/media", "type": "Directory"},
        ),
        (NATIVE_NFS, {"size": "2Ti"}, "capacity", {"storage": "2Ti"}),
        (HOSTPATH, {"size": "2Ti"}, "capacity", {"storage": "2Ti"}),
    ],
)
def test_a_config_change_updates_the_volume(
    storage: Storage, config: dict[str, str], change: dict[str, str], field: str, value: object
) -> None:
    storage.reconcile(storage.state(config))

    storage.reconcile(storage.state({**config, **change}))

    volume = storage.pv()
    assert volume is not None
    assert volume["spec"][field] == value


# Today's charm applies the volume without `claimRef`, which server-side apply keeps:
# proven on ck8s, the volume stays Released and is rewritten on every hook.
@CHANGE
@pytest.mark.parametrize("config", [NATIVE_NFS, HOSTPATH])
def test_a_released_volume_is_freed_for_the_new_claim(
    storage: Storage, config: dict[str, str]
) -> None:
    storage.reconcile(storage.state(config))
    volume = storage.pv()
    assert volume is not None
    volume["spec"]["claimRef"] = {"name": PVC, "namespace": "media", "uid": "old-claim"}
    storage.kube.set_phase("PersistentVolume", PV, "Released")

    storage.reconcile(storage.state(config))

    volume = storage.pv()
    assert volume is not None
    assert "claimRef" not in volume["spec"]


@pytest.mark.parametrize(("config", "message"), [(NATIVE_NFS, "NFS"), (HOSTPATH, "hostPath")])
def test_a_failed_volume_blocks(storage: Storage, config: dict[str, str], message: str) -> None:
    storage.reconcile(storage.state(config))
    storage.kube.set_phase("PersistentVolume", PV, "Failed")

    state = storage.reconcile(storage.state(config))

    assert state.unit_status == testing.BlockedStatus(
        f"{message} PV failed. Check storage backend"
    )


@pytest.mark.parametrize(
    ("config", "backend"),
    [(STORAGE_CLASS, "storage"), (NATIVE_NFS, "NFS"), (HOSTPATH, "hostPath")],
)
def test_a_lost_claim_blocks(storage: Storage, config: dict[str, str], backend: str) -> None:
    storage.reconcile(storage.state(config))
    storage.kube.set_phase("PersistentVolumeClaim", PVC, "Lost")

    state = storage.reconcile(storage.state(config))

    assert state.unit_status == testing.BlockedStatus(f"PVC lost. Check {backend} backend")


def test_another_backend_is_refused_and_the_claim_kept(storage: Storage) -> None:
    storage.reconcile(storage.state(STORAGE_CLASS))
    claim = storage.pvc()
    writes = len(storage.kube.writes)

    state = storage.reconcile(storage.state(NATIVE_NFS))

    assert state.unit_status == testing.BlockedStatus(
        "Cannot change backend from 'storage-class' to 'native-nfs'. "
        "Redeploy with required backend (WARNING: may cause data loss)."
    )
    assert storage.pvc() == claim
    assert storage.pv() is None
    assert storage.kube.writes[writes:] == []


@pytest.mark.parametrize("config", [STORAGE_CLASS, NATIVE_NFS, HOSTPATH])
def test_a_second_hook_changes_nothing(storage: Storage, config: dict[str, str]) -> None:
    state = storage.reconcile(storage.state(config))
    writes = len(storage.kube.writes)

    storage.run(storage.ctx.on.update_status(), state)

    assert storage.kube.writes[writes:] == []
