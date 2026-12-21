# Phase 1: findings

Measured on 2026-12-21: ck8s 1.32 with Cilium, one node, Juju 3.6.28, locally packed charms from commit `0120ef8`.

## The short version

- **Both mechanisms work.** ArrNA hooks never need to wait, and pending pod restarts can be detected reliably.
- **Unchanged charm code runs 4 to 12 times faster** when a generic runtime sits underneath it. The runtime belongs in ArrNA, so every charm gets it for free. See [phase 3b](phase-3b-fast-runtime.md).
- **Gluetun does not notice a dead tunnel.** Its own API said "running" for the full 50 seconds we kept it down. Only real traffic tells the truth.

## Speed

`update-status` with nothing changed, median, measured around `./dispatch`:

| Charm | Today | With the runtime | First hook of a new pod |
| --- | --- | --- | --- |
| Does nothing | 138 ms | 11 ms | 140 ms |
| Storage | 912 ms | 101 ms | 535 ms |
| Prowlarr | 1188 ms | 242 ms | 702 ms |
| Gluetun, VPN up | 1058 ms | 228 ms | 661 ms |
| Radarr | 1400 ms | 281 ms | 772 ms |

No charm code was changed for the middle column. It ran on `ops` 2.23, 3.6 and 3.11. Juju adds about 0.2 s per hook on top, which we cannot remove.

### Where Radarr's 1400 ms went

Found with `bpftrace` and `cProfile`:

| Cost | Time | Removed by |
| --- | --- | --- |
| 117 `juju-log` processes, about 110 of them HTTP library debug noise | 340 ms | log level |
| Other hook tool processes | 115 ms | talking to Juju's socket directly |
| Reading the same secrets again (10 reads), loading TLS certificates 6 times | 240 ms | doing each once per hook |
| Starting Python and importing | 410 ms | a warm process that forks per hook |
| Real work | about 280 ms | ArrNA's engine: one pass, one HTTP client, fewer calls |

Radarr also reconciles twice in every `relation-changed` hook: once for Juju's event and once for the library's.

### Other baseline rows

| Case | Today |
| --- | --- |
| Radarr, `update-status`, Recyclarr profiles set | 6350 ms |
| Radarr, `config-changed` while the app is starting | 3960 ms |
| Gluetun, `update-status`, tunnel down | 1076 ms, because the charm does not notice |
| Fresh Radarr with storage and VPN: pod restarts | 1 |
| Fresh Radarr: time until active (single runs) | 58 s today, about 43 s with the runtime |

## Proof 1: waking the charm

| Question | Answer |
| --- | --- |
| Does the notice reach the charm? | Yes. The charm's code starts about 50 ms after the notice with the runtime, 400 ms without. If other hooks are queued, it waits its turn |
| Path and socket in a workload container | `/charm/bin/pebble` with `PEBBLE_SOCKET=/charm/container/pebble.socket` |
| Polling tool in every image? | Yes. Plex, jellyfin and flaresolverr have only `curl`. Seerr and gluetun have only `wget` |
| After a configuration restart? | Yes |
| After the pod is replaced? | Yes |
| After the app **crashes**? | Not with a notifier that fires once and then idles, as the plan proposed. Yes when the test is started together with the app, 3.1 s including the app's start |
| Gluetun with "a public IP exists"? | **No, the condition is wrong.** The IP is cached and stays after the tunnel dies |

**Chosen: a watcher.** It tests a condition every second and sends a notice only when the answer changes, in both directions. On gluetun, testing real traffic: tunnel cut to finished hook 2.9 s, tunnel restored to finished hook 2.0 s. Today neither is noticed.

**Charms without a container** (storage, crowsnest) can wake themselves from their own charm container: `juju-exec <unit> "JUJU_DISPATCH_PATH=hooks/update-status ./dispatch"`. That takes 145 ms including the hook.

Not tested: the watcher on an app that crashes and returns in under one second.

## Proof 2: is a pod restart pending?

The rule in phase 1 is **confirmed**, use it as written.

| Case | Result |
| --- | --- |
| Settled pod, five charms | current |
| Right after a patch | not current within 150 ms, current again once the new pod exists |
| `juju refresh` | not current, then current after 6 s |
| `juju config` | stays current, correctly: Juju does not touch the pod |
| Identical patch sent again | nothing restarts |
| Stuck on false | never seen |

## Would Rust be faster?

Tested on Radarr with storage and no VPN. The same "nothing changed" pass was written in Rust and in lean Python: identical reads from Juju, Pebble, Kubernetes and Radarr, and identical output.

| Version | Every hook | First hook of a new pod |
| --- | --- | --- |
| Today's charm | about 1400 ms | the same |
| Today's charm with the runtime | about 300 ms | about 770 ms |
| Lean Python with the runtime | 106 ms | 422 ms |
| Lean Python with the runtime, parallel reads | 98 ms | not measured |
| Rust | 45 ms | 45 ms |
| Rust, parallel reads | 37 ms | 37 ms |

- Rust needs no warm process: 12 MB while a hook runs, instead of about 50 MB all the time.
- About half of Rust's 45 ms is waiting for Juju to answer.
- Juju adds about 0.2 s per hook to every row, so a hook takes roughly 0.3 s in Python and 0.25 s in Rust.
- Both are best cases: read-only experiments without the engine, validation, writes or the shared charm libraries.

### On slow machines

The charm and Radarr containers were each limited with cgroup `cpu.max` (2 ms and 1 ms per 5 ms). Slowdown is measured with a fixed CPU loop. Times are for a whole `juju-exec`, so Juju's agent is included. Real events cost Juju a little more, in every row.

| Version | Full speed | 4x slower | 8x slower |
| --- | --- | --- | --- |
| Today's charm | 1.48 s | 4.41 s | 11.59 s |
| Lean Python with the runtime | 0.14 s | 0.37 s | 0.90 s |
| Lean Python, first hook of a new pod | 0.47 s | 1.57 s | 4.39 s |
| Rust, any hook | 0.08 s | 0.16 s | 0.33 s |

The Juju controller and Kubernetes ran at full speed, and only one charm was tested at a time.

**Conclusion:** stay with Python. Most of the gain comes from ArrNA's design, not the language. Reconsider only if very slow machines become a main target. The lean Python number is the target to aim for. Sources are in `phase-1-prototype/rust/` at commit `37d5b3d`.

## Pod restarts are the slowest thing left

Replacing a pod took between 1 and 31 seconds just to stop the old one. Two causes:

1. **A Juju bug.** After the `stop` hook, Juju's agent keeps polling the Pebble sockets of containers that are already gone and ignores the shutdown. Worth reporting upstream. Killing the agent was tried and rejected: it did not work every time, and it is not ours to kill.
2. **The VPN sidecar ignores the stop signal**, so Kubernetes waits the full 30 seconds. Starting its script through a shell that handles `TERM` fixed it. Phase 4 includes this.

So the best optimisation is not restarting: all pod changes go into one patch.

## Also found

- The `GluetunTunnelDown` alert keys off the same cached public IP, so it probably misses a tunnel that dies after connecting. The metric itself was not checked.
- The storage charm waits inside its hook, about 6 s, whenever it recreates its permission check Job.
- `juju debug-log` stopped receiving lines from some units for minutes at a time, with today's charms too. Use `kubectl logs <pod> -c charm` when timing matters.

## Limits of these results

- One node, one Juju version. Juju 4 and arm64 were not tried.
- The runtime ran for minutes, not days.
- It keeps one process per charm: 35 to 55 MB each, so roughly 0.6 GB for a full stack.
- It relies on Juju's internal socket protocol. If that changes, calls fall back to the normal commands. The fallback was tested by breaking the client on purpose.

## How it was measured

```bash
juju exec --unit radarr/0 -- "python3 /tmp/bench.py 10 radarr"   # phase-1-prototype/bench.py
bash phase-1-prototype/pod-rule.sh radarr 50                     # prints each change of the pod rule
kubectl exec radarr-0 -c radarr -- sh -c \
  'PEBBLE_SOCKET=/charm/container/pebble.socket /charm/bin/pebble notify charmarr.io/ping'
```

The tunnel was a WireGuard server in its own pod, cut with `ip link set wg0 down`. The prototype was deleted after phase 3b. It is in git at commit `37d5b3d`, in `adr/arrna/phase-1-prototype/`.
