# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Traefik's per-app ingress. The app serves under the path the ingress gives it."""

from typing import Any

from arrna import Gene, Offer
from genes.ingress.decide import url_base
from genes.ingress.facts import IngressUrl

ENDPOINT = "ingress"


def gene(*, port: int) -> Gene:
    def create(charm: Any) -> Any:
        from charms.traefik_k8s.v2.ingress import (  # pyright: ignore[reportMissingImports]
            IngressPerAppRequirer,
        )

        return IngressPerAppRequirer(charm, relation_name=ENDPOINT, port=port)

    return Gene(
        name="ingress",
        offers=(Offer(endpoint=ENDPOINT, create=create, read=read),),
        derive=url_base,
    )


def read(library: Any) -> IngressUrl:
    return IngressUrl(url=library.url)
