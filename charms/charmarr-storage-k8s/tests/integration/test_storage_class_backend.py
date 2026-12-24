# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A storage class backend: a PVC the cluster provisions."""

import jubilant
import pytest

from tests.integration.helpers import (
    OWNER,
    STORAGE,
    check_deleted_on_remove,
    check_kept_on_remove,
    check_published,
    check_standby,
    claim,
    deploy_storage,
    mounts,
    relate,
    settle,
    unrelate,
)

CONFIG = {
    "backend-type": "storage-class",
    "storage-class": "csi-rawfile-default",
    # csi-rawfile-default is ReadWriteOnce only. The charm defaults to ReadWriteMany.
    "access-mode": "ReadWriteOnce",
    "size": "1Gi",
    **OWNER,
}


@pytest.fixture(scope="module", autouse=True)
def storage(juju: jubilant.Juju) -> None:
    deploy_storage(juju, CONFIG)


def test_the_claim_is_made_as_configured(juju: jubilant.Juju) -> None:
    spec = claim(juju)["spec"]
    assert spec["storageClassName"] == CONFIG["storage-class"]
    assert spec["accessModes"] == [CONFIG["access-mode"]]
    assert spec["resources"]["requests"]["storage"] == CONFIG["size"]


def test_a_related_app_mounts_the_bound_claim(juju: jubilant.Juju) -> None:
    relate(juju)
    assert claim(juju)["status"]["phase"] == "Bound"
    check_published(juju)
    assert "/data" in mounts(juju)


def test_a_resize_the_class_cannot_do_blocks_until_undone(juju: jubilant.Juju) -> None:
    juju.config(STORAGE, {"size": "200Gi"})
    settle(juju, lambda s: s.apps[STORAGE].app_status.current == "blocked")
    assert "resize" in juju.status().apps[STORAGE].app_status.message.lower()

    juju.config(STORAGE, {"size": claim(juju)["spec"]["resources"]["requests"]["storage"]})
    settle(juju)


def test_without_the_relation_the_volume_is_unmounted(juju: jubilant.Juju) -> None:
    unrelate(juju)
    assert "/data" not in mounts(juju)
    assert juju.status().apps[STORAGE].app_status.current == "active"


def test_a_second_unit_stands_by(juju: jubilant.Juju) -> None:
    check_standby(juju)


def test_the_claim_outlives_the_charm_unless_asked(juju: jubilant.Juju) -> None:
    check_kept_on_remove(juju, ("pvc",))
    check_deleted_on_remove(juju, CONFIG, ("pvc",))
