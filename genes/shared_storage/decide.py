# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import sys
from collections.abc import Iterable
from datetime import timedelta
from pathlib import Path

from arrna import Absent, Blocked, Desired, Endpoints, Identity, Unknown
from arrna.contract import AnyEffect
from arrna.effects import CommandProbe, KubeObject, Metrics, MetricSample, Publish, Watch
from genes.shared_storage import manifests
from genes.shared_storage._quantity import to_bytes
from genes.shared_storage.effects import FreeVolume, ResizeClaim
from genes.shared_storage.facts import (
    Backend,
    BackendType,
    CheckJob,
    CheckJobs,
    PermissionCheck,
    StorageSettings,
    Volume,
)
from genes.storage_client.facts import MediaStorageData

ENDPOINT = "media-storage"
BACKENDS: tuple[BackendType, ...] = ("storage-class", "native-nfs", "hostpath")
_REQUIRED = {
    "storage-class": ("storage_class",),
    "native-nfs": ("nfs_server", "nfs_path"),
    "hostpath": ("hostpath",),
}
_LABEL = {"storage-class": "storage", "native-nfs": "NFS", "hostpath": "hostPath"}
# update-status comes every 5 minutes. A little less, so each one repeats the check.
REPEAT_AFTER = timedelta(minutes=4, seconds=30)
CHECKING = "Checking storage permissions"
_PROBE = Path(__file__).resolve().with_name("_job_done.py")


# --- the volume


def backend(settings: StorageSettings, volume: Volume) -> Backend | Blocked:
    wanted = settings.backend_type
    if not wanted:
        return Blocked(reason="backend-type not configured")
    if wanted not in BACKENDS:
        return Blocked(
            reason=f"Invalid backend-type: {wanted}. "
            "Use 'storage-class', 'native-nfs', or 'hostpath'"
        )
    existing = existing_backend(volume)
    if existing and existing != wanted:
        return Blocked(
            reason=f"Cannot change backend from '{existing}' to '{wanted}'. "
            "Redeploy with required backend (WARNING: may cause data loss)."
        )
    for field in _REQUIRED[wanted]:
        if not getattr(settings, field):
            return Blocked(reason=f"{field.replace('_', '-')} not configured")
    return Backend(
        type=wanted,
        size=settings.size,
        # A volume of our own is shared over NFS or the host, so every node can mount it.
        access_mode=settings.access_mode if wanted == "storage-class" else "ReadWriteMany",
        storage_class=settings.storage_class if wanted == "storage-class" else "",
        nfs_server=settings.nfs_server,
        nfs_path=settings.nfs_path,
        hostpath=settings.hostpath,
    )


def existing_backend(volume: Volume) -> BackendType | None:
    if volume.claim is None:
        return None
    if volume.claim.storage_class:
        return "storage-class"
    return "hostpath" if volume.pv and volume.pv.source == "hostPath" else "native-nfs"


def claim(backend: Backend, volume: Volume, me: Identity) -> Desired:
    """Creates what is missing. An existing claim is never recreated, only grown."""
    effects: list[AnyEffect] = []
    problem: Blocked | None = None
    label = _LABEL[backend.type]
    if backend.type != "storage-class":
        effects.append(KubeObject(manifest=manifests.volume(backend)))
        if volume.pv and volume.pv.phase == "Released":
            effects.append(FreeVolume(name=manifests.VOLUME))
        if volume.pv and volume.pv.phase == "Failed":
            problem = Blocked(reason=f"{label} PV failed. Check storage backend")
    if volume.claim is None:
        effects.append(KubeObject(manifest=manifests.claim(backend, me.model)))
    else:
        if volume.claim.phase == "Lost":
            problem = problem or Blocked(reason=f"PVC lost. Check {label} backend")
        # The size of a claim on our own volume means nothing, the export decides.
        grows = to_bytes(volume.claim.requested) != to_bytes(backend.size)
        if backend.type == "storage-class" and grows:
            effects.append(
                ResizeClaim(name=manifests.CLAIM, namespace=me.model, size=backend.size)
            )
    return Desired(effects=tuple(effects), status=problem)


def cleanup(settings: StorageSettings, me: Identity, volume: Volume, jobs: CheckJobs) -> Desired:
    """Only when the whole app goes, never when a unit does, and only if asked to."""
    if not settings.cleanup_on_remove or me.planned_units > 0:
        return Desired()
    effects = [_gone("Job", job.name, me.model) for job in jobs.jobs]
    if volume.claim:
        effects.append(_gone("PersistentVolumeClaim", manifests.CLAIM, me.model))
    if volume.pv:
        effects.append(_gone("PersistentVolume", manifests.VOLUME, None))
    return Desired(effects=tuple(effects))


def _gone(kind: str, name: str, namespace: str | None) -> Absent:
    return Absent(effect=KubeObject(manifest=manifests.address(kind, name, namespace)))


# --- the permission check


def permission(jobs: CheckJobs, settings: StorageSettings) -> PermissionCheck | Unknown:
    """Results for another user or group do not count."""
    done = _newest(j for j in _for(jobs, settings) if j.result)
    if done is None:
        return Unknown(reason=CHECKING)
    return PermissionCheck(passed=done.result == "passed", puid=done.puid, pgid=done.pgid)


def check(
    backend: Backend, volume: Volume, jobs: CheckJobs, settings: StorageSettings, me: Identity
) -> Desired:
    """Starts a Job when there is no result or it is old, and keeps only the newest.

    The last result stands while the next Job runs, so the status does not flicker.
    With WaitForFirstConsumer storage classes, the Job is what binds the claim.
    """
    if volume.claim is None:
        return Desired()
    mine = _for(jobs, settings)
    done = _newest(j for j in mine if j.result)
    running = _newest(j for j in mine if not j.result)
    keep = {job.name for job in (done, running) if job}
    effects: list[AnyEffect] = [
        _gone("Job", job.name, me.model) for job in jobs.jobs if job.name not in keep
    ]
    waiting_for = running.name if running else None
    if running is None and (done is None or jobs.now - done.created >= REPEAT_AFTER):
        waiting_for = manifests.job_name(settings.puid, settings.pgid, jobs.now)
        job = manifests.check_job(waiting_for, me.model, settings.puid, settings.pgid)
        effects.append(KubeObject(manifest=job))
    # Wakes the charm as soon as the Job ends, instead of at the next update-status.
    probe = (
        (sys.executable, "-I", str(_PROBE), me.model, waiting_for) if waiting_for else ("true",)
    )
    effects.append(Watch(name="permission-check", probe=CommandProbe(command=probe)))
    return Desired(effects=tuple(effects))


def _for(jobs: CheckJobs, settings: StorageSettings) -> list[CheckJob]:
    return [j for j in jobs.jobs if (j.puid, j.pgid) == (settings.puid, settings.pgid)]


def _newest(jobs: Iterable[CheckJob]) -> CheckJob | None:
    return max(jobs, key=lambda job: job.created, default=None)


# --- what consumers and Prometheus see


def publish(backend: Backend, check: PermissionCheck) -> Desired:
    """Consumers get the claim only once its user can write to it, and lose it when not."""
    if not check.passed:
        return Desired.of(
            Absent(effect=Publish(endpoint=ENDPOINT, model=MediaStorageData)),
            status=Blocked(
                reason=f"Storage permission denied for puid={check.puid} pgid={check.pgid}. "
                "Check ownership on storage backend."
            ),
        )
    values = {
        "pvc_name": manifests.CLAIM,
        "mount_path": manifests.MOUNT_PATH,
        "puid": check.puid,
        "pgid": check.pgid,
    }
    return Desired.of(Publish(endpoint=ENDPOINT, model=MediaStorageData, values=values))


def gauges(
    settings: StorageSettings,
    endpoints: Endpoints,
    volume: Volume | Unknown | Blocked,
    check: PermissionCheck | Unknown | Blocked,
) -> Desired:
    """The same metrics as before ArrNA. Written in every state, unknown ones included."""
    labels = {"backend": settings.backend_type or "unknown"}
    existing = volume.claim if isinstance(volume, Volume) else None
    permission = (1 if check.passed else 0) if isinstance(check, PermissionCheck) else -1
    families = [
        Metrics(
            name="charmarr_storage_consumers_total",
            help="Number of consumers currently bound via media-storage",
            samples=(MetricSample(value=len(endpoints.related.get(ENDPOINT, ()))),),
        ),
        Metrics(
            name="charmarr_storage_pvc_bound",
            help="Is the shared media PVC currently bound (1) or not (0)",
            samples=(
                MetricSample(
                    value=1 if existing and existing.phase == "Bound" else 0, labels=labels
                ),
            ),
        ),
        Metrics(
            name="charmarr_storage_permission_check_ok",
            help="Last permission check result: 1 passed, 0 failed, -1 pending. "
            "Failures usually indicate UID/GID mismatch against the backing volume.",
            samples=(MetricSample(value=permission, labels=labels),),
        ),
    ]
    capacity = to_bytes(existing.requested) if existing else None
    if capacity is not None:
        families.append(
            Metrics(
                name="charmarr_storage_pvc_capacity_bytes",
                help="Requested PVC capacity in bytes (spec.resources.requests.storage). "
                "Used bytes is a kubelet metric and not surfaced here.",
                samples=(MetricSample(value=capacity, labels=labels),),
            )
        )
    return Desired(effects=tuple(families))
