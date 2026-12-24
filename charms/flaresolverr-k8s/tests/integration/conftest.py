# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One FlareSolverr deployment per test module, in a model of its own."""

import jubilant
import pytest

from tests.integration.helpers import (
    CHARM_DIR,
    FLARESOLVERR,
    ensure_model,
    packed,
    resources,
    settle,
)


@pytest.fixture(scope="module")
def juju(juju: jubilant.Juju) -> jubilant.Juju:
    ensure_model(juju)
    juju.deploy(
        str(packed(CHARM_DIR)), app=FLARESOLVERR, trust=True, resources=resources(CHARM_DIR)
    )
    settle(juju)
    return juju
