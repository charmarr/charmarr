# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Prowlarr starts and answers with the key the charm made."""

import json

import jubilant

from tests.integration.helpers import API, PROWLARR, get


def test_prowlarr_is_active(juju: jubilant.Juju) -> None:
    assert juju.status().apps[PROWLARR].is_active


def test_the_charm_owns_an_api_key_secret(juju: jubilant.Juju) -> None:
    secrets = json.loads(juju.cli("list-secrets", "--format=json"))

    assert [s for s in secrets.values() if s.get("owner") == PROWLARR and s["label"] == "api-key"]


def test_prowlarr_answers_with_the_charms_api_key(juju: jubilant.Juju) -> None:
    code, body = get(juju, f"{API}/system/status")
    assert code == 200, body
    assert body["appName"] == "Prowlarr"
