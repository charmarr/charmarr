# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from dataclasses import replace
from typing import Any

import pytest
from conftest import HOSTPATH, NATIVE_NFS, STORAGE_CLASS, Storage


@pytest.mark.parametrize("config", [STORAGE_CLASS, NATIVE_NFS, HOSTPATH])
def test_removing_the_app_with_cleanup_deletes_the_storage(
    storage: Storage, config: dict[str, Any]
) -> None:
    state = storage.reconcile(storage.state({**config, "cleanup-on-remove": True}))

    storage.remove(replace(state, planned_units=0))

    assert storage.pvc() is None
    assert storage.pv() is None
    assert storage.kube.jobs() == []


def test_without_cleanup_the_data_stays(storage: Storage) -> None:
    state = storage.reconcile(storage.state({**NATIVE_NFS, "cleanup-on-remove": False}))

    storage.remove(replace(state, planned_units=0))

    assert storage.pvc() is not None
    assert storage.pv() is not None


def test_scaling_down_deletes_nothing(storage: Storage) -> None:
    state = storage.reconcile(storage.state({**NATIVE_NFS, "cleanup-on-remove": True}))

    storage.remove(state)

    assert storage.pvc() is not None
    assert storage.pv() is not None
