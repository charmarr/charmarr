# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Seerr answers at the root of the URL the ingress gives it."""

import os

import jubilant

from tests.integration.helpers import SEERR, get, ingress_url, settle


def test_seerr_answers_through_traefik(juju: jubilant.Juju) -> None:
    juju.deploy(
        "traefik-k8s",
        app="traefik",
        channel=os.environ.get("CHARMARR_TRAEFIK_CHANNEL", "latest/stable"),
        trust=True,
    )
    juju.integrate(f"{SEERR}:ingress", "traefik:ingress")
    settle(juju)

    url = ingress_url(juju, f"{SEERR}/0")
    code, body = get(juju, f"{url}/api/v1/status")
    assert code == 200, body
