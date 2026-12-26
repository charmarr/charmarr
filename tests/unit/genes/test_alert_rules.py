# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Prometheus scopes every rule a charm ships to that charm's own series, so a rule must read only them."""

import re
from pathlib import Path

import pytest
import yaml

CHARMS = Path(__file__).parents[3] / "charms"
RULE_FILES = sorted(CHARMS.glob("*/src/prometheus_alert_rules*/*.rules.yaml"))
# The charmarr_* series that only some charms emit.
EMITTED_BY = {
    "charmarr_unsafe_mode_enabled": {"qbittorrent-k8s", "sabnzbd-k8s"},
    "charmarr_vpn_connected": {"gluetun-k8s"},
    "charmarr_storage_": {"charmarr-storage-k8s"},
}


def exprs(path: Path) -> list[str]:
    return [
        rule["expr"]
        for group in yaml.safe_load(path.read_text())["groups"]
        for rule in group["rules"]
    ]


def charm(path: Path) -> str:
    return path.relative_to(CHARMS).parts[0]


@pytest.mark.parametrize("path", RULE_FILES, ids=lambda p: str(p.relative_to(CHARMS)))
def test_rules_read_only_the_series_of_their_own_charm(path: Path) -> None:
    for expr in exprs(path):
        assert not re.search(r"\b(job|service)=", expr), expr
        assert set(re.findall(r'juju_charm=~?"([^"]+)"', expr)) <= {charm(path)}, expr
        for series, charms in EMITTED_BY.items():
            if series in expr:
                assert charm(path) in charms, expr


def test_crowsnest_ships_no_rules() -> None:
    # Its rules would match only crowsnest's own series, and it emits none worth alerting on.
    assert not list(CHARMS.glob("charmarr-crowsnest-k8s/src/prometheus_alert_rules*/*"))


@pytest.mark.parametrize("path", RULE_FILES, ids=lambda p: str(p.relative_to(CHARMS)))
def test_the_extended_rules_include_the_normal_ones(path: Path) -> None:
    extended = path.parent.with_name("prometheus_alert_rules_extended")
    if path.parent.name == "prometheus_alert_rules" and extended.is_dir():
        assert (extended / path.name).read_text() == path.read_text()
