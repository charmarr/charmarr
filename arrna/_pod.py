# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna.contract import Identity
from arrna.ports import Kube

STATEFUL_SET = ("apps/v1", "StatefulSet")


def pod_is_current(kube: Kube, me: Identity) -> bool:
    """Whether the running pod matches the StatefulSet. Proven in phase 1."""
    workload = kube.get(*STATEFUL_SET, me.app, me.model)
    pod = kube.get("v1", "Pod", me.unit.replace("/", "-"), me.model)
    if workload is None or pod is None:
        return False
    status = workload.get("status", {})
    seen = status.get("observedGeneration", 0) >= workload["metadata"].get("generation", 0)
    revision = pod["metadata"].get("labels", {}).get("controller-revision-hash")
    return seen and revision is not None and revision == status.get("updateRevision")
