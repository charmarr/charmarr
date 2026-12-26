# ArrNA

ArrNA (meant to be pronounced as R-N-A and stands for ArrNA is not Not an Acronym) builds Juju charms from small pure functions. A charm is a **recipe**, a list of **genes**. Each gene is one feature, such as "run the app", "mount the shared storage" or "route traffic through the VPN". On every hook, ArrNA asks every gene what it wants, compares that with what is there, and changes only the difference.

The rules ArrNA is built on are in [`adr/arrna/adr-001-contract.md`](../adr/arrna/adr-001-contract.md). This page is for writing charms with it.

## Why ArrNA?

A charm says **what** should be true, and ArrNA works out **how**, the same way for every charm. Plain `ops` charms, like the first Charmarr charms, hand-code that in each charm's event handlers.

| | Plain ops charms | ArrNA |
| --- | --- | --- |
| What a charm holds | event handlers, each doing part of the work | a list of genes, with a little config |
| Radarr's `src/` | 913 lines | 116 lines |
| Storage's `src/` | 946 lines | 54 lines |
| Shared features | a library, plus code repeated in each charm | genes, reused as they are |
| What a hook does | depends on which event fired | the same loop on every event |
| Writes | often rewrites what is already there | reads first, writes only the difference |
| Tests | mock `ops` and the Kubernetes client, check calls | fake only the outside world, check the result |
| Dependencies | ops, lightkube, charmarr-lib | pydantic, plus ops and httpx for Juju |

The code did not vanish: it moved into `genes/` and `arrna/`. The gain is that it is written once. Sonarr is a recipe much like Radarr's, not another 900 lines.

What that buys:

- **Fewer event bugs.** Every event runs the same loop over the current state. There is no "only on config-changed" logic to get wrong, and no state carried between hooks.
- **Safe by default.** Anything unknown is left alone, and something is removed only when a gene asks for it. Missing or invalid relation data cannot make a charm tear things down.
- **Fix once, fixed everywhere.** A fix in a gene or a port reaches every charm that uses it, with no library release. Ubuntu 26.04's broken `dig` was fixed in `vpn_client` for every VPN client at once.
- **Tests that catch real bugs.** Decisions are pure functions, so tests are quick and check what the charm leaves behind. A second run writing nothing proves the charm does not churn.
- **Speed in one place.** The fast runtime and other speed work live in the framework, so every charm gets them unchanged.
- **Readable charms.** `charm.py` reads like a description of the app.
- **Not tied to Juju.** Juju lives in one adapter, `arrna/juju/`, and genes never see it. The same recipes could one day run, or be rendered, elsewhere.

What it costs:

- **It is our own framework.** We maintain it, and newcomers learn facts, genes and effects instead of plain ops, which every Juju developer knows. This page is meant to shorten that.
- **Debugging goes through the engine.** When something is wrong, look for the fact that is unknown or the effect that failed, not for a handler. Status reasons point there.
- **Third-party charm libraries need wrapping** with `Offer`, such as the Prometheus and Grafana ones.
- **The contract is a bet.** Once frozen, a mistake in it is expensive to change.

For a family of similar charms that share most features, it pays off. Also, its a fun, crazier way to write charms. For a one-off charm, plain ops is probably simpler.

## The idea in one picture

```mermaid
flowchart LR
    event([Any Juju event]) --> base
    subgraph read [Read]
        base[Base facts<br/>identity, config, relations, secrets]
        observe[observe<br/>reads the world through ports]
    end
    subgraph think [Think: pure functions]
        derive[derive<br/>facts from facts]
        decide[decide<br/>what should be true]
    end
    subgraph act [Act]
        handlers[handlers<br/>read, then write the difference]
    end
    base --> derive
    observe --> derive
    derive --> decide
    base --> decide
    decide -- effects --> handlers
    handlers -- ports --> world[(Kubernetes, Pebble,<br/>files, HTTP, relations)]
    world -.-> observe
```

- **Facts** are what is known: the unit's identity, a config option, a related app's data, whether the app answers.
- **Effects** are what should be true: "this file has this content", "this service runs", "this relation has this data".
- **Ports** are the only way to touch the world. Only `observe` functions and handlers get them, so everything else is pure and easy to test.
- Juju is the only source of truth. Every event runs the same loop, so the charm never tracks what happened before.

## Genes

A gene is a `Gene(...)` with up to four kinds of functions. ArrNA wires them together by their **type hints**: a function that returns a fact provides it, and a function that takes a fact as a parameter needs it.

```mermaid
flowchart TB
    subgraph gene [One gene]
        direction LR
        o["observe(kube: Kube) -> Volume"]
        d1["derive(settings: StorageSettings) -> Backend | Blocked"]
        d2["decide(backend: Backend, volume: Volume) -> Desired"]
        t["teardown(me: Identity) -> Desired"]
    end
    o -- Volume --> d2
    d1 -- Backend --> d2
    d2 -- effects --> e[(engine)]
    t -. only when the app is removed .-> e
```

| Kind | May use ports | Returns | Use it to |
| --- | --- | --- | --- |
| `derive` | no | a fact, `Unknown` or `Blocked` | turn facts into other facts, such as validating config |
| `observe` | yes | a fact, `Unknown` or `Blocked` | read the world: ask the app's API, find Kubernetes objects |
| `decide` | no | `Desired` | say what should be true |
| `teardown` | no | `Desired` | say what to remove when the app is removed |

Facts flow between genes too. A fact one gene derives can be used by any other gene in the recipe. Each fact type has exactly one provider.

### Unknown and Blocked

```mermaid
flowchart LR
    f{Fact} -->|known| run[Functions that need it run]
    f -->|Unknown| wait[They do not run.<br/>Unit shows Waiting with the reason]
    f -->|Blocked| human[They do not run.<br/>Unit shows Blocked: a human must act]
```

- **`Unknown`** means "not known yet", such as an app that is still starting. Its effects stay as they are. Nothing is removed because something is unknown.
- **`Blocked`** means a human must act, such as invalid config.
- A function that can handle a missing fact asks for `Fact | Unknown`.
- A missing effect means "leave it alone". To remove something, ask for it with `Absent(effect=...)`.

## The loop

```mermaid
sequenceDiagram
    participant J as Juju
    participant E as Engine
    participant G as Genes
    participant H as Handlers
    J->>E: any event
    loop up to 4 passes, until nothing changes
        E->>G: base facts, observed and derived facts
        G-->>E: Desired(effects, status)
        E->>E: merge effects, find conflicts
        E->>H: PUBLISH, then KUBE, FILES, SERVICES, API
        H-->>E: changed or not
    end
    E-->>J: unit status from all reasons
```

- Effects run in **phases**: `PUBLISH` (relation data, ports, metrics), `KUBE` (objects, pod parts), `FILES`, `SERVICES` (Pebble), `API` (the app's own API).
- A failure in `KUBE`, `FILES` or `SERVICES` stops the pass, because later phases depend on them. A failure in `PUBLISH` or `API` does not.
- If anything changed, the loop runs again, so facts that depend on the change are read fresh. It stops after 4 passes: by then two genes are fighting.
- A change to the charm's own pod (`PodPart`) restarts it. The rest waits for the new pod.
- Two genes asking for different things under the same key is a `Conflict`, reported as a failure.
- Genes run only on the leader, unless `every_unit=True`.
- Status comes from every `Blocked`, `Unknown` and `Desired.status`. Juju shows the worst.

## Effects

| Effect | Phase | Should be true |
| --- | --- | --- |
| `Publish(endpoint, model, values, secrets)` | PUBLISH | relation data, as JSON under `config` |
| `OpenPorts(ports)` | PUBLISH | the unit's open ports |
| `Metrics(name, help, samples)` | PUBLISH | one metric family on the charm's metrics endpoint |
| `KubeObject(manifest)` | KUBE | a Kubernetes object, applied server-side |
| `PodPart(kind, name, value)` | KUBE | a volume, mount, container, init container or annotation in the charm's pod |
| `EnsureUser`, `EnsureDir`, `EnsureOwner` | FILES | users, folders and ownership in a container |
| `WriteFile(container, path, content)` | FILES | a file with exactly this content |
| `RunService(container, name, command)` | SERVICES | a Pebble service running with this definition |
| `ReadyCheck(container, name, url)` | SERVICES | Kubernetes sends traffic only while the URL answers |
| `Watch(name, probe)` | SERVICES | the charm wakes up when the probe's answer changes |
| `Absent(effect)` | as `effect` | the thing does not exist |
| `Once(name, effect, inputs, max_age)` | as `effect` | the effect ran since `inputs` last changed, or within `max_age` |

A gene can bring its own effect: subclass `Effect`, set its `phase`, and add a handler in `Gene(handlers=...)`. A handler reads first, writes only the difference, and returns whether it changed anything.

## Ports

| Port | For |
| --- | --- |
| `Kube` | `get`, `find` by labels, `apply`, `patch`, `delete` |
| `Http` | requests to the app or anything else |
| `Files`, `Exec`, `Services` | a workload container, through Pebble |
| `Relations`, `Secrets`, `Unit` | Juju's side |
| `Process` | background processes in the charm container |
| `Memory`, `Clock` | what `Once` remembers, and the time |

An observe function asks for ports by type, as in `def volume(me: Identity, kube: Kube) -> Volume`. A `PortError` there makes the fact `Unknown`, or `Blocked` if it needs a human, such as a missing `--trust`.

## Juju's side

```mermaid
flowchart LR
    subgraph juju [What Juju provides]
        cfg[config options]
        rel[relation data]
        sec[user secrets]
        own[secrets the charm owns]
        act[actions]
    end
    cfg -->|"class MySettings(Settings)"| s[Settings fact]
    rel -->|"Need(endpoint, model)"| p["Peers[model] fact"]
    sec -->|"ConfigSecret field"| s
    own -->|"Credential(label, fact, create)"| c[CredentialFact]
    act -->|"Action(name, rotates | reruns)"| loop[the loop, with a rotation or rerun]
```

- **Config:** subclass `Settings` with one field per option. `api_key_rotation` reads the option `api-key-rotation`. Invalid values make the gene `Blocked` with a readable message.
- **Reading a relation:** `Need(endpoint="media-storage", model=MediaStorageData)` gives the fact `Peers[MediaStorageData]`. Its `ready` holds apps with valid data. `pending` is true while one has none yet, so nothing is torn down by mistake.
- **Writing a relation:** `Publish(...)`. The JSON layout is the same as charmarr-lib's, so ported and unported charms work together.
- **Secrets the charm owns**, such as an API key: `Credential(label, fact, create, rotation)`. ArrNA creates and stores the secret, and rotates it on schedule or with an `Action(rotates=...)`.
- **Third-party charm libraries**, such as `MetricsEndpointProvider`: `Offer(endpoint, create)`.
- **Other actions:** pass plain `ops` handlers to `express(..., actions=...)`.

## Writing a charm

```mermaid
flowchart LR
    a[Pick genes<br/>from genes/] --> b[Write the missing<br/>gene functions]
    b --> c[List them in<br/>RECIPE in charm.py]
    c --> d[Declare endpoints, options,<br/>containers in charmcraft.yaml]
    d --> e[Unit tests<br/>on the fakes]
    e --> f[tools/build.py<br/>pack and deploy]
```

### 1. Reuse genes

`genes/` holds the shared features: `platform` (logs, tracing, backups), `ingress`, `storage_client`, `vpn_client`, `arr_app`, `topology` and more. Most take arguments, such as `ingress.gene(port=7878)`. Look at `charms/radarr-k8s/src/charm.py` for a full recipe.

### 2. Write what is particular to your app

A small web server that shows a greeting from config and tells related apps its URL:

```python
from pydantic import BaseModel, Field

from arrna import Desired, Gene, Identity, Settings
from arrna.effects import OpenPorts, Publish, RunService, WriteFile

PORT = 8080


class WebSettings(Settings):
    greeting: str = Field("hello", max_length=40)  # the `greeting` option


class WebData(BaseModel):
    url: str


def web(settings: WebSettings) -> Desired:
    return Desired.of(
        WriteFile(
            container="web", path="/www/index.html", content=settings.greeting, uid=0, gid=0
        ),
        RunService(container="web", name="web", command=f"httpd -f -p {PORT} -h /www"),
        OpenPorts(ports=(PORT,)),
    )


def tell(me: Identity) -> Desired:
    url = f"http://{me.service_host}:{PORT}"
    return Desired.of(Publish(endpoint="web", model=WebData, values={"url": url}))


WEB = Gene(name="web", decide=web, containers=("web",))
TELL = Gene(name="tell", decide=tell, endpoints=("web",))
```

No function here touches Juju or Kubernetes. Changing `greeting` rewrites the file and nothing else. Pebble restarts the service only when its definition changes. Use `RunService(restart_on=...)` for values the app reads only at start.

### 3. The charm

```python
from arrna.juju import charm_class, express
from genes import platform

RECIPE = (platform.GENE, WEB, TELL)


class WebCharm(charm_class(RECIPE)):
    """A web server, built from RECIPE."""


if __name__ == "__main__":
    express(WebCharm)
```

`charmcraft.yaml` must declare every container, endpoint, option, action and storage the genes use. Check it with a unit test:

```python
from pathlib import Path

import yaml
from arrna.juju import manifest_problems

from charm import RECIPE


def test_charmcraft_matches_the_recipe():
    manifest = yaml.safe_load(Path("charmcraft.yaml").read_text())
    assert manifest_problems(RECIPE, manifest) == []
```

It names everything only one side knows about, such as `endpoint logging is not in the manifest` when `platform.GENE` is in the recipe but its endpoints are not declared.

### 4. Test on the fakes

`arrna.testing.App` runs a recipe with an in-memory fake for every port. `World` runs several apps related to each other. Tests set facts and check what the fakes hold afterwards, never which functions were called.

```python
from arrna.testing import App


def test_shows_the_greeting():
    app = App("web", RECIPE, containers=("web",), settings=[WebSettings(greeting="hi")])

    report = app.run()

    assert app.fakes.files.read("web", "/www/index.html") == "hi"
    assert app.fakes.services.running("web", "web")
    assert report.blocked == ()


def test_a_second_run_writes_nothing():
    app = App("web", RECIPE, containers=("web",))
    app.run()
    writes = app.fakes.writes

    app.run()

    assert app.fakes.writes == writes
```

For a test of the whole charm, fake only the outside world: Kubernetes, HTTP and Pebble. `charms/charmarr-storage-k8s/tests/unit/` does this.

### 5. Pack and deploy

```bash
python3 tools/build.py charms/my-charm        # copies arrna/ and the genes it imports, then packs
python3 tools/build.py --opt charms/my-charm  # the same, with the fast runtime
juju deploy ./charms/my-charm/my-charm_amd64.charm --trust --resource web-image=...
```

Charmcraft only sees the charm's own folder, so always pack with `tools/build.py`. The fast runtime keeps a warm Python process between hooks. It changes how fast hooks run, not what they do.

## Good to know

- **Keep decide functions pure.** Read with `observe`, decide with facts. A decide function that needs a port is refused when the recipe is built.
- **Do not depend on events.** Every event runs the same loop. To react to something Juju does not tell you about, `Watch` it.
- **Effects that restart the pod must be stable.** A `PodPart` that changes with a flapping fact restarts the pod every time it flaps.
- **Leave alone what you cannot see.** An `Unknown` input stops the functions that need it, and their effects stay as they are.
- **`Once` is for expensive work only,** such as a sync that takes minutes. Everything else is checked and made true on every hook.
- The phase ADRs under [`adr/arrna/`](../adr/arrna/) record why each part is the way it is, and what changed while porting each charm.
