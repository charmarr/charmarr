# Phase 7: CI and releases

**Suggested model:** Sonnet 5.5: well-defined workflow changes.

**Goal:** PRs and merges are fast. One weekly run does the slow Juju and Kubernetes work and releases. It does not depend on the other phases, so it can be done earlier.

**When done after the ports:** the ArrNA work sits on `epic/arrna-framework`. Build this there, then merge the epic to `main`. The old `publish.yaml` push trigger must be gone in that same merge, or it publishes every charm at once.

## Today

- `ci.yaml` runs on PRs. For each changed charm it calls `_<charm>-k8s-ci.yaml`, which has a `quality` job (lint, static, unit, Terraform validate) and an `integration` job (Juju on Kubernetes).
- `publish.yaml` runs on every push to `main`. It repeats quality and integration, then publishes to `latest/edge`.
- Pushing to `track/1` publishes straight to `1/stable`.
- `nightly-charmarr.yaml` deploys the full stack every night and always fails: the first test fails after about 34 minutes, then the job hits its 60 minute limit without printing the error.
- The shared workflows live in the separate `charmarr/.github` repo: `charm-ci.yaml`, `charm-integration.yaml`, `charm-publish.yaml`.

## Target

| Trigger | Runs | Releases |
| --- | --- | --- |
| PR | Quality only | Nothing |
| Merge to `main` | Quality only | Nothing |
| Weekly, or started by hand | Pack, charm suites, full stack, upgrade | `latest/edge`, if everything passes |
| Track release, by hand only | The same full run on that branch | `N/stable` |

No nightlies. An urgent fix is a weekly run started by hand, with the same gates.

## Tasks

1. **`arrna/`:** add a job that runs `uvx tox` at the repo root when `arrna/`, `tests/unit/`, `tox.ini`, `pyproject.toml` or `uv.lock` change.
2. **PRs:** remove the `integration` job from every `_<charm>-k8s-ci.yaml`.
3. **Merges:** run the same quality jobs on push to `main`. Remove the `push` trigger from `publish.yaml`.
4. **Weekly:** add `weekly.yaml` with a `schedule` and `workflow_dispatch`:
   1. Stop if `main` has not changed since the last `weekly/<date>` git tag.
   2. Pack the charms changed since that tag. For ArrNA charms, compare the hash of the staging directory from `tools/build.py`, because a change in `arrna/` or a shared gene changes them too.
   3. Fill the temporary Charmhub channel `latest/edge/weekly` with **every** charm: the new revision if it changed, its current `latest/edge` revision if not.
   4. Run the integration suites of the changed charms. Keep each charm's current inputs, for example `load-nfs-modules` for storage.
   5. Run the plain-cluster tests (VPN, kill switch, mounts) and the full stack test from `latest/edge/weekly`.
   6. Upgrade test: deploy from `latest/edge`, refresh to `latest/edge/weekly`, expect everything active.
   7. All green: release those exact revisions to `latest/edge` and push the tag. Do not rebuild.
   8. Anything red: release nothing, and open an issue listing the merges since the last tag.
5. **Stack test:** let `tests/integration/charmarr/terraform/main.tf` take the charm channel as a variable and pass it to the module's existing `channel` variable. Today it installs from `latest/edge`, so it tests what is already released. It also uses the module from `ref=main`; use the local path instead.
6. **Show failures:** run the stack test with `pytest -x`, and print `juju status` and `juju debug-log` when it fails.
7. **Tracks:** on the `track/1` branch, remove the `push` trigger from its `publish.yaml` so only a manual run releases.
8. **Delete** `nightly-charmarr.yaml` and `nightly-charmarr-track-1.yaml`. The track stack test moves into its manual release.

## Watch out

- The `CHARMHUB_TOKEN` secret had expired on 21 December 2026. No release works until it is replaced.
- The stack test must pass before the first weekly release can happen. The first run will show why it fails. Fix it then.
- Check that Terraform and `juju deploy` accept a three-part channel such as `latest/edge/weekly`.
- Branch protection may still require the old integration checks. Update it.

## Accepted trade-off

A bug that only Juju or Kubernetes can show is found up to a week late. It cannot reach users, because nothing is released without the full run.

## Done when

- [ ] A PR touching one charm runs no Juju, no Kubernetes and no packing.
- [ ] A merge releases nothing.
- [ ] A weekly run started by hand releases the exact revisions it tested.
- [ ] A forced failure releases nothing and opens an issue.
- [ ] A push to `track/1` releases nothing.
- [ ] The epic is merged to `main`, and a weekly run has released the ArrNA charms to `latest/edge`.
