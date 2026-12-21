# Phase 3b: fast runtime

**Suggested model:** Opus 5.5: process handling and an undocumented protocol.

**Goal:** every charm built with ArrNA can be fast without doing anything for it. No gene, recipe or `charm.py` mentions this runtime. Users opt in by choosing an `-opt` track, see phase 7.

**Needs:** `arrna/juju/` from phase 3 and the numbers in `phase-1-findings.md`.

## The idea

Juju starts a fresh Python for every event, and `ops` starts a new process for every question it asks Juju. Most of a hook is that overhead. The runtime removes it in three layers. **Each layer falls back to normal behaviour if it fails.**

```text
arrna/juju/runtime/
  dispatch       shell script, put into every charm by tools/build.py
  client.py      hands the hook to the warm process
  warm.py        preloads the charm, forks once per hook
  hooktools.py   answers hook tool calls without a process
  gob.py         the message format of Juju's socket
arrna/_watch.sh  the watcher behind `Watch`
```

## Layer 1: the warm process

- `dispatch` runs `client.py`, which sends the environment and its stdin, stdout and stderr to the warm process over a Unix socket. The warm process forks, the child runs the hook, and the exit code comes back.
- **No warm process?** Start one, wait until it has loaded, and hand it the hook. Nothing is loaded twice, so the first hook of a pod gets faster too. If it does not start, run the hook the normal way.
- **The warm process is stuck?** It gets a hook only after it has said it is ready. If it does not within 5 seconds, it is killed and replaced. So a process that recovers late has nothing to run, and the hook runs once.
- The warm process is charmcraft's own `dispatch`, kept as `dispatch-plain`, run with the variable `ARRNA_WARM`. `express` then serves hooks instead of running one. So its environment cannot differ from a normal hook's.
- The child reports its own exit code. **If the parent dies during a hook, the hook still finishes, once.** If both die, exit with an error so Juju retries. Never run the same hook twice silently.
- If Juju cancels a hook or an action, the child is stopped as well.
- The parent only imports. It never reads config, relations or secrets, and starts no threads, so nothing can leak from one hook into the next.
- The socket has mode `0600`. Its name contains the hash of the packed code, so new code never meets an old process.
- `client.py` uses only built-in modules and runs with `python3 -I -S`. A compiled client saved just 8 ms and would need a build per architecture.
- `httpx`, everything it loads later, and the TLS certificates are loaded in the parent. They are slow and the same for every hook.

## Layer 2: hook tools without processes

- Replace the calls where every `ops` version makes them: `subprocess.run`, for known hook tool names only. Patching `ops` internals broke between 2.23 and 3.11.
- Remember secrets. Juju takes about 20 to 30 ms for each, against 0.2 ms for most other questions. A secret write clears them all, and a `--refresh` clears what was remembered about that secret. `is-leader` is never remembered, because Juju may change the answer during a hook.
- Keep remembered secrets from one hook into the next. A hook that ends well hands them back to the warm process, so the next fork starts with them. A failed hook hands back nothing, since Juju undoes its writes. Everything is forgotten at the start of `secret-changed`, `secret-rotate`, `secret-expired`, `secret-remove`, `config-changed`, `upgrade-charm`, `leader-elected` and every `-relation-departed` and `-relation-broken` hook, and once an hour, in case Juju changes a secret without telling the charm. Added with the Radarr port, where each download client cost a `secret-get` in every hook: on ck8s, three clients went from 243 ms to 127 ms, and a new revision of a client's secret reached Radarr in its `secret-changed` hook.
- Read a secret's content with one question. The public `ops` way asks twice.
- On an unknown reply, switch to the real commands for the rest of the hook and log one warning.
- **Fix from the prototype:** if a *write* was already sent, do not repeat it. Fail the hook instead, even if a library swallowed the error. Juju then discards everything the hook wrote.

## Layer 3: less noise and less repetition

- `httpx` and `httpcore` log at `WARNING`. Done in phase 3, because their URLs can contain keys.
- One HTTP client per hook, owned by the `Http` port.
- One loop per hook, however many `ops` events fire inside it. Done in phase 3.

## Waking up: `Watch`

An effect in the generic core, so any charm can react to things Juju cannot see:

```python
Watch(name="api", container="radarr", probe=HttpProbe(port=7878, path="/ping"))
Watch(name="tunnel", container="gluetun", probe=CommandProbe(command=("wget", "-q", "-T", "1", ...)))
```

- Its handler adds one Pebble service that tests every second and runs `pebble notify` **only when the answer changes**. The first answer counts as a change, which covers new pods.
- `HttpProbe` uses `curl` or `wget`, whichever the image has.
- For an `HttpProbe`, the answer includes the ID of the app's listening socket, read from `/proc/net/tcp`. An app that restarts between two tests has a new one, so it is always noticed.
- A `CommandProbe` cannot see that. Give the `Watch` the app's `restart_on` if it matters.
- It costs about 0.6% of one core.
- For charms without a container, the same idea runs as a background process in the charm container and wakes the charm with `juju-exec`.
- A notice says only "look again". Facts are always read fresh.
- Extra arguments to `pebble notify` must be `key=value`, otherwise it fails.

## Left out

- **Shorter shutdown limit, not decided.** Pods can take 30 seconds to stop, partly because of a Juju bug. When a charm patches its pod anyway, also set `terminationGracePeriodSeconds` to about 10. Never patch only for this, that would cause a restart itself. First check how long Plex and Jellyfin need with a large library.
- **Skipping repeated hooks, dropped.** After a pod restart, ten or more hooks run with the same inputs. A full pass now takes about 80 ms, so skipping would save under a second and could miss a change.

Reading in parallel was tested and dropped: it saved only 8 ms.

## Turning it on

`tools/build.py --opt` packs a charm with layers 1 and 2. Without it, the charm runs the usual `ops` way. Comparing both tells whether a bug is ours or the runtime's.

## Tests

- The same toy charm gives the same relation data, status and exit codes with and without the runtime.
- For each hook tool we use, the socket answer equals the real command's: output, errors and exit code.
- Fallbacks: no warm process, warm process killed while idle, killed during a hook, unknown protocol reply before and after a write.
- State set in one hook is not visible in the next.

## Done when

- [ ] On ck8s, a charm that does nothing takes under 30 ms per hook. **31 ms**, see below.
- [x] Every fallback test passes.
- [x] 1,000 hooks in a row leave no extra processes and no memory growth.
- [x] An app that is killed wakes its charm again, including one that restarts in under a second.
- [x] After `juju refresh`, the new code runs in the first hook.
- [x] Nothing in `genes/` or `charms/` refers to the runtime.
- [x] `phase-1-prototype/` is deleted.

## Measured on ck8s

On 2026-12-21, with Juju 3.6.28 and `ops` 3.11, `update-status` with nothing to change. Juju's own 0.2 s per hook comes on top.

| Charm | Without | With the runtime (`--opt`) |
| --- | --- | --- |
| Empty recipe | 240 ms | 31 ms |
| Toy charm | 450 ms | 80 ms |
| Toy charm, first hook of a new process | 450 ms | 314 ms |

- The empty recipe still asks Juju for the number of units and sets its status. Juju takes 8 ms for that, and starting Python for `client.py` takes 7 ms. The prototype's 11 ms was for a charm that did neither.
- In the toy charm, about half of the time is Juju answering, mostly one secret read.
- 41 hook tool calls, including failing ones, gave the same output, errors and exit code over the socket as the real commands.
- After 1,000 hooks the warm process had grown by 8 KB, to 44 MB.
- The app was killed five times. Each time the charm had finished reacting 1 to 2 seconds later.
- Not tried: Juju 4, arm64, and running for days.
