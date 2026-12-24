#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A pod that mounts the shared media storage. Its workload only waits, for tests to look in."""

from arrna import Desired, Gene
from arrna.effects import RunService
from arrna.juju import express
from genes import storage_client


def idle() -> Desired:
    return Desired.of(RunService(container="probe", name="probe", command="tail -f /dev/null"))


RECIPE = (
    Gene(name="probe", containers=("probe",), decide=idle),
    storage_client.gene(containers=("probe",)),
)

if __name__ == "__main__":
    express(RECIPE)
