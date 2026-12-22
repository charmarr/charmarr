# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any

import pytest
from conftest import STORAGE_CLASS, Storage
from ops import testing


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({}, "backend-type not configured"),
        (
            {"backend-type": "ceph"},
            "Invalid backend-type: ceph. Use 'storage-class', 'native-nfs', or 'hostpath'",
        ),
        ({"backend-type": "storage-class"}, "storage-class not configured"),
        ({"backend-type": "native-nfs", "nfs-path": "/media"}, "nfs-server not configured"),
        ({"backend-type": "native-nfs", "nfs-server": "10.0.0.5"}, "nfs-path not configured"),
        ({"backend-type": "hostpath"}, "hostpath not configured"),
    ],
)
def test_incomplete_config_blocks_and_creates_nothing(
    storage: Storage, config: dict[str, Any], message: str
) -> None:
    state = storage.reconcile(storage.state(config))

    assert state.unit_status == testing.BlockedStatus(message)
    assert storage.kube.writes == []


def test_other_units_stand_by(storage: Storage) -> None:
    state = storage.reconcile(storage.state(STORAGE_CLASS, leader=False))

    assert state.unit_status == testing.ActiveStatus("Standby (leader manages storage)")
    assert storage.kube.writes == []
