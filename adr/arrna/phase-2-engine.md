# Phase 2: contract and engine

**Suggested model:** Opus 5.5: every later phase depends on these decisions.

**Goal:** build the generic core in `arrna/`, tested without Juju or Kubernetes.

**Needs:** the wake-up and pod-restart answers in `phase-1-findings.md`.

## The idea

- A **fact** is something known, for example the API key.
- A **gene** is a group of functions that turn facts into **effects**: things that should be true, for example "these download clients exist".
- A **handler** makes one effect true.
- The **engine** gathers facts, runs genes, applies effects, and repeats until nothing changes.
- A **recipe** is the tuple of genes that makes up one charm.

## Step 1: test the contract on paper

Done, see [adr-001-contract.md](adr-001-contract.md). It found ten gaps, and this file includes the fixes. `adr/lib/adr-003` is amended: credentials changed in a web UI are now set back, not copied into Juju. Step 2 starts once the user has accepted the ADR.

## Step 2: build it

```text
arrna/
  contract.py    the types below, no behaviour
  engine.py      build a recipe, run the loop, produce a report
  effects.py     common effects
  handlers.py    their handlers
  ports.py       protocols for the outside world
  testing/       fake ports, World
```

**Import rules, checked by a test:** `arrna` never imports `genes`. Outside `arrna/juju/`, nothing imports `ops`, `lightkube` or `httpx`.

### Facts

```python
class Fact(BaseModel): ...        # frozen, and so is every subclass

class UrlBase(Fact):
    path: str                 # "" means root

class Unknown(Fact):
    reason: str               # shown as "waiting" status

class Blocked(Fact):
    reason: str               # shown as "blocked" status, a human must act
```

Functions ask for a fact by its type. They never name the gene that provides it.

Base facts, supplied from outside the engine:

| Fact | Content |
| --- | --- |
| `Identity` | app, model, unit, leader, planned units, service hostname |
| `Containers` | names of the reachable containers |
| `Endpoints` | every declared relation endpoint, with the names of the related apps |
| A `Settings` subclass | charm config, one small model per gene. A field of type `ConfigSecret` holds the content of a user's secret |
| `Peers[Model]` | `ready`: valid peers with their data and secrets. `pending`: true if a related peer has no valid data yet |
| A `CredentialFact` subclass | a secret this charm owns, created by the `create` function below |

No relation means `Peers(ready=(), pending=False)`, which is **known**. Only missing information is `Unknown`.

### Functions in a gene

| Kind | Input | Output | Pure |
| --- | --- | --- | --- |
| `derive` | facts | a fact, `Unknown` or `Blocked` | Yes |
| `observe` | facts and ports | a fact or `Unknown` | No, but read only |
| `decide` | facts | `Desired` or `Blocked` | Yes |
| handler | effect, ports and `Identity` | `True` if it changed something | No |

```python
def decide(key: ApiKey, url: UrlBase, clients: Peers[DownloadClientData], _: ApiReady) -> Desired:
    return Desired.of(
        SyncClients(url_base=url.path, api_key=key.value,
                    clients=clients.ready, prune=not clients.pending)
    )

GENE = Gene(
    name="download-clients",
    needs=(Need(endpoint="download-client", model=DownloadClientData,
                secrets=("api_key_secret_id", "credentials_secret_id")),),
    decide=decide,
    handlers={SyncClients: sync_clients},
)
```

The engine reads the type hints to find the inputs, ports included. **If any input is `Unknown` or `Blocked`, the function does not run** and the reason passes on. So functions contain no "not ready yet" checks.

A function that must run anyway says so in its hint, and gets the value as it is:

```python
def metrics(ends: Endpoints, check: PermissionCheck | Unknown | Blocked) -> Desired: ...
```

`Desired` can also carry a status, for a gene that works but has something to report:

```python
Desired.of(Publish(...), status=Waiting(reason="VPN not connected"))   # or Active(...), Blocked(...)
```

Secret values are always `SecretStr`. Logs and reports never contain the content of a fact.

### Credentials

```python
class ApiKey(CredentialFact):
    api_key: SecretStr        # stored in the Juju secret as "api-key"

def new_key() -> ApiKey: ...                                       # Radarr: random
def app_key(settings: SeerrSettings) -> ApiKey | Unknown: ...      # Seerr: the app's own key first
def mint_key(admin: AdminCredentials, http: Http, previous: Previous[ApiKey]) -> ApiKey: ...   # Jellyfin: made by the app

Credential(label="api-key", fact=ApiKey, create=mint_key)
```

`create` returns the whole fact, because some secrets have two fields (username and password). It runs only when the secret does not exist yet, or when it is rotated. `previous.value` is the old fact, or `None` the first time. If rotation fails, the old value stays in use. If an input is `Unknown`, nothing is created and the credential is `Unknown` too. It may write to the app, unlike `observe`.

Other `Gene` fields: `derive`, `observe`, `offers`, `credentials`, `actions`, `teardown`, `endpoints`, `containers`, `storages`, `every_unit`. Phase 3 uses them.

### Building a recipe

`build(recipe)` fails with a clear message when:

- a needed fact has no provider, or has two
- facts depend on each other in a circle
- two genes handle the same effect type
- two needs use the same data model

### Effects

- Every effect has a `key` and a `phase`: `PUBLISH`, `KUBE`, `FILES`, `SERVICES` or `API`, applied in that order.
- Same key and equal value: merged. Same key and different value: `Conflict`, which fails the hook.
- **A missing effect means "leave alone".** Removal is always explicit, with `Absent(...)` or `prune=True`.
- An effect for an unreachable container is skipped, and its gene shows as waiting.
- Within a phase, effects apply in recipe order, then in the order the gene lists them. If one fails, the same gene's later effects are skipped in this hook.
- **Collected effects** (`PodPart`, `OpenPorts`, `Metrics`) are handed to one handler together. `OpenPorts` and `Metrics` are rebuilt completely each time. `PodPart` keeps the usual rule: removal needs `Absent`.

Common effects:

| Effect | Notes |
| --- | --- |
| `Publish` | relation data. `secrets={"api_key_secret_id": "api-key"}` names a credential, and the adapter fills in the ID and grants access |
| `PodPart` | one volume, mount, container or annotation. All parts are merged into **one** StatefulSet patch |
| `KubeObject` | a whole Kubernetes object |
| `EnsureOwner`, `EnsureUser`, `EnsureDir` | file ownership, user entry, directory |
| `WriteFile` | a file with exactly this content |
| `RunService` | Pebble layer. `restart_on` values are hashed into the environment, so a change restarts the app |
| `OpenPorts` | merged across genes |
| `Metrics` | metric families, merged into one file |
| `ReadyCheck` | a readiness check on its own, for units that do not run the app |
| `Watch` | tests a condition and wakes the charm when the answer changes. Declared here, built in phase 3b |
| `Once(effect, inputs, max_age)` | see below |

**Handlers read first and write only the difference.** They make one attempt with a short timeout. No sleeping and no retrying.

**`Once`** is for work that is expensive to check. It runs when the hash of `inputs` differs from the last **successful** run, or after `max_age`. The hash is stored on the config volume, never the inputs, so a recipe without a container cannot use it. Do not put passwords chosen by people into `inputs`. Use it for nothing else: comparing with "what we applied last time" misses pod restarts and changes made in a web UI.

### The loop

```text
repeat, at most 4 times:
    derive and observe all facts, each at most once
    run decide for every gene whose facts are known
    merge the effects and apply them phase by phase
    stop if nothing was changed
```

- Within a pass, each fact is read once and shared by all genes. Radarr reads the same secrets ten times per hook today.
- A change makes all observed facts stale, so the next pass reads them again.
- **If `KUBE`, `FILES` or `SERVICES` changed something, skip `API` in this pass.** The app may be restarting, and the next pass checks again whether it is ready.
- If the pod is out of date after `KUBE`, stop. The new pod triggers its own event.
- Reaching four passes is an error in the log: two genes are fighting.
- If not leader, only genes with `every_unit=True` run.

### Failures

| Failure | Result |
| --- | --- |
| Handler raises `EffectFailed` (API error, Kubernetes conflict) | logged, gene shows waiting, other genes continue. With `needs_human=True` it shows blocked |
| The same in `KUBE`, `FILES` or `SERVICES` | later phases are skipped in this hook |
| `observe` cannot read | `Unknown` |
| Any other exception | propagates, so Juju retries the hook |

`run()` returns a `Report`: blocked reasons, waiting reasons, failures, and whether anything changed. Status is built only from this. `evaluate()` returns the same report without changing anything, for `collect-status`. `teardown()` applies only the genes' `teardown` functions.

### Ports

`Http`, `Files`, `Exec`, `Services`, `Kube`, `Process` (a local background process). `Relations`, `Secrets`, `Unit`, `Memory` (for `Once`) and `Clock` are used by the engine and the common handlers only. Each is a small protocol with a fake in `arrna/testing`. Fakes count writes.

### World

`World` runs several recipes over fakes and passes what one publishes to its peers, until nothing changes. It does not imitate Juju.

## Tests

- Equal effects merge and different ones conflict, whatever the recipe order (Hypothesis).
- Effects of one gene apply in order, and a failure skips the rest of that gene only.
- An input declared as `Fact | Unknown` runs the function. Without it, the function is skipped.
- A restarted service delays `API` to the next pass.
- `create` runs once, and again on rotation with the previous value.
- No secret value appears in a log line or a report.
- Each recipe error above has a test.
- An `Unknown` input skips the function and surfaces its reason.
- A second run writes nothing.
- `Once` runs again after a failure, a changed input and `max_age`, and otherwise not.
- Two `PodPart` effects cause one patch.
- A two-app `World` settles.

## Done when

- [x] The six paper tests are in the ADR.
- [x] The user has accepted the ADR.
- [x] `arrna/` passes lint, pyright and tests with no Juju or Kubernetes.
- [x] The import rules run with the unit tests and fail on a deliberate violation. The `arrna` job runs them on every PR that touches the engine.
- [x] Nothing in `arrna/` mentions a media app.
