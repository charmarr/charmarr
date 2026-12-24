# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Sonarr starts and answers with the key the charm made."""

import jubilant

from tests.integration.helpers import API, api_key, get


def test_sonarr_answers_with_the_charms_api_key(juju: jubilant.Juju) -> None:
    code, body = get(juju, f"{API}/system/status")
    assert code == 200, body
    assert body["appName"] == "Sonarr"


def test_the_api_key_secret_exists(juju: jubilant.Juju) -> None:
    assert api_key(juju)
