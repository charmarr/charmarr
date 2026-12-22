# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest
from conftest import PVC, STORAGE_CLASS, Storage, consumer, published
from ops import testing

# Today's charm does this differently, on purpose. Remove the mark once the new charm passes.
CHANGE = pytest.mark.xfail(strict=True, reason="intended behaviour change, phase 5")

DENIED = "Storage permission denied for puid=1000 pgid=1000. Check ownership on storage backend."


def test_the_check_writes_to_the_claim_as_the_media_user(storage: Storage) -> None:
    storage.reconcile(storage.state({**STORAGE_CLASS, "puid": 1001, "pgid": 1002}))

    (job,) = storage.kube.jobs()
    pod = job["spec"]["template"]["spec"]
    (container,) = pod["containers"]
    assert container["securityContext"] == {"runAsUser": 1001, "runAsGroup": 1002}
    assert container["volumeMounts"] == [{"name": "test-volume", "mountPath": "/data"}]
    assert pod["volumes"] == [{"name": "test-volume", "persistentVolumeClaim": {"claimName": PVC}}]
    # Block-backed volumes start owned by root, until kubelet applies the fsGroup.
    assert pod["securityContext"] == {"fsGroup": 1002}
    assert pod["restartPolicy"] == "Never"
    assert job["spec"]["backoffLimit"] == 0


def test_a_passed_check_publishes_the_claim(storage: Storage) -> None:
    radarr = consumer()

    state = storage.reconcile(storage.state(STORAGE_CLASS, radarr))

    assert published(state, radarr) == {
        "pvc_name": PVC,
        "mount_path": "/data",
        "puid": 1000,
        "pgid": 1000,
    }
    assert state.unit_status == testing.ActiveStatus()


def test_a_failed_check_blocks_and_takes_the_claim_back(storage: Storage) -> None:
    radarr = consumer()
    state = storage.reconcile(storage.state(STORAGE_CLASS, radarr))
    storage.kube.job_result = "failed"

    storage.kube.later(6 * 60)
    state = storage.reconcile(state)

    assert state.unit_status == testing.BlockedStatus(DENIED)
    assert published(state, radarr) is None


# Today a check still running after 30 seconds of waiting blocks with "Bad storage backend".
@CHANGE
def test_while_the_first_check_runs_nothing_is_published(storage: Storage) -> None:
    radarr = consumer()
    storage.kube.job_result = None

    state = storage.reconcile(storage.state(STORAGE_CLASS, radarr))

    assert state.unit_status == testing.MaintenanceStatus("Checking storage permissions")
    assert published(state, radarr) is None


@CHANGE
def test_the_hook_does_not_wait_for_the_check(storage: Storage) -> None:
    storage.kube.job_result = None

    storage.reconcile(storage.state(STORAGE_CLASS))

    assert storage.clock.slept == 0


def test_the_check_result_arrives_in_a_later_hook(storage: Storage) -> None:
    radarr = consumer()
    storage.kube.job_result = None
    state = storage.reconcile(storage.state(STORAGE_CLASS, radarr))

    storage.kube.finish_jobs("passed")
    state = storage.reconcile(state)

    assert state.unit_status == testing.ActiveStatus()
    assert published(state, radarr) is not None


def test_a_new_user_is_published_only_once_it_can_write(storage: Storage) -> None:
    radarr = consumer()
    state = storage.reconcile(storage.state(STORAGE_CLASS, radarr))
    storage.kube.job_result = None
    config = {**STORAGE_CLASS, "puid": 2000, "pgid": 2000}

    state = storage.reconcile(storage.state(config, radarr))
    data = published(state, radarr)
    assert data is None or data["puid"] == 1000

    storage.kube.finish_jobs("passed")
    state = storage.reconcile(storage.state(config, radarr))
    data = published(state, radarr)
    assert data is not None and data["puid"] == 2000


@CHANGE
def test_the_check_repeats_and_notices_broken_and_repaired_permissions(storage: Storage) -> None:
    radarr = consumer()
    state = storage.reconcile(storage.state(STORAGE_CLASS, radarr))
    storage.kube.job_result = None

    # Healthy, then the backend's owner changes. The next check fails.
    storage.kube.later(6 * 60)
    state = storage.reconcile(state)
    # While it runs, the last result stands: no flicker.
    assert state.unit_status == testing.ActiveStatus()
    assert published(state, radarr) is not None
    storage.kube.finish_jobs("failed")
    state = storage.reconcile(state)
    assert state.unit_status == testing.BlockedStatus(DENIED)
    assert published(state, radarr) is None

    # Repaired, without a config change.
    storage.kube.later(6 * 60)
    state = storage.reconcile(state)
    storage.kube.finish_jobs("passed")
    state = storage.reconcile(state)
    assert state.unit_status == testing.ActiveStatus()
    assert published(state, radarr) is not None
