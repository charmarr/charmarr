# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""One deployment per test module: Seerr alone, waiting for its setup.

Each module gets its own model, so CI runs them side by side.
"""

import jubilant
import pytest

from tests.integration.helpers import CHARM_DIR, SEERR, ensure_model, packed, resources, settle


@pytest.fixture(scope="module")
def juju(juju: jubilant.Juju) -> jubilant.Juju:
    ensure_model(juju)
    juju.deploy(str(packed(CHARM_DIR)), app=SEERR, trust=True, resources=resources(CHARM_DIR))
    settle(juju)
    return juju
