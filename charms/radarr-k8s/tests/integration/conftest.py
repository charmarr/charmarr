# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One deployment per test module: radarr and the storage it needs.

Each module gets its own model, so CI runs them side by side.
"""

import jubilant
import pytest

from tests.integration.helpers import (
    CHARM_DIR,
    RADARR,
    STORAGE,
    deploy_storage,
    ensure_model,
    packed,
    resources,
    settle,
)


@pytest.fixture(scope="module")
def juju(juju: jubilant.Juju) -> jubilant.Juju:
    ensure_model(juju)
    deploy_storage(juju)
    juju.deploy(str(packed(CHARM_DIR)), app=RADARR, trust=True, resources=resources(CHARM_DIR))
    juju.integrate(f"{RADARR}:media-storage", f"{STORAGE}:media-storage")
    settle(juju)
    return juju
