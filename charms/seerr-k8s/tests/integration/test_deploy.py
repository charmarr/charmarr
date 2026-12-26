# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Seerr starts, adopts the API key it made, and waits for its setup."""

import json

import jubilant

from tests.integration.helpers import SEERR, URL, get, secret


def test_seerr_waits_for_setup(juju: jubilant.Juju) -> None:
    unit = juju.status().apps[SEERR].units[f"{SEERR}/0"]

    assert unit.workload_status.current == "waiting"
    assert "setup" in unit.workload_status.message.lower()


def test_the_charm_keeps_the_api_key_seerr_made(juju: jubilant.Juju) -> None:
    assert secret(juju, "api-key")["api-key"]


def test_the_status_api_answers(juju: jubilant.Juju) -> None:
    code, body = get(juju, f"{URL}/api/v1/status")

    assert code == 200, body
    assert "version" in json.loads(body)
