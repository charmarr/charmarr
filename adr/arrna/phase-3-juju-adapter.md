# Phase 3: Juju adapter and packing

**Suggested model:** Opus 5.5: subtle Juju behaviour around secrets, events and removal.

**Goal:** turn a recipe into a working charm. `arrna/juju/` is the only package that imports `ops` or `httpx`.

**Needs:** the engine from phase 2, and the wake-up mechanism in `phase-1-findings.md`.

## In one minute

A charm is a tuple of genes. The engine takes base facts, runs pure functions, and produces effects that handlers apply through ports. This phase supplies the base facts and real ports from Juju, and turns the engine's report into unit status.

```python
RECIPE = (storage.GENE, arr_app.gene("radarr", port=7878), download_clients.GENE)

if __name__ == "__main__":
    express(RECIPE)
```

## Layout

```text
arrna/juju/
  _charm.py     builds the charm class, wires events to one loop
  facts.py      relations, config, secrets, identity -> base facts
  ports.py      real ports: Pebble, Kubernetes, HTTP, processes
  secrets.py    create, rotate, grant
  status.py     report -> unit status
  check.py      recipe against charmcraft.yaml
tools/build.py  staging and packing
tests/charms/toy/  a small charm that uses everything, for unit tests and the cluster
```

## Tasks

### Events

- Every event runs the same loop, except those listed here. The loop runs **once per hook**, even when several `ops` events fire inside it. Today Radarr reconciles twice in each `relation-changed`. This includes `pebble_custom_notice`, the wake-up event from phase 1.
- The charm subscribes to Juju's events after the libraries have. Events such as `ingress.on.ready` fire inside Juju's own event, so the loop sees their result without subscribing to them.
- While the application is being removed (no planned units) and in `stop`, the loop does not run.
- `remove` runs `teardown` only. It must never start or create anything.
- `collect-unit-status` uses the report from this hook. If the loop did not run, evaluate once without applying anything.

### Relations

- `Need(endpoint, Model, secrets, required)` becomes `Peers[Model]`. The adapter reads the secrets named in `secrets`, so genes never see an ID.
- Missing or invalid data, or an unreadable secret, sets `pending=True`. **Never drop such a peer silently.** Today's library does, and pruning could then delete a valid client.
- A required endpoint with no relation blocks with today's wording, for example "Waiting for media-storage relation".
- During `relation-broken`, the departing relation counts as gone.
- The format stays the same as today: one JSON document under the `config` key in app data. Ported and unported charms will be related to each other.
- Only the leader writes app data, and only if it changed.

### Credentials

- `Credential("api-key", ...)` creates the secret if missing, and keeps today's labels: `api-key`, `credentials` (qBittorrent), `admin-credentials` (Jellyfin). A changed label would create new keys on upgrade.
- The value comes from the credential's `create` function (phase 2). It covers random keys, keys the app wrote itself (Seerr) and keys the app has to make (Jellyfin). Once stored, Juju owns the value.
- Juju saves secrets only when the hook succeeds. If a hook fails after `create` changed something in an app, the next hook must be able to repeat it.
- Rotation comes from Juju's `secret-rotate` or an action. Both call `create` again with the old value and run the loop. Pass the new value on directly, do not read it back in the same hook.
- `Credential(rotation="api-key-rotation")` names the config option with the policy. It is followed in both directions, including back to `disabled`. Today's helper ignores that change.
- Only "secret not found" means missing. Any other error fails the hook, because treating it as missing would replace the key.

### Actions

- `Action("rotate-api-key", rotates="api-key")`
- `Action("sync-indexers", reruns="indexer-resync")` clears a `Once` and runs the loop.
- Anything else (speedtest, import, export) is a normal `ops` handler: `express(RECIPE, actions={"speedtest": speedtest})`.
- Actions do not wait for the app. They say what will finish later.

### Offers

Log forwarding, metrics, dashboards, tracing, ingress and Velero libraries are `ops` objects that must exist before any event runs, so they are not effects. A gene lists them as `Offer(endpoint, create, read)`. `create` builds the library object, and the optional `read` turns it into a fact, for example the ingress URL. Endpoint and interface names stay the same. Metrics needs `refresh_event` set to the exporter's `pebble-ready`, or its data stays empty for minutes.

### Status

Worst first: blocked, waiting, active. Non-leaders show "Standby (non-leader)". Scaling beyond one unit is blocked on non-leaders with today's wording, unless the charm has no containers. This is one rule here, not a copy per charm. The readiness check that keeps traffic away from them needs the app's URL, so it is a small gene with `every_unit=True`.

### Real ports

- **No `lightkube`.** The adapter needs four Kubernetes calls, sent with `httpx` and the pod's service account. `lightkube` 1.x uses `httpx2`, whose errors are not `httpx` errors, so one outage would need two kinds of handling and two HTTP libraries in memory. Missing permissions show as blocked: "Deploy with --trust".
- `Once` remembers in `.arrna.json` on the storage called `config`. The charm container mounts it too.
- Files written with `push` belong to root unless `user_id` and `group_id` are given. Always give them for app config.
- The pod check uses the rule from phase 1, which is confirmed.
- Keep imports at the top of modules cheap and free of side effects. Phase 3b preloads them once per pod.

### Manifest check

`manifest_problems(RECIPE, manifest)` and `removed_endpoints(released, manifest)`, called from each charm's unit tests. A gene names what the check cannot see in its functions: `endpoints` it only publishes to, `containers` and `storages`.

Fails if the recipe uses an endpoint, container, config option, action or storage that `charmcraft.yaml` lacks, or the reverse. Also compares with the last released file, and fails on a removed or renamed endpoint unless it is on an allowlist. The allowlist starts with the Istio removals: `service-mesh`, `require-cmr-mesh`, `provide-cmr-mesh`, `istio-ingress-route`.

### Packing

Charmcraft only sees the charm's own directory. `tools/build.py <charm>` creates a staging directory with the charm, `arrna/` and only the genes it imports, then runs `charmcraft pack` there. The hash of that directory also tells the weekly run whether a charm changed.

The staging directory is kept between runs, because charmcraft then reuses its build container.

## Tests

With `ops.testing`, using toy genes: one test per task above. Include rotation in one hook, an invalid peer giving `pending`, `relation-broken`, removal, and a non-leader.

## Done when

- [x] A toy charm packs, deploys on ck8s and goes active. Waking it follows in phase 3b.
- [x] Only `arrna/juju` imports `ops`, enforced by the import test.
- [x] The manifest check fails on a deliberate mismatch.

## Proven on ck8s

On 2026-12-21, with two related toy charms: about 35 seconds from deploy to active, shared secrets, key rotation by action, rotation policy on and off, `Once` across a pod restart, one pod restart per pod change, invalid config, no `--trust` and then trusted, refresh, two units, a departing relation, and cleanup on removal. An `update-status` with nothing to do wrote nothing and took about 430 ms. Phase 3b removes most of that.

**Seen once:** Kubernetes replaced the pod while Juju was already in the next hook. Juju showed `hook failed` for 5 seconds and retried. Any charm that patches its own pod can hit this.
