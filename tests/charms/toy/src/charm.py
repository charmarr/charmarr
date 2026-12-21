#!/usr/bin/env python3
# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""A tiny web server that uses every part of ArrNA."""

import ops

from _toy import RECIPE
from arrna.juju import express


def ping(charm: ops.CharmBase, event: ops.ActionEvent) -> None:
    event.set_results({"result": f"pong from {charm.unit.name}"})


if __name__ == "__main__":
    express(RECIPE, actions={"ping": ping})
