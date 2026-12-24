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

### Gluetun progress

Done in its own PR: the unit tests fake only the Kubernetes API, gluetun's control API, the internet behind the tunnel, and the clock. Pebble is `ops.testing`'s, and `speedtest` runs as a real action against a fake `librespeed-cli`. Green on today's charm. Intended behaviour changes, marked as expected failures until the port:

1. A dead tunnel shows "VPN not connected" and publishes `vpn_connected: false`, even while gluetun still reports its cached public IP.
2. A VPN that is down does not stall the hook. Today it sleeps 26 seconds in retries.
3. Clients get only the cluster CIDRs. Today `169.254.7.127/32` is added for Istio.
4. A settled charm writes nothing to Kubernetes. Today every hook applies the gateway ConfigMap and patches the StatefulSet.

Ported in the next PR, as two genes. `genes/vpn_gateway` is pod-gateway's side: the VXLAN end, DHCP and DNS for the clients, and what they receive. It owns the `vpn-gateway` interface models, so `vpn_client` imports them from there. It needs `GatewayNetwork` and `VpnState` from the VPN app, so another VPN app could use it. `genes/gluetun` is gluetun: config, the key, the privileged container, the service, the exporter, and the tunnel check. All four changes above pass.

Decisions:

- **The tunnel check.** Connected means gluetun's API says `running` **and** a request to `https://1.1.1.1/cdn-cgi/trace` from the charm gets an answer. The charm shares the pod's network, so that request leaves through the tunnel or not at all, and Cloudflare's answer gives the real public IP. Gluetun first, because traffic that is not tunnelled must not count, such as before gluetun runs. Proven on ck8s that gluetun's API alone is not enough: with a dead endpoint, `/v1/vpn/status` says `running`.
- **The wake-up.** A `Watch` in gluetun's container runs `nc -z -w 2 1.1.1.1 443` every second. Gluetun's image has busybox `nc`.
- **`cluster-cidrs` stays required.** It cannot be found reliably: Kubernetes 1.32 has no API for the service range, and Cilium leaves the nodes' pod ranges empty. The charm adds the API server's real address to gluetun's firewall itself, from the `kubernetes` EndpointSlice, as the kill switch does. Clients get only `cluster-cidrs`.
- **`GluetunTunnelDown` uses the charm's check.** A new gauge, `charmarr_vpn_connected`, on the topology port. Gluetun's own metrics keep the cached public IP after a tunnel dies, so the old rule stayed silent.
- The gateway's pod parts need `GatewayNetwork`, so a charm blocked on config leaves its pod alone, as today.
- `speedtest` stays a plain `ops` action, using the same tunnel check.

Wording changes, by the decision to use ArrNA's: "Waiting for container gluetun" instead of "Waiting for Pebble", and "Standby (non-leader)". In override mode, a configured key secret the charm cannot read now blocks, as everywhere else.

Release notes: clients restart once on upgrade, because `169.254.7.127/32` leaves their routes. Gluetun restarts once too, because its firewall setting gains the API server.

Cluster results on ck8s, with a locally packed charm, a dead endpoint (192.0.2.1) and the `vpn-probe` client:

- Upgrade from `latest/edge` (rev 22): the gateway's pod parts and their hash are unchanged, the client gets its routes without the Istio address and waits for the VPN, and the tunnel watch runs. Status "VPN not connected".
- Fresh deploy **without** the API server in `cluster-cidrs`: reaches "VPN not connected". Today's charm cannot install like this on Cilium.
- Gluetun stopped by hand: the watch woke the charm within seconds, it started gluetun again, and the status stayed "VPN not connected".
- A working tunnel is checked by the integration tests in CI, which have the key.

Integration tests in CI:

- **A real tunnel, ours.** Each test module deploys gluetun with the `custom` provider against a WireGuard server in the same model (`tests/integration/wg-server.yaml`). No ProtonVPN, key or secret, so modules run side by side and fork PRs can run them. Before, four suites shared one key, took the server's endpoint from each other, and each VPN dropped every 15 to 20 seconds; Proton is left to the weekly full-stack run. The tunnel uses 100.64.0.0/24: pod-gateway keeps 10.0.0.0/8 and 192.168.0.0/16 off the tunnel.
- **The client is `tests/charms/vpn-probe`**, packed beside gluetun by the shared workflow's `test-charms` input. The released multimeter cannot start behind a gateway on Ubuntu 26.04 (the `dig` crash below). Its state is read with `kubectl`.
- Four modules, one deployment each, about 1 to 1.5 minutes of tests after setup: the VPN connects and the client goes through it; the firewall is in the client and a VPN dropped at the server is reported and leaks nothing; a VXLAN ID and CIDR change reaches the client; without the relation the client is put back.

Found, not changed: pod-gateway's `gateway-init` lets the **gateway pod's own** traffic out on port 443 and to 10.0.0.0/8 and 192.168.0.0/16 (its defaults `VPN_TRAFFIC_PORT` and `VPN_LOCAL_CIDRS`). While gluetun is down, the route falls back to `eth0`, so that traffic, such as the charm's, leaves without the tunnel. **Clients' traffic does not**: pod-gateway forwards only to `tun0`. Proven on ck8s: with gluetun stopped and `tun0` gone, the client got no answer. Already so with charmarr-lib's gateway. Still open: narrowing it risks the kubelet's health checks on the gateway pod.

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
- Within the Kubernetes phase, the pod patch now comes after every other object. A pod restarts at once and may read them: gluetun's gateway restarted with a new VXLAN ID in its hash but read the old ConfigMap, and its clients could then not reach it. Found by gluetun's itest. Radarr's tests stay green.
- ArrNA's fake StatefulSet carries `dnsPolicy: ClusterFirst`, as Kubernetes writes it in.
- A hook that leaves its own pod outdated waits, at most 60 seconds, for Kubernetes to replace the pod. Juju reruns a hook that a restart kills ("hook was terminated"), but when the restart catches the agent between two hooks, it records the next one as failed although it never ran (`runhook.go`: a pending hook is treated as an error). Seen as a rare "hook failed: start" or "leader-elected" on first deploy, caught on ck8s with the log. After the change, 24 of 24 gluetun itest modules on ck8s were clean, each first deploy showing one wait and one terminated hook. Radarr's tests stay green.

## Kill switch

The kill switch moves from Kubernetes network policies into the pod. It fixes [#216](https://github.com/charmarr/charmarr/issues/216): on Cilium the charm could lock itself out of the API server and never recover.

**Before:** charmarr-lib applied a NetworkPolicy, then on Cilium a second CiliumNetworkPolicy to let the API server through. Cilium matches IP ranges only for traffic leaving the cluster, unlike Calico, so the two objects worked differently on each CNI. If the second object was missing, for example after one failed CRD lookup, the first blocked the charm from Kubernetes, and it could never create the second.

**Now:** `vpn_client.gene(kill_switch=True)` writes a firewall script into the gateway ConfigMap, and the init container runs it before pod-gateway's own setup. It sets `iptables` and `ip6tables` rules in the pod's network, which every container in the pod shares:

- Drop everything leaving the pod, set first so nothing gets out while the rules are built.
- Allow loopback, the VXLAN tunnel, and replies to connections from outside, such as the kubelet's health checks from the node.
- Allow the cluster CIDRs the gateway publishes.
- Allow the API server's real address and port, read from the `kubernetes` EndpointSlice. On Cilium the service address is rewritten to it before the pod's firewall sees it, so the service CIDR alone is not enough.
- Reject the rest, so blocked connections fail at once.

What this changes:

- **Same on every CNI**, including ones that do not enforce network policies at all.
- **No lockout:** the charm creates no policy objects.
- **No gap at start-up:** the app starts only after the firewall is up. If the script fails, the pod does not start.
- **No CNI detection** and no permission for network policies.
- **Only the gateway containers can change the rules.** They have `NET_ADMIN`; the app and charm containers do not. A network policy is enforced outside the pod, so it does not depend on that, but this one is our own image.
- **Gateway data is validated.** It goes into shell scripts, so CIDRs, DNS IPs, the gateway name and the VXLAN network must be what they say. Anything else makes the data pending, and nothing changes.
- **Upgrades:** the old policies stay until the running pod has finished the firewall script, then they are deleted. When the gateway is gone, they go with the rest.
- **API server address unknown:** the gene waits, and changes nothing.
- A new API server address changes the script, so the pod restarts.

**Ubuntu 26.04 breaks pod-gateway, kill switch or not.** Its AppArmor 5 has a profile for `/usr/bin/dig` that also applies inside containers, and it forbids `dig` to signal itself. Every `dig` then crashes on exit, and pod-gateway's scripts stop, so no client pod starts. CI's runner image picked this up in December. The gene runs a copy at `/tmp/bin/dig` instead, which no profile matches. It also changes the pod template, so Radarr's pod restarts once on upgrade when related to a gateway. Found with a VM built like the CI runner, where a plain pod with `dig` crashed the same way. Worth reporting to Ubuntu: the profile needs a signal rule for itself.

Not covered:

- **DNS leaks. Fixed.** Pods asked the cluster DNS, which looked up outside names outside the VPN; proven on ck8s with the tunnel down (a random name still got an answer). Clients now use `dnsPolicy: None` with the gateway's DNS server across the tunnel (`<vxlan network>.1`). It sends `*.local` to the cluster DNS (`DNS_LOCAL_SERVER`, set outright, as gluetun rewrites the file pod-gateway guesses it from) and the rest through the VPN. pod-gateway v1.13.0 trusts only the root key retired in October 2026, so its DNSSEC check rejected every outside answer: `GATEWAY_ENABLE_DNSSEC=false`, the resolver behind the VPN validates. Like `gateway_dns_name`, it assumes the cluster domain is `cluster.local`. `VPN_LOCAL_CIDRS` adds the cluster CIDRs to pod-gateway's defaults, so the gateway can reach a cluster DNS outside 10/8 and 192.168/16.
- **Gluetun's own firewall has the same Cilium problem.** It allows only `cluster-cidrs`, so on Cilium gluetun's charm cannot reach the API server unless the operator adds its address, and its `install` hook times out. The client copies `cluster-cidrs` into its kill switch, so that address is then open on every port, not only the API's. Fixed by the gluetun port: it finds the API server itself, as the client gene does.
- **A wrong pod CIDR in `cluster-cidrs` makes gluetun restart forever.** Its firewall then drops the kubelet's health checks, which on Cilium come from an address in the pod range. Found in CI: the runners give pods 10.100.0.0/16, ck8s gives 10.1.0.0/16. The test now finds the ranges from the cluster. Not fixed by the gluetun port: the ranges cannot be found reliably on Kubernetes 1.32 with Cilium, so `cluster-cidrs` stays required.
- **Without the API server in `cluster-cidrs`, a client was cut off from Kubernetes. Fixed.** On Cilium, the client routed the API server's own address into the tunnel; on ck8s the probe sat at "No answer from Kubernetes" even with the VPN up. Gluetun now publishes its `cluster_cidrs` with the API server's address added, the same list its firewall lets out, so every client keeps it off the tunnel. The integration tests no longer put it in the config.
- **A Juju controller outside the cluster** is blocked, as it was before. The charm then stops working, so it fails closed.
- **Calico is not tested on a cluster**, by decision. The rules sit in the pod and do not depend on the CNI. Only the API server address does, and that is the Cilium case ck8s covers.

Tested:

- unit tests in `tests/unit/genes/test_kill_switch.py`;
- the generated script against real `iptables` in the pod-gateway image: it is safe to run twice, blocks the internet over TCP, UDP, ICMP and IPv6, keeps loopback, and fails on bad input;
- on ck8s with `tests/charms/vpn-probe`, 9 checks pass in under 6 minutes. Gluetun there uses the `custom` provider against 192.0.2.1, an address that never answers, so the VPN cannot connect. A real provider must not be used: ProtonVPN completed a handshake with a random key, and the first run's "blocked" check then passed traffic out through the VPN. The test charm has only the kill switch; see its `tests/integration/test_kill_switch.py`.

## Tests on a plain cluster

Planned as tests without Juju, which apply our handlers to a plain StatefulSet. Done instead with two small test charms, each a pod that only waits, with one consumer gene, so the real handlers run as they do in a charm:

- `tests/charms/vpn-probe`, in gluetun's suites: traffic leaves through the VPN, the kill switch blocks traffic when the VPN stops and is removed cleanly, and VXLAN ID and CIDR changes reach the client.
- `tests/charms/storage-probe`, in storage's suites: the shared volume is mounted, and unmounted again. The NFS server those suites need is `tests/integration/nfs-server.yaml`.

Both replace the multimeter in these suites; phase 8 removes it. Its own suites keep running until then.

Found by the storage probe, and fixed: **the shared volume stayed in the pod after the relation was removed.** `storage_client` needed the relation, so without it the gene blocked before it could decide anything, and the volume, its mounts and `fsGroup` stayed. The old charms took them out. Now the gene reads where the pod mounts the volume (`observe.mounted`), and once the relation is gone it removes the volume and those mounts and blocks with the same message as before. A new `mount_path` from the provider also removes the old mount. While the provider's data cannot be read yet, the pod is left alone. Radarr's pod restarts once when the relation is removed.

## Freeze

Frozen on 2026-12-24. What changed in `arrna/` during this phase, and why, is under "Changes to `arrna/`" above. From here, `arrna/` changes only with the user's approval.

## Done when

- [x] Both charms pass their boundary tests, and a second run writes nothing.
- [x] Both deploy and upgrade on ck8s. Storage keeps its PVC and data.
- [x] The plain-cluster tests pass, including the kill switch.
- [x] Old code in both charms is deleted.
- [x] The contract is marked frozen in the ADR.
