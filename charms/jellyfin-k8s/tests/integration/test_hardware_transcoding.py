# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The node's GPU is in the pod while `hardware-transcoding` is on."""

import jubilant
import pytest

from tests.integration.helpers import JELLYFIN, pod_volumes

# CI runners lack /dev/dri, so the pod may not run, but its template still changes.
pytestmark = pytest.mark.xfail(reason="Requires /dev/dri on the host", strict=False)


def test_enabling_it_adds_the_gpu_to_the_pod(juju: jubilant.Juju) -> None:
    juju.config(JELLYFIN, {"hardware-transcoding": "true"})

    assert "dev-dri" in pod_volumes(juju, wanted=True)


def test_disabling_it_takes_the_gpu_out_again(juju: jubilant.Juju) -> None:
    juju.config(JELLYFIN, {"hardware-transcoding": "false"})

    assert "dev-dri" not in pod_volumes(juju, wanted=False)
