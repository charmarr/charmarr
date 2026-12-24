# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""The node's GPU is in Plex's pod only while hardware-transcoding is on."""

import jubilant
import pytest

from tests.integration.helpers import PLEX, volumes

# CI runners lack /dev/dri, so the pod may never settle there.
pytestmark = pytest.mark.xfail(reason="Requires /dev/dri on host", strict=False)


def test_enabling_it_adds_the_gpu_volume(juju: jubilant.Juju) -> None:
    juju.config(PLEX, {"hardware-transcoding": "true"})
    juju.wait(jubilant.all_agents_idle, delay=5, timeout=60 * 5)

    assert "dev-dri" in volumes(juju)


def test_disabling_it_takes_the_gpu_volume_away(juju: jubilant.Juju) -> None:
    juju.config(PLEX, {"hardware-transcoding": "false"})
    juju.wait(jubilant.all_agents_idle, delay=5, timeout=60 * 5)

    assert "dev-dri" not in volumes(juju)
