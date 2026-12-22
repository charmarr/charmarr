# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import logging

from arrna import EffectFailed
from arrna.ports import Kube, PortError
from genes.shared_storage._quantity import to_bytes
from genes.shared_storage.effects import FreeVolume, ResizeClaim

logger = logging.getLogger(__name__)

RESIZE_FAILED = "PVC resize failed. Check logs for details."


def resize_claim(effect: ResizeClaim, kube: Kube) -> bool:
    claim = kube.get("v1", "PersistentVolumeClaim", effect.name, effect.namespace)
    if claim is None:
        return False
    current = claim["spec"]["resources"]["requests"]["storage"]
    if to_bytes(current) == to_bytes(effect.size):
        return False
    patch = {"spec": {"resources": {"requests": {"storage": effect.size}}}}
    try:
        kube.patch("v1", "PersistentVolumeClaim", effect.name, effect.namespace, patch)
    except PortError as e:
        if e.needs_human:
            raise
        logger.error(
            "Cannot resize PVC %s from %s to %s: %s", effect.name, current, effect.size, e
        )
        raise EffectFailed(RESIZE_FAILED, needs_human=True) from e
    return True


def free_volume(effect: FreeVolume, kube: Kube) -> bool:
    volume = kube.get("v1", "PersistentVolume", effect.name, None)
    if volume is None or (volume.get("status") or {}).get("phase") != "Released":
        return False
    # Server-side apply cannot remove it: the field belongs to Kubernetes' own controller.
    kube.patch("v1", "PersistentVolume", effect.name, None, {"spec": {"claimRef": None}})
    logger.info("Freed the released PV %s for a new claim", effect.name)
    return True
