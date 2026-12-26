# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from urllib.parse import urlsplit

from arrna import Identity
from genes.ingress.facts import IngressUrl, UrlBase


def url_base(ingress: IngressUrl, me: Identity) -> UrlBase:
    """Serve under the ingress path, or under the app's name without an ingress."""
    path = urlsplit(ingress.url).path.rstrip("/") if ingress.url else f"/{me.app}"
    return UrlBase(path=path or None)
