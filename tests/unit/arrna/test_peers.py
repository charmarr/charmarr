# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest
from pydantic import BaseModel

from arrna import Blocked, Need, Peers
from arrna._peers import gather_peers


class Offer(BaseModel):
    port: int
    key_id: str | None = None


NEED = Need(endpoint="e", model=Offer, secrets=("key_id",))


def _peers(*published: tuple[str, str | None]) -> Peers[Offer]:
    peers = gather_peers(NEED, published, lambda _: None)
    assert isinstance(peers, Peers)
    return peers  # type: ignore[return-value]


@pytest.mark.parametrize(
    "text", [None, "", "not json", '{"port": "hunter2"}', '{"port": 1, "key_id": "unreadable"}']
)
def test_app_without_usable_data_is_pending(
    text: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    peers = _peers(("bad", text), ("good", '{"port": 1}'))

    assert [peer.app for peer in peers.ready] == ["good"]
    assert peers.pending
    assert "hunter2" not in caplog.text


def test_no_related_apps_is_known_and_empty() -> None:
    peers = _peers()

    assert peers.ready == ()
    assert not peers.pending


def test_two_relations_with_one_app_are_both_kept() -> None:
    peers = _peers(("app", '{"port": 1}'), ("app", '{"port": 2}'))

    assert [peer.data.port for peer in peers.ready] == [1, 2]


def test_required_endpoint_without_a_relation_blocks() -> None:
    need = NEED.model_copy(update={"required": True})

    assert gather_peers(need, (), lambda _: None) == Blocked(reason="Waiting for e relation")
