# ArrNA

ArrNA is a small, generic framework for building Juju charms from **genes**: modules whose logic is pure functions and whose side effects sit in thin handlers. A charm becomes a short list of genes instead of its own reconciler.

**Why:** 14 charms carry about 8,900 lines of near-duplicate `charm.py`. Radarr and Sonarr differ in little more than names.

**What we want:** one copy of each behaviour, logic tested without Juju, and hooks that never sleep and write nothing when nothing changed.

## Phases

Each file stands alone: read it, do it, tick its "Done when" list. Work in order. Phase 7 (CI) needs none of the others, so it can move earlier if CI cost becomes a problem.

| Phase | Delivers | Suggested model |
| --- | --- | --- |
| [1. Cluster proofs](phase-1-cluster-proofs.md) | **Done**, see the [findings](phase-1-findings.md) | Opus 5.5 |
| [2. Contract and engine](phase-2-engine.md) | `arrna/` core, ADR | Opus 5.5 |
| [3. Juju adapter](phase-3-juju-adapter.md) | `arrna/juju/`, packing | Opus 5.5 |
| [3b. Fast runtime](phase-3b-fast-runtime.md) | Every ArrNA charm is fast without doing anything | Opus 5.5 |
| [4. Radarr](phase-4-radarr.md) | First real charm, the reference for all others | Opus 5.5 |
| [5. Gluetun and storage](phase-5-gluetun-storage.md) | Contract proven and frozen | Opus 5.5 |
| [6. Remaining charms](phase-6-remaining-charms.md) | Nine ports, one PR each | Sonnet 5.5 |
| [7. CI](phase-7-ci.md) | Fast PRs and merges, one weekly release run | Sonnet 5.5 |
| [8. Cleanup and release](phase-8-cleanup-release.md) | Old code removed, new track released | Sonnet 5.5 |

## Where the work lands

Until phase 7, every merge to `main` publishes to `latest/edge`. So phases 2 to 6 merge into the `epic/arrna-framework` branch, not `main`. Otherwise half-ported charms with breaking changes would reach edge users.

- Add `epic/arrna-framework` to the `pull_request` branches in `ci.yaml` and `terraform.yaml`. They only cover `main` and `track/*` today, so PRs into the epic would get no checks. Do not add it to `publish.yaml`.
- Those PRs keep running the current Juju suites. That is slow, but a useful safety net during the rewrite.
- Merge `main` into the epic regularly to pick up fixes and image updates.
- Phase 7 switches CI over, then the epic merges to `main`.

## Decisions

- **Ported:** radarr, sonarr, prowlarr, qbittorrent, sabnzbd, plex, jellyfin, seerr, gluetun, flaresolverr, storage, crowsnest.
- **Not ported:** overseerr (deprecated), multimeter (retired in phase 8).
- **Juju is the source of truth.** Whatever Juju models (relations, config, secrets) always wins, and drift is overwritten. What Juju does not model (UI preferences, watch history) is never touched.
- **Istio and mesh are dropped completely.** This is a breaking release.
- **`charmarr-lib` is absorbed** into this repo gene by gene. The old repo stays frozen for `track/1`.
- **Speed lives in the framework.** Genes and charms contain no performance code.
- **`charmcraft.yaml` stays handwritten**, checked against the recipe in CI.
- **Models are frozen Pydantic**, not dataclasses.
- **Bazel and Buildbarn** wait until after phase 8.

## Still open

- Which track ArrNA ships on. Suggested: track 2, since no `track/2` branch exists yet.

The contract and the reasons behind it are in [adr-001-contract.md](adr-001-contract.md).

`pilot.md` is the original idea, kept for history. Where it differs, the phase files win.
