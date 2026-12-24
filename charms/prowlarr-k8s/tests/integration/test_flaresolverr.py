# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A related FlareSolverr is an indexer proxy in Prowlarr, and leaves with the relation."""

import os

import jubilant

from tests.integration.helpers import API, PROWLARR, get, settle


def proxies(juju: jubilant.Juju) -> list[dict]:
    code, found = get(juju, f"{API}/indexerProxy")
    assert code == 200, found
    return [p for p in found if p["implementation"] == "FlareSolverr"]


def test_a_related_flaresolverr_is_a_proxy(juju: jubilant.Juju) -> None:
    juju.deploy(
        "flaresolverr-k8s",
        app="flaresolverr",
        channel=os.environ.get("CHARMARR_FLARESOLVERR_CHANNEL", "latest/edge"),
        trust=True,
    )
    settle(juju)
    juju.integrate(f"{PROWLARR}:flaresolverr", "flaresolverr:flaresolverr")
    settle(juju)

    assert proxies(juju)


def test_the_proxy_goes_with_the_relation(juju: jubilant.Juju) -> None:
    juju.cli("remove-relation", f"{PROWLARR}:flaresolverr", "flaresolverr:flaresolverr")
    settle(juju)

    assert not proxies(juju)
