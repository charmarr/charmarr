# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""FlareSolverr starts and answers, with nothing related to it."""

import jubilant

from tests.integration.helpers import FLARESOLVERR, METRICS_URL, URL, get


def test_flaresolverr_is_active(juju: jubilant.Juju) -> None:
    app = juju.status().apps[FLARESOLVERR]
    assert app.is_active, (app.app_status.current, app.app_status.message)


def test_the_health_endpoint_answers(juju: jubilant.Juju) -> None:
    code, body = get(juju, f"{URL}/health")

    assert code == 200, body


def test_the_native_metrics_answer(juju: jubilant.Juju) -> None:
    code, body = get(juju, METRICS_URL)

    assert code == 200, body
