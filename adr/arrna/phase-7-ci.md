# Phase 7: CI and releases

**Suggested model:** Sonnet 5.5: well-defined workflow changes.

**Goal:** PRs and merges are fast. One weekly run does the slow Juju and Kubernetes work and releases. It does not depend on the other phases, so it can be done earlier.

**When done after the ports:** the ArrNA work sits on `epic/arrna-framework`. Build this there, then merge the epic to `main`. The old `publish.yaml` push trigger must be gone in that same merge, or it publishes every charm at once.

## Today

- `ci.yaml` runs on PRs. For each changed charm it calls `_<charm>-k8s-ci.yaml`, which has a `quality` job (lint, static, unit, Terraform validate) and an `integration` job (Juju on Kubernetes).
- `publish.yaml` runs on every push to `main`. It repeats quality and integration, then publishes to `latest/edge`.
- Pushing to `track/1` publishes straight to `1/stable`.
- `nightly-charmarr.yaml` deploys the full stack every night and always fails: the first test fails after about 34 minutes, then the job hits its 60 minute limit without printing the error.
- The shared workflows live in the separate `charmarr/.github` repo: `charm-ci.yaml`, `charm-integration.yaml`, `charm-publish.yaml`. The epic uses them at `@v3`.

## Target

| Trigger | Runs | Releases |
| --- | --- | --- |
| PR | Quality only | Nothing |
| Merge to `main` | Quality only | Nothing |
| Weekly, or started by hand | Pack, charm suites, full stack, upgrade | `latest/edge`, if everything passes |
| Track release, by hand only | The same full run on that branch | `N/stable`. Not before the user has run `latest` in their lab for a while, so not in this phase |

No nightlies. An urgent fix is a weekly run started by hand, with the same gates.

## One release, with the fast runtime

Only the opt build from `tools/build.py --opt` is released, with the fast runtime from phase 3b. There are no `-opt` tracks.

- Each layer of the runtime falls back to the usual `ops` way when it fails. Every hook first checks that Juju still answers the way the runtime reads it, before it sends anything, so a Juju upgrade makes hooks slower, not wrong.
- The plain build is packed and tested too, but never released. When a suite fails on one build and not the other, that tells whether the bug is in the runtime or in the charm.
- Both builds come from **one** `charmcraft pack`, so they differ only in `dispatch`. Let `tools/build.py` write both files.
- The full stack test runs once, on the released build.

## Tasks

1. **PRs:** remove the `integration` job from every `_<charm>-k8s-ci.yaml`.
2. **Merges:** run the same quality jobs on push to `main`. Remove the `push` trigger from `publish.yaml`.
3. **Weekly:** add `weekly.yaml` with a `schedule` and `workflow_dispatch`:
   1. Stop if `main` has not changed since the last `weekly/<date>` git tag.
   2. Pack the charms changed since that tag, both builds. For ArrNA charms, compare the hash of the staging directory from `tools/build.py`, because a change in `arrna/` or a shared gene changes them too.
   3. Upload the opt build. Fill the temporary Charmhub channel `latest/edge/weekly` with **every** charm: the new revision if it changed, its current `latest/edge` revision if not. The plain build is only used locally in the run.
   4. Run the integration suites of the changed charms, once per build. Keep each charm's current inputs, for example `load-nfs-modules` for storage.
   5. Run the plain-cluster tests (VPN, kill switch, mounts) and the full stack test from `latest/edge/weekly`.
   6. Upgrade test: deploy from `latest/edge`, refresh to `latest/edge/weekly`, expect everything active.
   7. All green: release those exact revisions to `latest/edge`, then push the tag. Do not rebuild.
   8. Anything red: release nothing, and open an issue listing the merges since the last tag.
4. **Stack test:** let `tests/integration/charmarr/terraform/main.tf` take the charm channel as a variable and pass it to the module's existing `channel` variable. Today it installs from `latest/edge`, so it tests what is already released. It also uses the module from `ref=main`; use the local path instead.
5. **Show failures:** run the stack test with `pytest -x`, and print `juju status` and `juju debug-log` when it fails.
6. **Tracks:** on the `track/1` branch, remove the `push` trigger from its `publish.yaml` so only a manual run releases.
7. **Delete** `nightly-charmarr.yaml` and `nightly-charmarr-track-1.yaml`. The track stack test moves into its manual release.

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
- [ ] It releases only the opt build, after both builds passed the charm suites.
- [ ] A forced failure releases nothing and opens an issue.
- [ ] A push to `track/1` releases nothing.
- [ ] The epic is merged to `main`, and a weekly run has released the ArrNA charms to `latest/edge`.
