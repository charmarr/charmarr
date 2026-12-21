# Phase 4: Radarr

**Suggested model:** Opus 5.5: sets the example all other ports copy. Sonnet 5.5 can do step 1, the test rewrite.

**Goal:** Radarr runs on ArrNA and behaves as it does today, apart from the listed changes. It becomes the example every later port copies, so clarity matters more than speed.

**Needs:** `arrna/` and `arrna/juju/` from phases 2, 3 and 3b.

## In one minute

A gene is a set of functions over facts. `derive` and `decide` are pure, `observe` reads, and handlers write through ports. A function whose input is unknown does not run. Handlers write only differences. A missing effect means "leave alone".

```text
genes/<name>/
  facts.py      models this gene provides
  decide.py     pure functions, no ops, lightkube or httpx
  handlers.py   side effects through ports
  __init__.py   GENE or gene(...)
```

A gene may import another gene's `facts.py`, nothing else of it.

## Step 1: a safety net, before any new code

The 29 unit tests in `charms/radarr-k8s/tests/unit` patch names inside `charm.py`, such as `charm.reconcile_gateway_client`. They cannot judge a rewrite.

1. Rewrite them with `ops.testing` to fake only the outside: HTTP, the Kubernetes client, and Pebble `exec`.
2. Assert results: relation data, files, layers, HTTP calls, Kubernetes patches, status.
3. Get them green on the **old** charm and commit. This is its own PR.

These same tests must then pass on the new charm. Change one only for a behaviour change listed below.

Done: 41 tests in 2.5 s, down from 29 in 31 s, with 89% of `charm.py` covered. Radarr's API and the Kubernetes API are faked at the `httpx` transport, which both charms use, and background processes are recorded, not started. The 3 behaviour changes that need the new charm are marked `xfail(strict=True)`: the last download client removed, a client with unreadable data kept, and Recyclarr once a day. Remove the mark when each passes.

## Step 2: genes

| Gene | Provides or does | Today's code |
| --- | --- | --- |
| `storage_client` | `RunAs` (user and group IDs), PVC volume and mount, `fsGroup` | `reconcile_storage_volume` |
| `ingress` | `UrlBase` from the ingress URL, otherwise `/<app>` | `_get_url_base` |
| `arr_app` | `ApiKey`, `ApiReady`, `config.xml`, owner, user, service, readiness check, ports | `_reconcile_config`, `_build_pebble_layer` |
| `vpn_client` | route containers, ConfigMap, optional kill switch, waiting status while the VPN is down | `reconcile_gateway_client` |
| `download_clients` | clients in the app | `reconcile_download_clients` |
| `root_folder` | directory and root folder, add only | `_reconcile_root_folder` |
| `recyclarr` | profile sync, `sync-trash-profiles` action | `sync_trash_profiles` |
| `media_manager` | publishes URL, key, profiles, root folder, variant | `_publish_media_manager` |
| `indexer_client` | publishes to Prowlarr | `_publish_media_indexer_requirer` |
| `arr_exporter` | scraparr container, metrics, alerts, dashboards, queue gauges | `_build_scraparr_layer`, `_build_queue_gauges` |
| `topology` | relation metrics on every unit, crowsnest data | `CharmarrChargedTopology` |
| `platform` | logging, charm tracing, Velero | constructor of `RadarrCharm` |

Move code out of `charmarr-lib` into these genes. A ported charm does not import `charmarr_lib`. Copy the relation models without the `ops` parts, and keep their fields identical.

Take app differences (name, port, command, API version) as arguments to `gene(...)`. Sonarr must need no new gene code.

Done in its own PR, with Radarr untouched: the 12 genes under `genes/`, with unit tests that run a Radarr-like recipe on ArrNA's fakes. Charmhub libraries are imported only inside an `Offer`'s `create`, so genes do not depend on where a charm keeps its `lib/`; the Radarr suite covers them once the charm switches. Not built yet: the VPN kill switch, which Radarr does not use. The first port that uses it adds it to `vpn_client`.

## Step 3: keep these details

- `config.xml` is edited, not replaced. User settings survive.
- `TMPDIR=/tmp` is set, because the image's default does not exist when bypassing s6.
- The service restarts when the URL base or API key changes: use `restart_on`.
- The container name comes from `charmcraft.yaml`, not from the app name.
- The VPN sidecar runs through a shell that handles `TERM`. Today it ignores the stop signal and holds every pod restart for 30 seconds.
- `chown` only if the owner of `/config` is wrong. Files we write get the right owner directly.
- Recyclarr is `Once(inputs=(profiles, url, key), max_age=1 day)`, so upstream guide updates still arrive.
- Quality profiles are read from the API, so `media_manager` publishes only when `ApiReady` is known.

## Intended behaviour changes

1. Removing the last download client removes it from Radarr. Today it appears to stay, because an empty list returns early. Confirm on the old charm.
2. A peer with invalid data stops pruning, instead of having its client deleted.
3. Istio is gone: the `service-mesh`, `require-cmr-mesh`, `provide-cmr-mesh` and `istio-ingress-route` endpoints, and the `ingress-path` and `ingress-port` options. Update the charm's Terraform module too.
4. Storage and VPN changes cause one pod restart.
5. No waiting in hooks.
6. Status texts and action results use ArrNA's wording, for example "Waiting for container radarr" instead of "Waiting for Pebble", and "Done" from the actions. The Radarr suite's assertions on these texts change with the switch.
7. `rotate-api-key` no longer fails without Pebble: the secret rotates, and `config.xml` follows when the container is back.
8. An invalid `variant` blocks with a reason, instead of silently using `standard`.
9. The exporter starts once Radarr answers, not before.
10. `log-level` is written to `config.xml` and restarts Radarr when it changes. It used to be read by nothing, so Radarr kept its own default, `debug`. A level chosen in Radarr's UI is now overwritten by the option, whose default is `info`.
11. A download client is updated only when Radarr shows something different, or when the charm wrote a different version last time. Radarr shows `********` in place of a stored API key or password, so comparing those fields marked every client as changed. Today's charm has the same fault: it rewrites every client on every hook.

Done in its own PR: `charm.py` is the recipe, `src/_radarr/` and the Istio libraries are gone, and the charm no longer depends on `charmarr-lib`. The Radarr suite passes on it, with the assertions on wording updated as in changes 6 and 7. The integration tests pack through `tools/build.py`, since charmcraft alone leaves out `arrna/` and the genes.

Checked on ck8s with locally packed charms, on 2026-12-22:

- Upgrade from `latest/edge` (revision 34): the same secret and key, and Radarr answers with it. The only change in `config.xml` is `LogLevel`, from `debug` to `info`.
- Fresh deploy with storage and SABnzbd: active in about a minute, the client registered with the app's name as its category, and `config.xml` owned by the storage user.
- Removing the last download client removes it from Radarr.
- scraparr reads Radarr at `http://localhost:7878` with a URL base set, so it needs no URL base.
- `update-status` run in the unit, median of five, after a hook that changed nothing:

| Download clients | Today's charm | New, plain build | New, opt build |
| --- | --- | --- | --- |
| 0 | 1340 ms | 530 ms | 136 ms |
| 1 | 1750 ms | | 172 ms |
| 2 | 1720 ms | | 199 ms |
| 3 | 1850 ms | | 243 ms |

  Before change 11, the opt build took 260, 312 and 352 ms with one to three clients: every hook rewrote every client and ran all four passes. What is left per client, about 35 ms, is Juju answering `secret-get` for that client's secret. The runtime remembers secrets for one hook only, which phase 3b changes next.
- Not checked: the VPN, because this machine has no WireGuard key, and ingress through Traefik. The unit tests cover both, and CI's integration tests cover ingress.

## Step 4: tests with the real image

Add a PR job that starts the Radarr image from `charmcraft.yaml` in a container runtime, without Juju or Kubernetes, and runs the real handlers: write `config.xml`, start, add a client, remove it, rotate the key, run Recyclarr. It runs when the handlers or the image version change. Fakes cannot catch an app changing its API.

## Step 5: CI

Move `_radarr-k8s-ci.yaml` and `_radarr-k8s-publish.yaml` to `@v3`. Every later port does the same for its charm. This PR is the first with an ArrNA charm, so it also adds what that needs:

- Shared workflows, v3: `actions/charm/build` packs through `tools/build.py` if the repo has one.
- `ci.yaml`: a change in `arrna/` or a gene counts as a change of every charm that uses it.

If the PR changes files under `terraform/`, also add the epic to the branches in `terraform.yaml`.

## Done when

- [x] Step 1's tests pass on the new charm.
- [x] A second run writes nothing, asserted with the fakes.
- [ ] The real-image job is green.
- [ ] On ck8s with a locally packed charm: fresh deploy with storage, VPN and a download client goes active, and an upgrade from `latest/edge` keeps the API key and settings.
- [x] Hook times are compared with the phase 1 table. Today 1400 ms, and 281 ms with only the runtime. Target when nothing changed: under 200 ms. Measured: 530 ms plain, 136 ms opt, 243 ms opt with three download clients.
- [x] The old Radarr code is deleted, and `charm.py` is a recipe.
