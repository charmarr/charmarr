# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""SABnzbd starts and answers with the key the charm made."""

import json

import jubilant

from tests.integration.helpers import SABNZBD, get


def test_sabnzbd_is_active_with_storage(juju: jubilant.Juju) -> None:
    assert juju.status().apps[SABNZBD].is_active


def test_the_charm_owns_an_api_key_secret(juju: jubilant.Juju) -> None:
    secrets = json.loads(juju.cli("list-secrets", "--format=json"))

    assert [s for s in secrets.values() if s.get("owner") == SABNZBD and s["label"] == "api-key"]


def test_sabnzbd_answers_with_the_charms_api_key(juju: jubilant.Juju) -> None:
    code, body = get(juju, "version")

    assert code == 200, body
    assert body["version"]
