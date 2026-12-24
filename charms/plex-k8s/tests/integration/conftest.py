# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One deployment per test module: Plex and the storage it needs.

Each module gets its own model, so CI runs them side by side. Plex has no claim token
here, so it waits for one.
"""

import jubilant
import pytest

from tests.integration.helpers import (
    CHARM_DIR,
    PLEX,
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
    juju.deploy(str(packed(CHARM_DIR)), app=PLEX, trust=True, resources=resources(CHARM_DIR))
    juju.integrate(f"{PLEX}:media-storage", f"{STORAGE}:media-storage")
    settle(juju)
    return juju
