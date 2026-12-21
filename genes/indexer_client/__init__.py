# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Tells Prowlarr how to reach the app, so it can push indexers to it."""

from pydantic import BaseModel

from arrna import Desired, Gene, Identity
from arrna.effects import Publish
from genes.arr_app.facts import ArrApiKey
from genes.ingress.facts import UrlBase

ENDPOINT = "media-indexer"


class MediaIndexerRequest(BaseModel):
    """Fields as in charmarr-lib."""

    api_url: str
    api_key_secret_id: str
    manager: str
    instance_name: str
    base_path: str | None = None


def gene(*, manager: str, port: int, api_key: str) -> Gene:
    """`api_key` is the label of the credential that holds the app's key."""

    # `key` is not read: asking for it waits until the secret exists, so it can be shared.
    def request(me: Identity, key: ArrApiKey, base: UrlBase) -> Desired:
        values = {
            "api_url": f"http://{me.service_host}:{port}",
            "manager": manager,
            "instance_name": me.app,
            "base_path": base.path,
        }
        publish = Publish(
            endpoint=ENDPOINT,
            model=MediaIndexerRequest,
            values=values,
            secrets={"api_key_secret_id": api_key},
        )
        return Desired.of(publish)

    return Gene(name="indexer_client", decide=request, endpoints=(ENDPOINT,))
