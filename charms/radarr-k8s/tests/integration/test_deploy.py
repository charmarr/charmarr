# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Radarr starts and answers with the key the charm made."""

import jubilant

from tests.integration.helpers import API, get


def test_radarr_answers_with_the_charms_api_key(juju: jubilant.Juju) -> None:
    code, body = get(juju, f"{API}/system/status")
    assert code == 200, body
    assert body["appName"] == "Radarr"
