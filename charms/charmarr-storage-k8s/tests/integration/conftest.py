# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Each test module deploys storage with one backend, beside the probe that mounts it.

The tests in a module run in order on that one deployment. Each module gets its own model,
so CI runs them side by side.
"""

import jubilant
import pytest

from tests.integration.helpers import deploy_probe, ensure_model


@pytest.fixture(scope="module")
def juju(juju: jubilant.Juju) -> jubilant.Juju:
    ensure_model(juju)
    deploy_probe(juju)
    return juju
