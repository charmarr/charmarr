# Phase 1: cluster proofs

**Status:** done. Answers are in [phase-1-findings.md](phase-1-findings.md).

**Suggested model:** Opus 5.5: open-ended investigation on a live cluster.

**Goal:** prove the two mechanisms the design relies on, and measure today's speed. The output is findings, not production code. Use a real ck8s cluster and locally packed charms.

## Background

Charms today sleep and retry inside hooks while an app starts. ArrNA hooks will never wait. They do what they can and exit, so **something must wake the charm when the app becomes ready**.

Today, a readiness check only fires an event after three failures and a later recovery. An app that starts faster than that may cause no event at all, and the charm waits for `update-status`, about five minutes.

## Proof 1: waking the charm

Try this first:

1. In Radarr's Pebble layer, add a small `ready-notifier` service. It polls the app's local URL, runs `pebble notify charmarr.io/app-ready` once it answers, then idles so that Pebble does not see it exit.
2. Observe `pebble_custom_notice` in the charm. Note that `reconcilable_events_k8s` in `charmarr-lib` leaves this event out on purpose.

Answer these:

- [ ] Does the notice reach the charm, and how long after the app is ready?
- [ ] Which path and socket does `pebble` have inside a workload container?
- [ ] Do all app images have something to poll with (`curl`, `wget`)? List the ones that do not.
- [ ] Does it fire again after the app restarts? Giving both services the same config hash in their environment should restart them together.
- [ ] Does it fire after the pod is replaced?
- [ ] For gluetun, does it work with "a public IP exists" as the condition?

**If it fails,** try a second Pebble check with `threshold: 1` and a short period, so a starting app always fails once and then recovers. Test an app that starts faster than the period.

**If both fail, stop.** The no-waiting rule needs a redesign.

## Proof 2: knowing that a pod restart is pending

ArrNA patches the StatefulSet, then ends the hook if the running pod is out of date. Check this rule:

> The pod is current when the StatefulSet's `status.observedGeneration` is at least its `metadata.generation`, **and** the pod's `controller-revision-hash` label equals `status.updateRevision`.

- [ ] True on a settled pod, false right after a patch.
- [ ] Correct after `juju refresh` and after `juju config`.
- [ ] Never stuck on false. A stuck false would stop the charm forever.
- [ ] Re-sending an identical patch restarts nothing.

If the rule is unreliable, compare the containers and volumes in the pod with the StatefulSet, as gluetun does today in `_ensure_gluetun_privileged`.

## Baseline

Record hook durations on the current charms. The charms already support tracing through `ops[tracing]`; timestamps from `juju debug-log` are good enough.

| Case | Duration |
| --- | --- |
| Radarr, `update-status`, nothing changed | |
| Radarr, `update-status`, Recyclarr profiles set | |
| Radarr, `config-changed` while the app is starting | |
| Prowlarr, `update-status`, nothing changed | |
| Gluetun, `update-status`, VPN up | |
| Gluetun, `update-status`, VPN down | |
| Fresh deploy of Radarr with storage and VPN: pod restarts | |
| Fresh deploy of Radarr: time until active | |

Also record how much of each hook is Juju itself, by timing a charm that does nothing. ArrNA cannot improve that part.

## Done when

- [x] `phase-1-findings.md` exists here with every answer, the commands used and the filled table.
- [x] It names the chosen wake-up mechanism and pod rule.
- [x] No experiment code is used. The prototype in `phase-1-prototype/` is reference for phase 3b, which deletes it.
