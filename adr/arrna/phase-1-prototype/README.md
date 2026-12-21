# Phase 1 prototype

Reference only. Proven on a cluster, not production code, and not imported by anything. Phase 3b rebuilds it properly with tests. Delete this directory when 3b is done.

| File | What it is |
| --- | --- |
| `hooktools.py` | Juju hook tool calls over the agent socket, with fallback to the real commands |
| `warm.py` | Preloads the charm, forks once per hook |
| `client.py` | Tiny program that `dispatch` runs to hand a hook to `warm.py` |
| `watch.sh` | Tests a condition every second, wakes the charm only when the answer changes |
| `pod-rule.sh`, `bench.py` | Measuring tools |

Known gap: when `hooktools.py` falls back after a request was already sent, a write such as `secret-add` could run twice. Phase 3b must fix this.
