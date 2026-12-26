# Phase 8: cleanup and release

**Suggested model:** Sonnet 5.5: mostly removal and docs. Have Opus 5.5 check the upgrade from `1/stable`.

**Goal:** remove what ArrNA replaced, and release it as a new track.

**Needs:** all twelve charms on ArrNA and a green weekly run. The charms are radarr, sonarr, prowlarr, qbittorrent, sabnzbd, plex, jellyfin, seerr, gluetun, flaresolverr, storage and crowsnest.

## Remove

1. **Multimeter.** First confirm that the weekly plain-cluster tests cover each of its checks: kill switch, VPN exit address, VXLAN, CIDR changes, mounts, permissions. **The kill switch test protects users from leaks, so it must pass before multimeter goes.** Then delete the charm, its workflows and the test steps that use it.
2. **Overseerr.** Deprecated and not ported. It stays available on `track/1`. Remove the charm, its workflows and its Terraform. Keep the Overseerr to Seerr migration guide.
3. **`charmarr-lib`.** Check that nothing on `main` imports it, including tests. Freeze the repo for `track/1` and say so in its README. Do not unpublish anything.
4. **Istio and mesh.** Remove what is left in `terraform/`, `docs/security/` and the ADR index. Mark the related ADRs as superseded.
5. **Per-charm workflow files.** If they only differ in the charm name, replace them with one matrix.

## Documentation

- **Migration guide:** remove Istio and mesh relations before upgrading. `ingress-path` and `ingress-port` are gone. API keys changed in a web UI are set back, so rotate with the action instead. Pods restart once.
- **Contributor guide:** how to write a gene, and how to add a charm. Someone should be able to add a simple charm from it alone.
- **ADRs:** update `testing/adr-001`, `testing/adr-002`, `apps/adr-014` (release flow) and `lib/adr-001`.

## Release

Not part of this phase's first pass: the user runs `latest` in their lab for a while first, probably a couple of months. Until then only `latest/edge` is released, by the weekly run.

1. Track 2, from the opt build only.
2. Create the track branch and request the track on Charmhub.
3. Upgrade a full `1/stable` deployment to the new version. Check that API keys, settings, libraries and media survive.
4. The user starts the manual track release.

## Compare with the baseline

Repeat the measurements in `phase-1-findings.md` and add the results there. Also record lines of code and PR run time, before and after.

## Afterwards

- Try Bazel and Buildbarn on a few genes. Measure before going further.
- Helm and compose adapters. Genes know nothing about Juju, so they should not need to change.

## Done when

- [ ] No code on `main` imports `charmarr_lib` or mentions Istio.
- [ ] The upgrade from `1/stable` keeps all user data.
- [ ] The new track is released.
- [ ] The before and after numbers are written down.
