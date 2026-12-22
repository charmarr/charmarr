# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest
from conftest import APP, MODEL, STORAGE_CLASS, Storage, consumer, published
from ops import testing

# Today's charm does this differently, on purpose. Remove the mark once the new charm passes.
CHANGE = pytest.mark.xfail(strict=True, reason="intended behaviour change, phase 5")


def metrics(storage: Storage) -> dict[str, float]:
    samples = (line.rsplit(" ", 1) for line in storage.served_metrics().splitlines())
    return {name: float(value) for name, value in samples if not name.startswith("#")}


def test_metrics_show_the_claim_the_check_and_the_consumers(storage: Storage) -> None:
    storage.reconcile(storage.state(STORAGE_CLASS, consumer("radarr"), consumer("sonarr")))

    assert (
        metrics(storage).items()
        >= {
            "charmarr_storage_consumers_total": 2,
            'charmarr_storage_pvc_bound{backend="storage-class"}': 1,
            'charmarr_storage_permission_check_ok{backend="storage-class"}': 1,
            'charmarr_storage_pvc_capacity_bytes{backend="storage-class"}': 100 * 1024**3,
            'charmarr_relation_bound{relation="media-storage",role="provides",required="false"}': 1,
        }.items()
    )


# Today's charm writes its metrics before the check runs, and forgets the result
# between hooks, so the metric always says passed.
@CHANGE
def test_metrics_show_a_failed_check(storage: Storage) -> None:
    storage.kube.job_result = "failed"

    storage.reconcile(storage.state(STORAGE_CLASS))

    assert metrics(storage)['charmarr_storage_permission_check_ok{backend="storage-class"}'] == 0


def test_tells_crowsnest_where_its_topology_is(storage: Storage) -> None:
    crowsnest = testing.Relation("crowsnest", remote_app_name="crowsnest")

    state = storage.reconcile(storage.state(STORAGE_CLASS, crowsnest))

    assert published(state, crowsnest) == {
        "topology_url": f"http://{APP}.{MODEL}.svc.cluster.local:9099/metrics",
        "app_name": APP,
        "model_name": MODEL,
    }
