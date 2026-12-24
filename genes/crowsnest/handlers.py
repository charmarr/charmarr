# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

import sys
from pathlib import Path

from arrna.ports import Process
from genes.crowsnest.effects import ServeGraph

GRAPH_FILE = "graph.json"
_SERVER = Path(__file__).resolve().with_name("_graph_server.py")


def serve_graph(effect: ServeGraph, process: Process) -> bool:
    changed = process.write(GRAPH_FILE, effect.graph)
    command = (sys.executable, str(_SERVER), str(effect.port), process.path(GRAPH_FILE))
    return process.ensure("graph", command) or changed
