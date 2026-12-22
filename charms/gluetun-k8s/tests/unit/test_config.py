# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import pytest
from conftest import CUSTOM, NORDVPN, Charm, environment
from ops import testing


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"vpn-provider": "nordvpn"}, "cluster-cidrs config is required"),
        ({"cluster-cidrs": "10.1.0.0/16"}, "vpn-provider config is required"),
        (NORDVPN | {"vpn-type": "openvpn"}, "OpenVPN is not supported"),
        (
            NORDVPN | {"vpn-provider": "mullvad"},
            "wireguard-addresses is required for provider 'mullvad'",
        ),
        (CUSTOM | {"vpn-endpoint-ip": ""}, "vpn-endpoint-ip is required for custom provider"),
        (
            CUSTOM | {"wireguard-public-key": ""},
            "wireguard-public-key is required for custom provider",
        ),
        (
            NORDVPN | {"wireguard-private-key-secret": None},
            "wireguard-private-key-secret is required",
        ),
        (
            {"cluster-cidrs": "10.1.0.0/16", "custom-overrides": "not-json"},
            "custom-overrides:",
        ),
        ({"custom-overrides": '{"VPN_TYPE": "openvpn"}'}, "cluster-cidrs config is required"),
    ],
)
def test_bad_config_blocks_and_leaves_the_pod_alone(
    charm: Charm, config: dict[str, str], message: str
) -> None:
    state = charm.hook(charm.state(config))

    assert state.unit_status.name == "blocked"
    assert state.unit_status.message.startswith(message)
    assert charm.kube.writes == []


def test_a_secret_without_the_key_blocks(charm: Charm) -> None:
    secret = testing.Secret({"other": "value"})
    state = charm.state(NORDVPN | {"wireguard-private-key-secret": secret.id}, secrets={secret})

    state = charm.deploy(state)

    assert state.unit_status == testing.BlockedStatus("Secret not found or missing private-key")
    assert environment(state) == {}


def test_overrides_skip_validation_and_the_key(charm: Charm) -> None:
    overrides = '{"VPN_SERVICE_PROVIDER": "custom", "VPN_TYPE": "openvpn", "OPENVPN_USER": "me"}'
    config = {
        "cluster-cidrs": "10.1.0.0/16",
        "custom-overrides": overrides,
        "wireguard-private-key-secret": None,
    }

    state = charm.deploy(charm.state(config, secrets=set()))

    assert state.unit_status.name == "active"
    assert (
        environment(state).items()
        >= {
            "VPN_SERVICE_PROVIDER": "custom",
            "VPN_TYPE": "openvpn",
            "OPENVPN_USER": "me",
        }.items()
    )
    assert "WIREGUARD_PRIVATE_KEY" not in environment(state)


def test_overrides_win_over_the_charm(charm: Charm) -> None:
    config = NORDVPN | {"custom-overrides": '{"DOT": "on", "SERVER_COUNTRIES": "Sweden"}'}

    state = charm.deploy(charm.state(config))

    assert (
        environment(state).items()
        >= {
            "VPN_SERVICE_PROVIDER": "nordvpn",
            "WIREGUARD_PRIVATE_KEY": "wg-private-key",
            "DOT": "on",
            "SERVER_COUNTRIES": "Sweden",
        }.items()
    )


def test_a_non_leader_stands_by(charm: Charm) -> None:
    state = charm.hook(charm.state(NORDVPN, leader=False))

    assert state.unit_status.name == "waiting"
    assert "Standby" in state.unit_status.message
    assert environment(state) == {}
    assert charm.kube.writes == []


def test_a_second_unit_blocks_and_the_leader_keeps_running(charm: Charm) -> None:
    follower = charm.hook(charm.state(NORDVPN, leader=False, planned_units=2))
    leader = charm.deploy(charm.state(NORDVPN, planned_units=2))

    assert follower.unit_status == testing.BlockedStatus(
        "Scaling not supported - only leader runs workload"
    )
    assert leader.unit_status.name == "active"
