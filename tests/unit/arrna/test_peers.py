# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest
from pydantic import BaseModel

from arrna import Need
from arrna._peers import gather_peers


class Offer(BaseModel):
    port: int
    key_id: str | None = None


NEED = Need(endpoint="e", model=Offer, secrets=("key_id",))


@pytest.mark.parametrize(
    "text", [None, "", "not json", '{"port": "hunter2"}', '{"port": 1, "key_id": "unreadable"}']
)
def test_app_without_usable_data_is_pending(
    text: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    peers = gather_peers(NEED, {"bad": text, "good": '{"port": 1}'}, lambda _: None)

    assert [peer.app for peer in peers.ready] == ["good"]
    assert peers.pending
    assert "hunter2" not in caplog.text


def test_no_related_apps_is_known_and_empty() -> None:
    peers = gather_peers(NEED, {}, lambda _: None)

    assert peers.ready == ()
    assert not peers.pending
