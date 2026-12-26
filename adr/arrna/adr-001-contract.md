# ArrNA Contract

**Status:** accepted on 2026-12-21, frozen on 2026-12-24 after phase 5. From here, `arrna/` changes only with the user's approval. Phase 5's changes are listed in [phase-5-gluetun-storage.md](phase-5-gluetun-storage.md#changes-to-arrna).

## Context and Problem Statement

Charmarr's 14 charms carry about 8,900 lines of near-duplicate `charm.py`. Each has its own reconciler that mixes decisions, API calls, waiting and status. The logic can only be tested by faking Juju, and a fix in one charm has to be repeated in the others.

ArrNA replaces them with **genes**: pure functions over facts, whose results are applied by thin handlers. This ADR fixes the contract those genes are written against. It was tested on paper against the six charms that differ most: radarr, prowlarr, jellyfin, seerr, gluetun and storage.

## Decision Drivers

* Logic is testable without Juju, Kubernetes or an app
* Hooks never wait, and write nothing when nothing changed
* Juju is the single source of truth
* Generic: nothing about media apps in the framework
* Simple enough that a port is mostly moving code

## Considered Options

* **Option 1:** keep a reconciler per charm, share more helpers in `charmarr-lib`
* **Option 2:** one base class with hooks to override
* **Option 3:** genes, with facts found by type and effects applied by an engine
* **Option 4:** the same in Rust

## Decision Outcome

**Option 3.** Options 1 and 2 keep decisions and side effects mixed, which is the actual problem. Option 4 saves about 60 ms per hook on modern hardware and costs the shared Juju libraries, see [phase-1-findings.md](phase-1-findings.md).

The contract itself is described in [phase-2-engine.md](phase-2-engine.md).

## The paper test

All six charms fit. Nothing needed an escape hatch other than plain `ops` actions, which were planned.

### Radarr

| Function | Kind | From | Gives |
| --- | --- | --- | --- |
| `run_as` | derive | storage peer | `RunAs` |
| `url_base` | derive | ingress, `Identity` | `UrlBase` |
| `api_key` | credential | nothing | `ApiKey` |
| `app` | decide | `ApiKey`, `UrlBase`, `RunAs`, settings | `ArrConfig`, `EnsureOwner`, `EnsureUser`, `RunService`, `OpenPorts` |
| `api_ready` | observe | `ApiKey`, `UrlBase` | `ApiReady` |
| `quality_profiles`, `queue` | observe | `ApiReady` | `QualityProfiles`, `Queue` |
| `storage`, `vpn` | decide | their peers | `PodPart` or `Absent`, plus a waiting status while the VPN is down |
| `download_clients`, `root_folder`, `recyclarr` | decide | `ApiReady`, peers, settings | `SyncClients`, `RootFolder`, `Once(SyncProfiles)` |
| `media_manager`, `indexer_client` | decide | `ApiKey`, `QualityProfiles` | `Publish` |
| `topology` | decide | `Endpoints`, `Queue` if known | `Metrics` |

### Prowlarr

Radarr's shape, with a fixed `RunAs`. New: `SyncApps`, `FlareProxy` or `Absent(FlareProxy)`, and `Once(ForceIndexerSync, inputs=(key,))`. The forced sync must come after `SyncApps`, and must not count as done if `SyncApps` failed.

### Jellyfin

| Function | Kind | From | Gives |
| --- | --- | --- | --- |
| `wizard` | observe | app reachable | `Wizard(completed)` |
| `admin` | credential | `WizardPending` | `AdminCredentials`, only created if the wizard has not run |
| `api_key` | credential | `AdminCredentials`, app | `ApiKey`, **created by the app**, not by us |
| `setup` | decide | `Wizard`, `AdminCredentials` if known | `CompleteWizard`, or a blocked status if set up by someone else |
| `system_xml` | observe | files | `MetricsEnabled`, which `RunService` lists in `restart_on` |
| `libraries` | decide | `ApiKey`, media manager peers | `Libraries`, add only |
| `media_server` | decide | `AdminCredentials` if known | `Publish` |

### Seerr

| Function | Kind | From | Gives |
| --- | --- | --- | --- |
| `settings` | observe | `settings.json` | `SeerrSettings` |
| `api_key` | credential | `SeerrSettings` | `ApiKey`, first value taken from the app |
| `setup_target` | derive | `SeerrSettings`, media server peer | target, or `Blocked` if set up against another server |
| `initialized` | observe | API | `Initialized`, or `Unknown("Complete setup in web UI")` |
| `bootstrap` | decide | target, credentials | `BootstrapJellyfin` |
| `servers` | observe, decide | `Initialized`, `ServerList`, peers | `SyncServers`, keeping the user's fields |

### Gluetun

| Function | Kind | From | Gives |
| --- | --- | --- | --- |
| `vpn_config` | derive | settings, including a user secret | `VpnConfig` or `Blocked` |
| `cluster_dns` | observe | Kubernetes | `ClusterDns` |
| `pod` | decide | `VpnConfig`, `ClusterDns` | `PodPart` for privileges and gateway, in one patch |
| `app` | decide | `VpnConfig` | `WriteFile`, `RunService` |
| `vpn_state` | observe | a request through the tunnel | `VpnState(connected, ip)`. Down is known |
| `gateway` | decide | `VpnConfig`, `ClusterDns`, `VpnState` | `Publish`, with status "VPN connected (ip)" or "VPN not connected" |

### Storage

| Function | Kind | From | Gives |
| --- | --- | --- | --- |
| `backend` | derive | settings | `Backend` or `Blocked` |
| `volume` | observe | Kubernetes | `Volume(claim, pv)`, where "does not exist" is known |
| `claim` | decide | `Backend`, `Volume` | `KubeObject`, `ResizeClaim`, or a blocked status |
| `permission` | observe | the check Jobs | `PermissionCheck(passed, due)` from the newest **finished** Job for these IDs, or `Unknown` before the first one finishes. `due` is true once that result is 5 minutes old |
| `check` | decide | `Backend`, `Volume`, `PermissionCheck` if known | a new `KubeObject(Job)` if there is no result or it is due, and `Absent(Job)` for older ones |
| `publish` | decide | `PermissionCheck` | `Publish`, or `Absent(Publish)` with a blocked status |
| `metrics` | decide | `Endpoints`, `Volume`, `PermissionCheck` **in any state** | `Metrics` |

## What the paper test changed

| Problem found | Charm | Change |
| --- | --- | --- |
| Metrics must be written even when a fact is missing or blocked | storage, radarr, seerr | An input can be declared as `Fact \| Unknown` or `Fact \| Unknown \| Blocked`. The function then runs and receives that value |
| A gene can work and still have something to report | gluetun, radarr, jellyfin | `Desired` can carry a status |
| Some credentials come from the app, or may only be created in some states | jellyfin, seerr | `Credential` has one `create` function with typed inputs. It replaces `adopt` |
| The WireGuard key is a user's secret, not ours | gluetun | A `Settings` field can be a `ConfigSecret` |
| Metrics need to know which relations exist | all | New base fact `Endpoints` |
| Order matters inside the API phase | prowlarr | Effects apply in recipe order, then in the order the gene lists them. If one fails, that gene's later effects are skipped |
| An app that was just restarted would get API calls | radarr | If `KUBE`, `FILES` or `SERVICES` changed something, `API` waits for the next pass |
| Several genes contribute to one file | all | Some effects are **collected**: `Metrics`, `OpenPorts` and `PodPart` |
| A failed resize needs a human | storage | `EffectFailed` can ask for a blocked status |
| Reading many secrets makes leaks into logs easy | all | Secret values are `SecretStr`. Reports never contain fact values |

Two patterns also came out of it, without contract changes:

- **To restart an app after editing its file, put the file's observed content in `restart_on`.** Restarting from the handler would be lost if the hook died between the edit and the restart.
- **If a result depends on what already exists, observe it and decide.** Keep handlers for comparing and writing.

## Consequences

### Good

* All logic is testable as plain function calls
* Adding a feature means adding a gene, and conflicts between genes fail loudly
* No hook waits, so a slow app no longer blocks Juju's queue

### Bad

* A new concept to learn, and errors are one step further from the code that caused them
* First-time setup takes several short hooks instead of one long one
* Everything depends on a small engine, which must be very well tested

### Behaviour that changes for users

* Credentials changed in a web UI are set back. See the amendment in [lib/adr-003](../lib/adr-003-reconciliation-philosophy.md)
* The storage permission check still repeats about every 5 minutes, but no longer holds up the hook while it runs
* Gluetun reports a dead tunnel, which it does not today

## Considered and left out

* **Holding back the pod patch until all related apps have sent their data.** It could save a second pod restart on first deploy, but one silent peer would stop the charm forever. Measure in phase 4 before reconsidering.
* **Retry inside handlers.** The next event retries.

## Related ADRs

- [lib/adr-003-reconciliation-philosophy.md](../lib/adr-003-reconciliation-philosophy.md): amended for credentials
- [lib/adr-001-shared-arr-code.md](../lib/adr-001-shared-arr-code.md): the code that moves into genes
- [interfaces/adr-002-secret-management.md](../interfaces/adr-002-secret-management.md): secret labels stay the same
