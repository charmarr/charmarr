# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One deployment per test module: SABnzbd and the storage it needs.

SABnzbd runs with unsafe-mode, as there is no VPN here. The VPN suite sets up its own.
Each module gets its own model, so CI runs them side by side.
"""

import jubilant
import pytest

from tests.integration.helpers import (
    CHARM_DIR,
    SABNZBD,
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
    juju.deploy(
        str(packed(CHARM_DIR)),
        app=SABNZBD,
        trust=True,
        resources=resources(CHARM_DIR),
        config={"unsafe-mode": "true"},
    )
    juju.integrate(f"{SABNZBD}:media-storage", f"{STORAGE}:media-storage")
    settle(juju)
    return juju
