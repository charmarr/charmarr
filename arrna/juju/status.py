# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

"""Turns the engine's report into unit status."""

import ops

from arrna.contract import Identity, Report

SCALED = "Scaling not supported - only leader runs workload"
STANDBY = "Standby (non-leader)"


def statuses(report: Report, me: Identity, *, has_workload: bool) -> list[ops.StatusBase]:
    """Return every status that applies. Ops shows the worst, and the first of equals."""
    found: list[ops.StatusBase] = []
    if not me.leader:
        if has_workload and me.planned_units > 1:
            found.append(ops.BlockedStatus(SCALED))
        found.append(ops.WaitingStatus(STANDBY))
    found += [ops.BlockedStatus(reason) for reason in report.blocked]
    found += [ops.WaitingStatus(reason) for reason in report.waiting]
    found += [ops.ActiveStatus(message) for message in report.active if message]
    return found or [ops.ActiveStatus()]
