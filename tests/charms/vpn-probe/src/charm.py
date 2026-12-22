#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A pod behind the VPN kill switch. Its workload only waits, for tests to run commands in."""

from arrna import Desired, Gene
from arrna.effects import RunService
from arrna.juju import express
from genes import vpn_client


def idle() -> Desired:
    return Desired.of(RunService(container="probe", name="probe", command="tail -f /dev/null"))


RECIPE = (
    Gene(name="probe", containers=("probe",), decide=idle),
    vpn_client.gene(kill_switch=True),
)

if __name__ == "__main__":
    express(RECIPE)
