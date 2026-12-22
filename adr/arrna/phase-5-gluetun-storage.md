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
| `VpnState` | observe | one real request **through the tunnel**, plus the public IP for display. A `Watch` on the same test wakes the charm |
| Gateway pod parts | decide | init container and sidecar |
| Publish `vpn-gateway` | decide | `vpn_connected` and external IP |

Details:

- **Do not trust gluetun's own status.** Its API, health check and public IP all stayed fine for 50 seconds with a dead tunnel (phase 1). This is a behaviour change: a dead tunnel now shows as "VPN not connected" within seconds.
- **Down is a known state, not `Unknown`.** `VpnState(connected=False)` must still be published, because clients react to it.
- Check the `GluetunTunnelDown` alert with a cut tunnel. It relies on the cached public IP. If it stays silent, base it on the charm's own `VpnState`.
- The retry loop goes away. Today it can sleep about 13 seconds, twice per hook, while the VPN is down. The wake-up event replaces it.
- Status keeps "VPN connected (<ip>)" and "VPN not connected". Set it as the status on `Desired`.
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
| `PermissionCheck` | observe, plus an effect that starts the Job | failed is known, `Unknown` only until the first result. See below |
| Publish `media-storage` | decide | only after the check passed |
| Metrics | decide | same names and values as today |
| `cleanup-on-remove` | teardown | only if the option is on **and** planned units is 0 |

Details:

- **Data loss risk:** never delete or recreate a PVC or PV outside teardown, except the released or drifted PV cases already in `_storage/_hostpath.py` and `_native_nfs.py`. Port those line by line, with their tests.
- **The permission check repeats**, as today: when a hook runs and the last result is 5 minutes old, start a new Job. `update-status` makes sure that happens. Permissions can break long after deployment, and this is how the user finds out.
- Give each Job its own name, and keep using the last finished result until the new one is in. Otherwise the status would flicker every 5 minutes. Then delete the older Job. Test: healthy, then broken, then repaired, without any config change.
- Changed user or group IDs need a new result first. Old results do not count.
- A failed permission check **clears** published data. That is an explicit `Absent`, returned together with a blocked status.
- With `WaitForFirstConsumer` storage classes, the check Job is what binds the PVC. Do not wait for `Bound` before starting it.
- A failed resize blocks with today's message.
- Today the charm sleeps about 6 seconds in its hook until the Job finishes. Instead, use the containerless form of `Watch` from phase 3b to wake the charm when the Job ends. Do not add a sleep.

### Storage progress

Done in its own PR: the unit tests fake only the Kubernetes API, with what its controllers do (binding claims, running Jobs, removing finished Jobs after their TTL), and the clock. Green on today's charm. Intended behaviour changes, marked as expected failures until the port:

1. The hook does not wait for the permission check. Today it waits up to 30 seconds, then blocks with "Permission check failed. Bad storage backend" and takes the claim back. Now it shows "Checking storage permissions" until the result is in.
2. The check repeats every 5 minutes and keeps the last result while the new one runs, so broken and repaired permissions show without a config change, and without a flicker.
3. A released volume is really freed. Today's charm applies the volume without `claimRef`, which server-side apply keeps, so it stays `Released` and is rewritten on every hook. Proven on ck8s: a merge patch with `claimRef: null` frees it. This matters after removing and redeploying with `cleanup-on-remove=false`.
4. `charmarr_storage_permission_check_ok` shows a failed check. Today the metrics are written before the check runs, and the result is forgotten between hooks, so it always says passed.

Ported in the next PR, as `genes/shared_storage`: the volume, the permission check, the provider and the metrics are four genes. All four changes above pass. Two more, by the decision to use ArrNA's wording: a non-leader shows "Standby (non-leader)" as waiting, and "Checking storage permissions" is a waiting status instead of maintenance. The Istio endpoints are gone.

How the check works: Kubernetes is the memory, not the charm. Every check Job is labelled with its user and group, and named after them and its start time. The newest finished Job for the configured IDs is the result. A new Job starts when there is none, or when the result is 4.5 minutes old, so each update-status can start one. Older Jobs are deleted once a newer one has finished. A containerless `Watch` runs a small probe while a Job runs, and wakes the charm the moment it ends.

Cluster results on ck8s, with a locally packed charm:

- Upgrade from `latest/edge` (rev 18, storage-class backend, a consumer related): same claim UID, a marker file written before the upgrade is still there, the consumer keeps its data, and the Job of the old charm is used as the last result. The first repeat check replaced it and deleted it.
- Fresh deploy, hostpath backend: active. The Job finished at 13:11:55, and the charm published in the same second, woken by the `Watch`.
- Permissions broken on the host with `chmod 555`, no config change: the next repeat check failed, the charm blocked with "Storage permission denied ...", the consumer's data was cleared, and the older Job was deleted. Repaired with `chmod 775`: the next check passed, the charm went active, the consumer got its data back, and the failed Job was deleted.
- The repeat comes with update-status, so a change shows within 5 to 10 minutes: 8.5 minutes in this run. For quicker checks, lower `update-status-hook-interval`.
- Not changed, but noted: a PV's volume source cannot change in Kubernetes, so a new `nfs-server` or `hostpath` on an existing volume is refused, as it was before. The charm now waits with Kubernetes' reason instead of failing the hook.

### Changes to `arrna/`

- `Kube.find(api_version, kind, namespace, labels)`: lists objects by label. The permission check finds its Jobs with it. Radarr's tests stay green.
- A 403 from Kubernetes means "Deploy with --trust" only when RBAC refused, that is when the message names the user who cannot make the call, or gives no reason. Admission checks answer 403 too: a resize the storage class cannot do came back as "Not allowed to patch", found by the storage itest and reproduced on ck8s. Now the charm blocks with "PVC resize failed" and logs Kubernetes' reason.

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
