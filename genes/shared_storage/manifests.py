# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The Kubernetes objects, as today's charm creates them."""

from datetime import datetime
from typing import Any

from genes.shared_storage.facts import Backend

CLAIM = "charmarr-shared-media"
VOLUME = "charmarr-shared-media-pv"
MOUNT_PATH = "/data"

PUID = "charmarr.io/puid"
PGID = "charmarr.io/pgid"
# The same value as charmarr-lib's, so Jobs from before the upgrade are found too.
CHECK_LABELS = {"app.kubernetes.io/managed-by": "charmarr-storage"}
_TEST_FILE = f"{MOUNT_PATH}/.charmarr-permission-test"
# Older Jobs are deleted by the charm. This only catches those of a removed app.
_JOB_TTL = 24 * 60 * 60


def claim(backend: Backend, namespace: str) -> dict[str, Any]:
    spec: dict[str, Any] = {
        # An empty class binds only to the volume named below.
        "storageClassName": backend.storage_class,
        "accessModes": [backend.access_mode],
        "resources": {"requests": {"storage": backend.size}},
    }
    if backend.type != "storage-class":
        spec["volumeName"] = VOLUME
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {"name": CLAIM, "namespace": namespace},
        "spec": spec,
    }


def volume(backend: Backend) -> dict[str, Any]:
    source = (
        {"nfs": {"server": backend.nfs_server, "path": backend.nfs_path}}
        if backend.type == "native-nfs"
        else {"hostPath": {"path": backend.hostpath, "type": "Directory"}}
    )
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolume",
        "metadata": {"name": VOLUME},
        "spec": {
            "capacity": {"storage": backend.size},
            "accessModes": [backend.access_mode],
            # Removing the claim never removes the media.
            "persistentVolumeReclaimPolicy": "Retain",
            **source,
        },
    }


def job_name(puid: int, pgid: int, now: datetime) -> str:
    return f"charmarr-permission-check-{puid}-{pgid}-{int(now.timestamp())}"


def check_job(name: str, namespace: str, puid: int, pgid: int) -> dict[str, Any]:
    """Writes and removes a file on the claim as the media user. Fails if it cannot."""
    container = {
        "name": "permission-check",
        "image": "busybox:latest",
        "command": ["sh", "-c", f"touch {_TEST_FILE} && rm {_TEST_FILE}"],
        "securityContext": {"runAsUser": puid, "runAsGroup": pgid},
        "volumeMounts": [{"name": "test-volume", "mountPath": MOUNT_PATH}],
    }
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": name,
            "namespace": namespace,
            "labels": {**CHECK_LABELS, PUID: str(puid), PGID: str(pgid)},
        },
        "spec": {
            "ttlSecondsAfterFinished": _JOB_TTL,
            "backoffLimit": 0,
            "template": {
                "spec": {
                    "restartPolicy": "Never",
                    "containers": [container],
                    "volumes": [
                        {"name": "test-volume", "persistentVolumeClaim": {"claimName": CLAIM}}
                    ],
                    # Block-backed volumes start owned by root, until kubelet applies the fsGroup.
                    "securityContext": {"fsGroup": pgid},
                }
            },
        },
    }


def address(kind: str, name: str, namespace: str | None) -> dict[str, Any]:
    """Enough of an object to delete it."""
    api_version = "batch/v1" if kind == "Job" else "v1"
    metadata = {"name": name, "namespace": namespace} if namespace else {"name": name}
    return {"apiVersion": api_version, "kind": kind, "metadata": metadata}
