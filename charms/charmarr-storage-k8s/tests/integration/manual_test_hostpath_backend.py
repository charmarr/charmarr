# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A hostpath backend: a PV for a directory on the node, and a PVC bound to it.

Run by hand on a one-node cluster on this machine, as the directory is made here:
`tox -e integration -- tests/integration/manual_test_hostpath_backend.py`.
"""

from pathlib import Path

import jubilant
import pytest

from tests.integration.helpers import (
    OWNER,
    VOLUME,
    check_deleted_on_remove,
    check_kept_on_remove,
    check_published,
    claim,
    deploy_storage,
    mounts,
    relate,
    volume,
)

CONFIG = {
    "backend-type": "hostpath",
    "hostpath": "/tmp/charmarr-test-media",
    "size": "1Gi",
    **OWNER,
}


@pytest.fixture(scope="module", autouse=True)
def storage(juju: jubilant.Juju) -> None:
    Path(CONFIG["hostpath"]).mkdir(parents=True, exist_ok=True)
    deploy_storage(juju, CONFIG)


def test_the_volume_points_at_the_directory(juju: jubilant.Juju) -> None:
    spec = volume(juju)["spec"]
    assert spec["hostPath"]["path"] == CONFIG["hostpath"]
    assert spec["persistentVolumeReclaimPolicy"] == "Retain"


def test_the_claim_is_bound_to_the_volume(juju: jubilant.Juju) -> None:
    found = claim(juju)
    assert found["spec"]["volumeName"] == VOLUME
    assert "ReadWriteMany" in found["spec"]["accessModes"]
    assert found["status"]["phase"] == "Bound"


def test_a_related_app_mounts_the_directory(juju: jubilant.Juju) -> None:
    relate(juju)
    check_published(juju)
    assert "/data" in mounts(juju)


def test_the_volume_outlives_the_charm_unless_asked(juju: jubilant.Juju) -> None:
    check_kept_on_remove(juju, ("pvc", "pv"))
    check_deleted_on_remove(juju, CONFIG, ("pvc", "pv"))
