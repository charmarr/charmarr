# Phase 3b: fast runtime

**Suggested model:** Opus 5.5: process handling and an undocumented protocol.

**Goal:** every charm built with ArrNA is fast without doing anything for it. No gene, recipe or `charm.py` mentions this runtime.

**Needs:** `arrna/juju/` from phase 3, the numbers in `phase-1-findings.md`, and the working prototype in `phase-1-prototype/`.

## The idea

Juju starts a fresh Python for every event, and `ops` starts a new process for every question it asks Juju. Most of a hook is that overhead. The runtime removes it in three layers. **Each layer falls back to normal behaviour if it fails.**

```text
arrna/juju/runtime/
  dispatch       shell script, put into every charm by tools/build.py
  client.py      hands the hook to the warm process
  warm.py        preloads the charm, forks once per hook
  hooktools.py   talks to Juju's socket directly
```

## Layer 1: the warm process

- `dispatch` runs `client.py`, which sends the environment and its stdin, stdout and stderr to the warm process over a Unix socket. The warm process forks, the child runs the hook, and the exit code comes back.
- **No warm process?** Run the hook the normal way and start one in the background for the next hook.
- **The warm process died after taking the hook?** Exit with an error so Juju retries. Never run the same hook twice silently.
- The parent only imports. It never reads config, relations or secrets, and starts no threads, so nothing can leak from one hook into the next.
- The socket has mode `0600`. Its name contains the charm directory's hash, so new code never meets an old process.
- `client.py` uses only built-in modules and runs with `python3 -I -S`. A compiled client saved just 8 ms and would need a build per architecture.
- Import `httpx` and create the TLS context in the parent. Both are slow and the same for every hook.

## Layer 2: hook tools without processes

- Replace the calls where every `ops` version makes them: `subprocess.run`, for known hook tool names only. Patching `ops` internals broke between 2.23 and 3.11.
- Remember answers to reads for the length of one hook. A secret write clears them.
- On an unknown reply, switch to the real commands for the rest of the hook and log one warning.
- **Fix from the prototype:** if a *write* was already sent, do not repeat it. Fail the hook instead.

## Layer 3: less noise and less repetition

- `httpx` and `httpcore` log at `WARNING`. Done in phase 3, because their URLs can contain keys.
- One HTTP client per hook, owned by the `Http` port.
- One loop per hook, however many `ops` events fire inside it. Done in phase 3.

## Waking up: `Watch`

An effect in the generic core, so any charm can react to things Juju cannot see:

```python
Watch(key="api", container="radarr", probe=HttpProbe(port=7878, path="/ping"))
Watch(key="tunnel", container="gluetun", probe=CommandProbe(command=("wget", "-q", "-T", "1", ...)))
```

- Its handler adds one Pebble service that tests every second and runs `pebble notify` **only when the answer changes**. The first answer counts as a change, which covers new pods.
- `HttpProbe` uses `curl` or `wget`, whichever the image has.
- The watcher restarts with the app: it carries the same `restart_on` values.
- For charms without a container, the same idea runs as a background process in the charm container and wakes the charm with `juju-exec`.
- A notice says only "look again". Facts are always read fresh.
- Extra arguments to `pebble notify` must be `key=value`, otherwise it fails.

## Two more ideas, only if they measure well

- **Shorter shutdown limit.** Pods can take 30 seconds to stop, partly because of a Juju bug. When a charm patches its pod anyway, also set `terminationGracePeriodSeconds` to about 10. Never patch only for this, that would cause a restart itself. First check how long Plex and Jellyfin need with a large library.
- **Skip repeated hooks.** After a pod restart, ten or more hooks run with the same inputs. If a full pass succeeded within the last few seconds and nothing from Juju changed, exit early. `update-status`, `pebble-ready` and notices always run a full pass.

Reading in parallel was tested and dropped: it saved only 8 ms.

## Turning it off

`tools/build.py --plain` packs a charm without layers 1 and 2. Use it to find out whether a bug is ours or the runtime's.

## Tests

- The same toy charm gives the same relation data, status and exit codes with the runtime and with `--plain`.
- For each hook tool we use, the socket answer equals the real command's: output, errors and exit code.
- Fallbacks: no warm process, warm process killed while idle, killed during a hook, unknown protocol reply before and after a write.
- State set in one hook is not visible in the next.

## Done when

- [ ] On ck8s, a charm that does nothing takes under 30 ms per hook.
- [ ] Every fallback test passes.
- [ ] 1,000 hooks in a row leave no extra processes and no memory growth.
- [ ] An app that is killed wakes its charm again, including one that restarts in under a second. If the watcher misses that, start the test together with the app, which is proven.
- [ ] After `juju refresh`, the new code runs in the first hook.
- [ ] Nothing in `genes/` or `charms/` refers to the runtime.
- [ ] `phase-1-prototype/` is deleted.
