# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Jellyfin answers on the URL the ingress gives it, at its root."""

import os

import jubilant

from tests.integration.helpers import JELLYFIN, get, relation_data, settle


def test_jellyfin_answers_through_traefik(juju: jubilant.Juju) -> None:
    juju.deploy(
        "traefik-k8s",
        app="traefik",
        channel=os.environ.get("CHARMARR_TRAEFIK_CHANNEL", "latest/stable"),
        trust=True,
    )
    juju.integrate(f"{JELLYFIN}:ingress", "traefik:ingress")
    settle(juju)

    url = relation_data(juju, f"{JELLYFIN}/0", "ingress", "ingress")["url"].rstrip("/")
    code, body = get(juju, f"{url}/System/Info/Public")
    assert code == 200, body
