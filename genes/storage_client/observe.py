# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from arrna import Identity
from arrna.ports import Kube
from genes.storage_client.decide import VOLUME
from genes.storage_client.facts import Mounted


def mounted(me: Identity, kube: Kube) -> Mounted:
    found = kube.get("apps/v1", "StatefulSet", me.app, me.model) or {}
    pod = found.get("spec", {}).get("template", {}).get("spec", {})
    containers = (pod.get("containers") or []) + (pod.get("initContainers") or [])
    paths = {
        m["mountPath"]
        for c in containers
        for m in c.get("volumeMounts") or []
        if m.get("name") == VOLUME
    }
    return Mounted(paths=tuple(sorted(paths)))
