# Phase 5: gluetun and storage

**Suggested model:** Opus 5.5: last chance to change the contract, and storage can lose user data.

**Goal:** port the two charms least like Radarr. If the contract handles all three, it is frozen.

**Needs:** Radarr on ArrNA from phase 4. Use `genes/` and `charms/radarr-k8s` as examples.

## In one minute

Genes are functions over facts. `derive` and `decide` are pure, `observe` reads, handlers write differences through ports. Unknown inputs mean "do not run". `Blocked` means a human must act. A missing effect means "leave alone".

In this phase `arrna/` **may still change**, but each change must keep Radarr's tests green and be noted in the ADR.

## First, for each charm

Rewrite the unit tests to fake only HTTP, Kubernetes and Pebble. Get them green on the old charm and commit before porting.

## Gluetun

| Function | Kind | Notes |
| --- | --- | --- |
| Config validation | derive | returns `VpnConfig` or `Blocked` with today's messages, including override mode |
| WireGuard key | base fact | a **user-supplied** secret from config, not one we own |
| Privileged container | decide, `PodPart` | the engine ends the hook until the new pod runs |
| `iptables` rules file | decide | written before the service starts |
| Service and exporter | decide | environment as today |
| `VpnState` | observe | one request to the public IP endpoint |
| Gateway pod parts | decide | init container and sidecar |
| Publish `vpn-gateway` | decide | `vpn_connected` and external IP |

Details:

- **Down is a known state, not `Unknown`.** `VpnState(connected=False)` must still be published, because clients react to it.
- The retry loop goes away. Today it can sleep about 13 seconds, twice per hook, while the VPN is down. The wake-up event replaces it.
- Status keeps "VPN connected (<ip>)" and "VPN not connected". This needs an optional message on `Desired`.
- Gateway pod parts restart the pod. They must not depend on `VpnState`, or the pod restarts whenever the VPN flaps.
- The Istio address `169.254.7.127/32` leaves the published CIDRs. That changes the client config, so client pods restart once on upgrade. Put it in the release notes.
- `speedtest` stays a plain `ops` action.

## Storage

This charm has no container. It only manages Kubernetes objects.

| Function | Kind | Notes |
| --- | --- | --- |
| Config validation | derive | one of three backends, `Blocked` with today's messages |
| `ExistingClaim` | observe | PVC and PV with their phase |
| Backend change refused | derive | `Blocked` if the PVC belongs to another backend |
| PVC and PV | decide | `KubeObject`, one pure function per backend |
| `PermissionCheck` | observe, plus an effect that starts the Job | running is `Unknown`, failed is `Blocked` |
| Publish `media-storage` | decide | only after the check passed |
| Metrics | decide | same names and values as today |
| `cleanup-on-remove` | teardown | only if the option is on **and** planned units is 0 |

Details:

- **Data loss risk:** never delete or recreate a PVC or PV outside teardown, except the released or drifted PV cases already in `_storage/_hostpath.py` and `_native_nfs.py`. Port those line by line, with their tests.
- A failed permission check **clears** published data. That is an explicit `Absent`.
- With `WaitForFirstConsumer` storage classes, the check Job is what binds the PVC. Do not wait for `Bound` before starting it.
- A failed resize blocks with today's message.
- Nothing wakes the charm when the Job finishes, because it has no Pebble. Find out what happens today. If it is `update-status`, keep that and note it. Do not add a sleep.

## Tests on a plain cluster

These need Kubernetes but no Juju. Run them by hand for now. Phase 7 adds them to the weekly run. Apply our handlers to a plain StatefulSet and check:

- traffic leaves through the VPN address
- the kill switch blocks traffic when the VPN stops, and is removed cleanly
- VXLAN ID and CIDR changes reach the client
- the shared volume is mounted, and unmounted again

These replace the multimeter charm, which phase 8 removes. Keep multimeter's own suites running until then.

## Freeze

Write down in the ADR what changed in `arrna/` and why. From here, `arrna/` changes only with the user's approval.

## Done when

- [ ] Both charms pass their boundary tests, and a second run writes nothing.
- [ ] Both deploy and upgrade on ck8s. Storage keeps its PVC and data.
- [ ] The plain-cluster tests pass, including the kill switch.
- [ ] Old code in both charms is deleted.
- [ ] The contract is marked frozen in the ADR.
