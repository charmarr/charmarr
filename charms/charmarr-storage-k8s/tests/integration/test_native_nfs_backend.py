# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A native NFS backend: a PV for an NFS share, and a PVC bound to it.

The NFS server runs in the model, from `nfs-server.yaml`. Mounting NFS needs the host's NFS
client.
"""

import shutil

import jubilant
import pytest

from tests.integration.helpers import (
    OWNER,
    STORAGE,
    VOLUME,
    check_deleted_on_remove,
    check_kept_on_remove,
    check_published,
    check_standby,
    claim,
    deploy_storage,
    mounts,
    relate,
    start_nfs_server,
    unrelate,
    volume,
)


@pytest.fixture(scope="module")
def config(juju: jubilant.Juju) -> dict[str, str]:
    if not shutil.which("mount.nfs"):
        pytest.skip("the host has no NFS client (nfs-common)")
    server = start_nfs_server(juju)
    return {
        "backend-type": "native-nfs",
        "nfs-server": server,
        "nfs-path": "/",
        "size": "1Gi",
        **OWNER,
    }


@pytest.fixture(scope="module", autouse=True)
def storage(juju: jubilant.Juju, config: dict[str, str]) -> None:
    deploy_storage(juju, config)


def test_the_volume_points_at_the_share(juju: jubilant.Juju, config: dict[str, str]) -> None:
    spec = volume(juju)["spec"]
    assert spec["nfs"] == {"server": config["nfs-server"], "path": "/"}
    assert spec["persistentVolumeReclaimPolicy"] == "Retain"


def test_the_claim_is_bound_to_the_volume(juju: jubilant.Juju) -> None:
    found = claim(juju)
    assert found["spec"]["volumeName"] == VOLUME
    assert "ReadWriteMany" in found["spec"]["accessModes"]
    assert found["status"]["phase"] == "Bound"


def test_a_related_app_mounts_the_share(juju: jubilant.Juju) -> None:
    relate(juju)
    check_published(juju)
    assert "/data" in mounts(juju)


def test_without_the_relation_the_share_is_unmounted(juju: jubilant.Juju) -> None:
    unrelate(juju)
    assert "/data" not in mounts(juju)
    assert juju.status().apps[STORAGE].app_status.current == "active"


def test_a_second_unit_stands_by(juju: jubilant.Juju) -> None:
    check_standby(juju)


def test_the_volume_outlives_the_charm_unless_asked(
    juju: jubilant.Juju, config: dict[str, str]
) -> None:
    check_kept_on_remove(juju, ("pvc", "pv"))
    check_deleted_on_remove(juju, config, ("pvc", "pv"))
