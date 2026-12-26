# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The storage genes. The storage charm's own tests cover them through Juju and HTTP."""

import io
import json
import shutil
import urllib.error
import urllib.request
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import certifi
import pytest

from arrna import Absent, Blocked, EffectFailed, Endpoints, Identity, Unknown
from arrna.effects import CommandProbe, KubeObject, Watch
from arrna.ports import PortError
from arrna.testing import App, FakeClock, FakeKube, World
from genes import shared_storage, storage_client
from genes.shared_storage import _job_done, decide, manifests, observe
from genes.shared_storage.effects import FreeVolume, ResizeClaim
from genes.shared_storage.facts import (
    CheckJob,
    CheckJobs,
    ExistingClaim,
    ExistingVolume,
    PermissionCheck,
    StorageSettings,
    Volume,
)
from genes.shared_storage.handlers import free_volume, resize_claim

NOW = datetime(2025, 1, 1, tzinfo=UTC)
ME = Identity(
    app="storage",
    model="media",
    unit="storage/0",
    leader=True,
    planned_units=1,
    service_host="storage.media.svc.cluster.local",
)
NFS = StorageSettings(backend_type="native-nfs", nfs_server="10.0.0.5", nfs_path="/media")
CLASS = StorageSettings(backend_type="storage-class", storage_class="fast")
CLAIM = ExistingClaim(storage_class="", requested="100Gi", phase="Bound")


def job(name: str, *, age: timedelta, result: str | None = "passed", ids: int = 1000) -> CheckJob:
    return CheckJob.model_validate(
        {"name": name, "puid": ids, "pgid": ids, "created": NOW - age, "result": result}
    )


def jobs(*found: CheckJob) -> CheckJobs:
    return CheckJobs(jobs=found, now=NOW)


def test_an_app_mounts_the_claim_once_the_check_passed() -> None:
    storage = App(
        "storage",
        (shared_storage.VOLUME, shared_storage.PERMISSION_CHECK, shared_storage.PROVIDER),
        settings=(NFS,),
    )
    radarr = App("radarr", (storage_client.gene(containers=("radarr",)),), containers=("radarr",))
    world = World(storage, radarr)
    world.relate("radarr:media-storage", "storage:media-storage")
    world.settle()
    assert "media-storage" not in storage.fakes.relations.published

    (check,) = storage.fakes.kube.find("batch/v1", "Job", "test", manifests.CHECK_LABELS)
    finished = storage.fakes.kube.objects["Job", check["metadata"]["name"]]
    finished["metadata"]["creationTimestamp"] = "2025-01-01T00:00:00Z"
    finished["status"] = {"succeeded": 1}
    world.settle()

    pod = radarr.fakes.kube.objects["StatefulSet", "radarr"]["spec"]["template"]["spec"]
    assert pod["volumes"][0]["persistentVolumeClaim"] == {"claimName": manifests.CLAIM}
    assert pod["securityContext"] == {"fsGroup": 1000}
    writes = world.writes
    world.settle()
    assert world.writes == writes


@pytest.mark.parametrize(
    ("settings", "volume", "reason"),
    [
        (StorageSettings(), Volume(), "backend-type not configured"),
        (StorageSettings(backend_type="nfs"), Volume(), "Invalid backend-type: nfs."),
        (CLASS, Volume(claim=CLAIM), "Cannot change backend from 'native-nfs' to"),
        (
            CLASS,
            Volume(claim=CLAIM, pv=ExistingVolume(source="hostPath")),
            "Cannot change backend from 'hostpath'",
        ),
        (StorageSettings(backend_type="native-nfs"), Volume(), "nfs-server not configured"),
    ],
)
def test_backend_blocks(settings: StorageSettings, volume: Volume, reason: str) -> None:
    result = decide.backend(settings, volume)

    assert isinstance(result, Blocked)
    assert result.reason.startswith(reason)


def test_a_claim_on_our_own_volume_is_shared_by_every_node() -> None:
    settings = NFS.model_copy(update={"access_mode": "ReadWriteOnce"})

    result = decide.backend(settings, Volume())

    assert not isinstance(result, Blocked)
    assert result.access_mode == "ReadWriteMany"


def test_a_released_volume_is_freed_and_a_failed_one_blocks() -> None:
    backend = decide.backend(NFS, Volume())
    assert not isinstance(backend, Blocked)

    released = decide.claim(backend, Volume(pv=ExistingVolume(source="nfs", phase="Released")), ME)
    failed = decide.claim(
        backend, Volume(claim=CLAIM, pv=ExistingVolume(source="nfs", phase="Failed")), ME
    )

    assert FreeVolume(name=manifests.VOLUME) in released.effects
    assert failed.status == Blocked(reason="NFS PV failed. Check storage backend")


def test_a_claim_from_a_storage_class_grows_but_is_never_recreated() -> None:
    backend = decide.backend(CLASS.model_copy(update={"size": "1Ti"}), Volume())
    assert not isinstance(backend, Blocked)
    existing = ExistingClaim(storage_class="fast", requested="1024Gi", phase="Lost")

    same = decide.claim(backend, Volume(claim=existing), ME)
    bigger = decide.claim(backend.model_copy(update={"size": "2Ti"}), Volume(claim=existing), ME)

    assert same.effects == ()
    assert same.status == Blocked(reason="PVC lost. Check storage backend")
    assert bigger.effects == (ResizeClaim(name=manifests.CLAIM, namespace="media", size="2Ti"),)


def kube_names(effects: tuple[Any, ...]) -> list[tuple[str, str]]:
    return [
        (
            "absent" if isinstance(e, Absent) else "apply",
            e.effect.key if isinstance(e, Absent) else e.key,
        )
        for e in effects
        if isinstance(e, Absent | KubeObject)
    ]


def test_the_check_keeps_the_last_result_while_the_next_one_runs() -> None:
    backend = decide.backend(NFS, Volume(claim=CLAIM))
    assert not isinstance(backend, Blocked)
    found = jobs(
        job("old", age=timedelta(minutes=20)),
        job("last", age=timedelta(minutes=10)),
        job("next", age=timedelta(seconds=5), result=None),
        job("other-user", age=timedelta(minutes=1), ids=2000),
    )

    wanted = decide.check(backend, Volume(claim=CLAIM), found, NFS, ME)

    assert kube_names(wanted.effects) == [
        ("absent", "Job/media/old"),
        ("absent", "Job/media/other-user"),
    ]
    (watch,) = (e for e in wanted.effects if isinstance(e, Watch))
    assert isinstance(watch.probe, CommandProbe)
    assert watch.probe.command[-2:] == ("media", "next")
    assert decide.permission(found, NFS) == PermissionCheck(passed=True, puid=1000, pgid=1000)


def test_an_old_result_starts_a_new_check_and_a_fresh_one_does_not() -> None:
    backend = decide.backend(NFS, Volume(claim=CLAIM))
    assert not isinstance(backend, Blocked)

    old = decide.check(
        backend, Volume(claim=CLAIM), jobs(job("a", age=timedelta(minutes=5))), NFS, ME
    )
    fresh = decide.check(
        backend, Volume(claim=CLAIM), jobs(job("a", age=timedelta(minutes=1))), NFS, ME
    )
    no_claim = decide.check(backend, Volume(), jobs(), NFS, ME)

    name = manifests.job_name(1000, 1000, NOW)
    assert kube_names(old.effects) == [("apply", f"Job/media/{name}")]
    assert kube_names(fresh.effects) == []
    assert Watch(name="permission-check", probe=CommandProbe(command=("true",))) in fresh.effects
    assert no_claim.effects == ()


def test_results_for_another_user_do_not_count() -> None:
    found = jobs(job("a", age=timedelta(0), ids=2000), job("b", age=timedelta(0), result=None))

    assert decide.permission(found, NFS) == Unknown(reason="Checking storage permissions")


def test_metrics_show_unknown_states() -> None:
    wanted = decide.gauges(
        StorageSettings(), Endpoints(related={}), Unknown(reason="x"), Unknown(reason="x")
    )

    values = {m.name: m.samples[0] for m in wanted.effects}  # type: ignore[union-attr]
    assert values["charmarr_storage_pvc_bound"].value == 0
    assert values["charmarr_storage_permission_check_ok"].value == -1
    assert values["charmarr_storage_permission_check_ok"].labels == {"backend": "unknown"}
    assert "charmarr_storage_pvc_capacity_bytes" not in values


@pytest.mark.parametrize(
    ("cleanup", "planned", "deleted"),
    [(True, 0, 4), (False, 0, 0), (True, 1, 0)],
)
def test_cleanup_only_when_the_app_goes_and_it_was_asked_for(
    cleanup: bool, planned: int, deleted: int
) -> None:
    settings = NFS.model_copy(update={"cleanup_on_remove": cleanup})
    me = ME.model_copy(update={"planned_units": planned})
    volume = Volume(claim=CLAIM, pv=ExistingVolume(source="nfs"))

    wanted = decide.cleanup(
        settings, me, volume, jobs(job("a", age=timedelta(0)), job("b", age=timedelta(0)))
    )

    assert len(wanted.effects) == deleted


def test_observe_reads_claims_volumes_and_jobs() -> None:
    kube = FakeKube()
    kube.apply(manifests.volume(decide.backend(NFS, Volume())))  # type: ignore[arg-type]
    kube.objects["PersistentVolume", manifests.VOLUME]["status"] = {"phase": "Bound"}
    for name, labels in (("good", {manifests.PUID: "1", manifests.PGID: "2"}), ("bad", {})):
        kube.apply(
            {
                "kind": "Job",
                "metadata": {
                    "name": name,
                    "labels": {**manifests.CHECK_LABELS, **labels},
                    "creationTimestamp": "2025-01-01T00:00:00Z",
                },
                "status": {"failed": 1},
            }
        )

    assert observe.volume(ME, kube) == Volume(pv=ExistingVolume(source="nfs", phase="Bound"))
    assert observe.check_jobs(ME, kube, FakeClock()) == jobs(
        job("good", age=timedelta(0), result="failed", ids=1).model_copy(update={"pgid": 2})
    )


def claim_in(kube: FakeKube, size: str) -> None:
    kube.apply(
        {
            "kind": "PersistentVolumeClaim",
            "metadata": {"name": manifests.CLAIM},
            "spec": {"resources": {"requests": {"storage": size}}},
        }
    )


class Refusing(FakeKube):
    def __init__(self, error: PortError) -> None:
        super().__init__()
        self._error = error

    def patch(
        self,
        api_version: str,
        kind: str,
        name: str,
        namespace: str | None,
        patch: Mapping[str, Any],
    ) -> None:
        raise self._error


def test_a_refused_resize_needs_a_human() -> None:
    kube = Refusing(PortError("forbidden"))
    claim_in(kube, "1Gi")
    resize = ResizeClaim(name=manifests.CLAIM, namespace="media", size="2Gi")

    with pytest.raises(EffectFailed, match="PVC resize failed") as error:
        resize_claim(resize, kube)

    assert error.value.needs_human
    assert not resize_claim(resize.model_copy(update={"size": "1024Mi"}), kube)
    assert not resize_claim(resize.model_copy(update={"name": "missing"}), kube)


def test_no_permission_to_resize_says_so() -> None:
    kube = Refusing(PortError("Not allowed to patch", needs_human=True))
    claim_in(kube, "1Gi")

    with pytest.raises(PortError, match="Not allowed"):
        resize_claim(ResizeClaim(name=manifests.CLAIM, namespace="media", size="2Gi"), kube)


def test_only_a_released_volume_is_freed() -> None:
    kube = FakeKube()
    kube.apply({"kind": "PersistentVolume", "metadata": {"name": "pv"}, "spec": {"claimRef": {}}})

    assert not free_volume(FreeVolume(name="pv"), kube)
    kube.objects["PersistentVolume", "pv"]["status"] = {"phase": "Released"}
    assert free_volume(FreeVolume(name="pv"), kube)
    assert "claimRef" not in kube.objects["PersistentVolume", "pv"]["spec"]


@pytest.mark.parametrize(
    ("answer", "done"),
    [
        ({"status": {"succeeded": 1}}, True),
        ({"status": {"failed": 1}}, True),
        ({"status": {"active": 1}}, False),
        (404, True),
        (500, False),
    ],
)
def test_the_probe_succeeds_once_the_job_ended(
    answer: dict[str, Any] | int,
    done: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "token").write_text("token")
    shutil.copy(certifi.where(), tmp_path / "ca.crt")
    monkeypatch.setattr(_job_done, "ACCOUNT", str(tmp_path))
    asked: list[str] = []

    def urlopen(request: urllib.request.Request, **_: Any) -> io.BytesIO:
        asked.append(request.full_url)
        if isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer, "", {}, None)  # type: ignore[arg-type]
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "fd00::1")

    assert _job_done.finished("media", "check") == done
    assert asked == ["https://[fd00::1]:443/apis/batch/v1/namespaces/media/jobs/check"]
