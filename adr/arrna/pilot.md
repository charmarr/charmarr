# ArrNA design doc

Dec 21, 2026 · @Adhitya Ravi

## Context and goals

ArrNA (a gene-based framework, working name CharmDNA) lets Charmarr keep one copy of each behaviour and build all 14 charms from it, so a change is made and tested once. Status: design discussion, nothing built yet.

**Problems today**

- The 14 charms under `charms/` share one philosophy but carry about 8,900 lines of `charm.py` between them. Radarr and Sonarr differ by roughly 12 lines after renaming.
- Ingress, VPN, log forwarding, metrics, dashboards, Velero backup and tracing are re-implemented per charm (counts by name match: ingress 10 of 14, VPN 6, log forwarding 11, metrics 12, dashboards 11, Velero 9, tracing 11).
- A dependency bump for a patch release triggers almost the whole pipeline, which is slow and wastes compute.
- Integration tests on every PR give safety, but each suite pays for Juju, Kubernetes and LXD setup.
- Charm framework code and Charmarr logic are tangled, so Charmarr logic can’t be tested without Juju.

**Goals**

1. One source of truth: behaviour lives in genes, and a charm is a short recipe over them.
2. Adding a new charm to the ecosystem means choosing genes, not writing a reconciler.
3. Charmarr logic is decoupled from the charming framework and tested without Juju or Kubernetes.
4. PRs get near-total confidence (“almost 100%”) from fast tests, including cross-gene interaction.
5. Real charm builds on Juju and Kubernetes gate a weekly release to edge, not every PR.
6. Charms react quickly: a no-op event does almost no work.
7. Learn Bazel and Buildbarn along the way, on a small scope (see Testing).

## Scope and non-goals

Charms are the product, so ArrNA is built around charms first and kept extensible. Helm charts and compose files come later and stay secondary.

**In scope**

- The ArrNA engine, the gene library and a Juju adapter that expresses a recipe as a charm.
- A test simulator that runs genes and their interactions without Juju or Kubernetes.
- A weekly release flow to `latest/edge` and the CI changes that go with it.

**Non-goals**

- Reimplementing `ops`. The adapter uses `ops` for events, Pebble, relations and secrets.
- Reimplementing Juju behaviour in the simulator. Anything that needs real Juju semantics is tested with `ops.testing` or the weekly full run.
- Guaranteeing third-party integrations (for example the otelcol charm). Charmarr only has to keep its endpoints and interfaces so outside charms can still relate.
- Bringing Juju-style features (relations, secrets, scaling) to Helm or compose. Users who want them use the charms.
- Moving charm packing into Bazel. Packing stays with charmcraft.

## Architecture

Genes are pure functions that know nothing about Juju, and only the adapter touches `ops`. A charm is a short recipe that picks genes and hands them to the adapter.

```text
arrna/
  contract.py   Gene, Observed, Desired, Effect
  engine.py     merge, order, diff
  testing/      World, fakes
  juju/         the only place that imports ops
    express.py  observe.py  apply.py  manifest.py
    interfaces/ one module per external standard
genes/          workload/ arr/ ingress/ vpn/ recyclarr/ observability/
charms/radarr/  charm.py, charmcraft.yaml (generated)
tools/build.py  bundle genes into the charm, then pack
```

**Import rules** (enforced by a CI import check)

- `contract` imports nothing of ours.
- `engine` and genes import only `contract`.
- `arrna.juju` imports `engine`, `contract` and `ops`.
- `charm.py` imports `arrna.juju` and genes.

Genes never call each other and never know which charm or platform they end up in. Neutral vocabulary (`needs`, `offers`, `settings`, `operations`) keeps Juju words out of genes. Juju relation, storage and secret names live in the Juju adapter and must stay identical to today’s so upgrades keep working.

**Biology mapping** (a naming aid, not a design constraint)

| Biology | ArrNA |
| --- | --- |
| Genome | `genes/` |
| Cell type | A recipe (Radarr, Sonarr, ...) |
| Cell | The charm |
| Transcription | The build step that copies the chosen genes into the charm |
| mRNA | Each gene’s `Desired` output |
| Ribosome | The engine’s `apply` |
| Protein | Containers, routes, secrets, relation data |
| Environment signals | `Observed` |

## Core contract

Everything rests on two values: `Observed` (what is true now) and `Desired` (what should be true). Each gene is a pure function from its own slice of `Observed` to a `Desired`, and the engine merges the results.

```python
@dataclass(frozen=True)
class Service:
    command: str
    port: int

@dataclass(frozen=True)
class EnsureClients:
    clients: tuple[Client, ...]

@dataclass(frozen=True)
class Desired:
    services: Mapping[str, Service] = empty()
    effects: Mapping[str, Effect] = empty()   # keyed

Observed = Mapping[str, object]               # one slice per gene

def union(a, b):
    for key in a.keys() & b.keys():
        if a[key] != b[key]:
            raise Conflict(key)
    return {**a, **b}

def merge(a, b):
    return Desired(services=union(a.services, b.services),
                   effects=union(a.effects, b.effects))

def decide(genes, seen):
    return reduce(merge, (g.desired(seen[g.name]) for g in genes), Desired())
```

**Rules**

- Each gene declares its own `Seen` slice. `None` means unknown and is different from an empty tuple, so a gene can tell “not read yet” from “nothing there”.
- `Desired()` is the identity of `merge`.
- Two genes may claim the same key only if the claims are identical. Differing claims raise `Conflict` and fail loudly instead of one overwriting the other.
- Conflicts across different keys (for example two services on one port) are not checked. Today one `_reconcile` owns all of this, and a clash would surface in the weekly full run. Add a separate `validate(desired)` only if a real clash shows up.
- Genes are plain functions plus one `Gene` value (`name`, `needs`, `seen`, `desired`, `status`), not classes.

**Properties worth testing:** identity, and independence from merge order and grouping. Hypothesis covers both cheaply.

## Apply and ordering

`apply` runs a fixed sequence of phases, so genes declare what they want and the engine decides when. This mirrors what Radarr’s `_reconcile` does today: write `config.xml`, fix `/config` ownership, mount storage, create the user, start the service, and only then call the API.

1. **Publish.** Relation data and ingress routes.
2. **Prepare.** Config files, ownership, storage mounts, the service user.
3. **Run.** Pebble layers and `replan`.
4. **Configure.** API calls (download clients, root folders, Recyclarr sync), only once the workload reports ready.

Each effect type belongs to exactly one phase. Within a phase the recipe order applies. An explicit `after` dependency with a topological sort is added only if a real gene cannot fit the phases.

**Fast path.** `apply` diffs `Desired` against what was last applied and does nothing when they match. Expensive effects are guarded: `chown -R` runs only when ownership differs, and the Recyclarr sync runs only when its inputs changed.

**Deletion.** Deletion is adapter policy. The Juju adapter keeps today’s aggressive declarative reconciliation and prunes unmanaged items. Any adapter that cannot do that safely only adds and updates.

**Open: failure handling.** Whether one failed effect stops later phases or only dependent effects, and how the failure maps to unit status, is not decided. Radarr’s Recyclarr step today logs the error and carries on, and other charms use retries (gluetun, Prowlarr). The inventory of all 14 charms should settle this.

## Genes

A gene is a small module of pure functions plus one `Gene` value. It never imports `ops`, never calls another gene, and returns data instead of acting.

```python
@dataclass(frozen=True)
class Seen:
    clients: tuple[Client, ...] | None   # None = unknown, () = none
    api_ready: bool

def desired(seen: Seen) -> Desired:
    if not seen.api_ready or seen.clients is None:
        return Desired()
    return Desired(effects={"clients": EnsureClients(seen.clients)})

GENE = Gene(name="download-clients",
            needs=(Need("download-client", Client),),
            seen=Seen, desired=desired, status=status)
```

A charm is then a recipe plus one call:

```python
RECIPE = (workload.gene("radarr", port=7878), download_clients.GENE)

if __name__ == "__main__":
    express(RECIPE)
```

**Candidate genes** (a first guess from name matching, to be confirmed by the inventory)

- `workload`: service, Pebble layer, ports, readiness.
- `arr`: API key, `config.xml`, root folder, media-manager data.
- `ingress`, `vpn`, `recyclarr`.
- `observability`: log forwarding, metrics, dashboards, tracing.
- `storage`, `backup` (Velero).

**Where pure functions may not fit.** Secret creation and rotation, multi-step flows such as API key rotation, and anything that must wait for an external reply. These are the cases the inventory should list first.

## Juju adapter

`arrna.juju` is the only code that imports `ops`. It turns events into `Observed`, runs `decide`, and applies the result through `ops`.

| Module | Job |
| --- | --- |
| `express.py` | Entry point. Builds the charm from a recipe and wires events to one reconcile path. |
| `observe.py` | Reads relations, config, secrets and Pebble state once per hook into each gene’s `Seen`. |
| `apply.py` | Runs the four phases and the diff against the last applied state. |
| `manifest.py` | Generates `charmcraft.yaml` from the recipe’s `needs` and `offers`. |
| `interfaces/` | One module per external interface standard (for example `prometheus_scrape`, `loki_push_api`, `tracing`). |

**Charm-side code.** `ops` stays the framework. The adapter uses its events, `Container`, Pebble checks and notices, and `Secret`, and does not wrap or replace them.

**External integrations.** Charmarr charms must keep relating to charms outside Charmarr, such as `opentelemetry-collector`.

- Interface modules implement each external standard once and keep today’s endpoint names and interface names.
- CI compares the generated `charmcraft.yaml` with the released one and fails on a removed or renamed endpoint.
- Each endpoint is covered by an `ops.testing` test of the adapter. There is no real otelcol test, and no gene may assume the peer is a Charmarr charm.

**Secrets** are the likeliest place for Juju concepts to leak into genes. The first design question is how a gene asks for a generated secret without naming Juju secrets.

## Testing

Tests are layered so that most of the confidence comes from layers that need neither Juju nor Kubernetes.

| Layer | What it checks | Needs Juju or K8s | When it runs |
| --- | --- | --- | --- |
| Gene unit | One gene: `Seen` in, `Desired` out, including unknown (`None`) inputs | No | Every PR |
| Contract and engine | Merge identity, order independence, conflicts, phase ordering (Hypothesis) | No | Every PR |
| Gene interop | Several genes in a simulated `World`: deploy, integrate, scale, settle | No | Every PR |
| Adapter | `express`, `observe`, `apply` with `ops.testing` (Scenario) per endpoint and event | No (in-memory) | Every PR |
| Generated manifest | Generated `charmcraft.yaml` against the released one | No | Every PR |
| Full stack | Real charm builds on Juju and Kubernetes | Yes | Weekly, gates the edge release |
| Upgrade | Deploy the last release, then upgrade to the candidate | Yes | Weekly |

**Simulator.** A `World` holds simulated apps that run `decide` and `apply` against fakes of the workload API. It uses only contract types, so interop tests do not depend on Juju. It does not copy Juju behaviour. Where Juju semantics matter (secret grant and revoke, for example), `ops.testing` covers it. Canonical’s multi-charm `ops.testing` model (operator PR 2913) was not on `main` as of 12 December 2026, so the plan does not depend on it.

**Confidence.** The target is “almost 100%”: the PR layers should catch nearly everything, and the weekly full run catches what only real Juju and Kubernetes can show.

**Bazel and Buildbarn.** Pure gene tests are fast under pytest with xdist, so caching adds little there. Adopt Bazel on a few genes as `py_test` targets with a Buildbarn cache, mainly to learn it, and measure before extending. Packing stays with charmcraft, and caching integration tests is parked.

## Release model and CI

PRs run only the fast layers. A weekly job builds every charm, runs the full stack and upgrade tests on real Juju and Kubernetes, and publishes to `latest/edge` if they pass.

**Today**

- `ci.yaml` and `publish.yaml` detect changed charms by grepping paths, then run lint, static, unit and Terraform validation per charm.
- Publishing to `latest/edge` happens on every push to `main` and reruns quality, build and integration first. One Sep 24 publish run took 25m34s in total.
- The integration workflow packs once with LXD and then sets up a cluster and Juju per `test_*.py` suite.
- `nightly-charmarr.yaml` runs the cross-charm tests at 22:00 UTC with a 60 minute timeout.

**Target**

- PR: lint, gene, engine, interop, adapter and manifest tests. A dependency bump re-runs only what its genes touch.
- Weekly: full build, full stack and upgrade tests, then edge release.
- A change to the framework runs the same fast tests against every gene.

**Existing problem to fix first.** On `main`, none of the 25 most recent `nightly` runs (back to 20 Nov, checked 13 Dec) succeeded. Nearly all were cancelled at the 60 minute timeout, and the 6 Dec run failed after 8m30s. The cause is not investigated. The weekly full-stack job would inherit the same suite, so this needs a diagnosis before the new release flow is relied on.

## Performance

Juju itself can be slow, so the goal is for Charmarr charms to add as little as possible on top of it. Measure first, then tune.

- **Baseline.** Add `ops[tracing]` and send traces to Tempo to see where hook time goes today, before changing anything.
- **No-op fast path.** If `Desired` equals the last applied state, return without side effects. Initial target: under 1 second for a no-op reconcile, to be revised after the baseline.
- **Guard expensive effects.** `chown -R /config` and Recyclarr sync run only when their inputs changed.
- **No waiting in hooks.** Replace blocking `.wait()` calls and retry loops (as in gluetun and Prowlarr) with Pebble services and custom notices that re-trigger the reconcile when a long job finishes.
- **Read once per hook.** `observe` gathers relations, config, secrets and Pebble state a single time and passes slices to genes.
- **Lazy imports.** Load only the libraries a hook needs.

## Later: charts and compose

This is not part of the first phase. The design only has to avoid blocking it: genes stay unaware of platforms, so new adapters can be added later without touching them.

- **Helm (`charts/`).** Regenerated weekly from the same recipes, next to `charms/`. The adapter renders Deployments, Services and config from plain declarations. Cross-app wiring (download clients, indexers) can be a one-shot, idempotent post-install and post-upgrade Job. API keys might be passed as environment variables such as `RADARR__AUTH__APIKEY`; this is from general knowledge and needs checking.
- **Compose (`compose/`).** Rendered the same way, with a one-shot wire service that uses `depends_on` with `service_healthy`. VPN uses `network_mode: service:gluetun`. Compose is also a candidate for nightly tests.
- **Known gaps.** qBittorrent credentials may need special handling. Juju-style features (relations, secrets, scaling) are not reproduced; users who want them use the charms.
- **Rejected alternative.** Having ArrNA know every platform and enable or disable genes per platform. It moves complexity into the framework, so genes stay platform-unaware instead.

## Risks, open questions and next steps

The main risk is that the contract is designed from one or two charms and then fails on the rest. The contract stays provisional until Radarr and gluetun both run on it.

**Risks**

- Extracting logic from charms one at a time does not produce a framework. The contract has to be designed up front from all 14 charms.
- Pure functions may not fit every charm (secrets, rotation flows, retries).
- Juju concepts may leak into genes through secrets and relation data.
- Upgrades must keep working: relation, storage and secret names stay identical to today’s.
- The simulator can drift from real Juju behaviour. The weekly full run and `ops.testing` are the backstop.

**Open questions**

- Failure handling in `apply` (see Apply and ordering).
- How a gene asks for a generated secret without naming Juju secrets.
- Multi-step flows such as API key rotation.
- How upgrade compatibility is tested (deploy last release, then upgrade) and how often.

**Next steps**

- [ ] Diagnose the failing `main` nightly (suggested first, independent of ArrNA).
- [ ] Inventory all 14 charms: observations, effects, candidate genes, and cases that do not fit pure functions.
- [ ] Write the ADR from the project’s ADR template once this design is agreed.
- [ ] Stress-test the contract on paper against Radarr, then gluetun.
- [ ] Build the thin engine and run Radarr and gluetun on it.
- [ ] Add `ops[tracing]` to get the performance baseline.
