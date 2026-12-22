# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from datetime import datetime
from typing import Any

from arrna import Identity
from arrna.ports import Clock, Kube
from genes.shared_storage import manifests
from genes.shared_storage.facts import (
    CheckJob,
    CheckJobs,
    CheckResult,
    ExistingClaim,
    ExistingVolume,
    Volume,
)


def volume(me: Identity, kube: Kube) -> Volume:
    claim = kube.get("v1", "PersistentVolumeClaim", manifests.CLAIM, me.model)
    pv = kube.get("v1", "PersistentVolume", manifests.VOLUME, None)
    return Volume(claim=_claim(claim) if claim else None, pv=_volume(pv) if pv else None)


def _claim(found: dict[str, Any]) -> ExistingClaim:
    spec = found.get("spec") or {}
    return ExistingClaim(
        storage_class=spec.get("storageClassName") or "",
        requested=((spec.get("resources") or {}).get("requests") or {}).get("storage", ""),
        phase=(found.get("status") or {}).get("phase"),
    )


def _volume(found: dict[str, Any]) -> ExistingVolume:
    spec = found.get("spec") or {}
    source = "hostPath" if spec.get("hostPath") else "nfs" if spec.get("nfs") else "other"
    return ExistingVolume(source=source, phase=(found.get("status") or {}).get("phase"))


def check_jobs(me: Identity, kube: Kube, clock: Clock) -> CheckJobs:
    found = kube.find("batch/v1", "Job", me.model, manifests.CHECK_LABELS)
    jobs = (_job(job) for job in found)
    return CheckJobs(jobs=tuple(job for job in jobs if job), now=clock.now())


def _job(found: dict[str, Any]) -> CheckJob | None:
    metadata = found["metadata"]
    labels = metadata.get("labels") or {}
    try:
        puid, pgid = int(labels[manifests.PUID]), int(labels[manifests.PGID])
        created = datetime.fromisoformat(metadata["creationTimestamp"])
    except (KeyError, ValueError):
        return None
    status = found.get("status") or {}
    result: CheckResult | None = (
        "passed" if status.get("succeeded") else "failed" if status.get("failed") else None
    )
    return CheckJob(name=metadata["name"], puid=puid, pgid=pgid, created=created, result=result)
