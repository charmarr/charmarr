# Phase 6: remaining charms

**Suggested model:** Sonnet 5.5: repeats a proven pattern. Have Opus 5.5 review qBittorrent and SABnzbd, because of the VPN leak risk.

**Goal:** port nine charms, one PR each into `epic/arrna-framework`, following the same steps.

**Needs:** the frozen contract from phase 5. Examples: `charms/radarr-k8s`, `charms/gluetun-k8s`, `charms/charmarr-storage-k8s`.

## In one minute

- A **fact** is something known. A **gene** is a set of functions over facts.
- `derive` and `decide` are pure. `observe` only reads. Handlers write through ports.
- A function whose input is unknown does not run. Do not write "not ready" checks.
- Handlers read first, write only differences, try once and never sleep.
- A missing effect means "leave alone". Removal is explicit.
- Juju wins over changes made in a web UI, for everything Juju models.

## Rules

1. **Do not change `arrna/`.** If a charm does not fit, stop and report what is missing.
2. Reuse existing genes. If one almost fits, add an argument. Do not copy it.
3. Keep relation, storage, secret label, config option and action names identical, except the Istio ones below.
4. Do not fix unrelated bugs. List them in the PR.

## Steps for each charm

1. Read its `charm.py`. List every relation, file, service, API call, secret, action and status message.
2. Rewrite its unit tests to fake only HTTP, Kubernetes and Pebble. Green on the old code. Commit.
3. Write the recipe, and new genes only where needed. Move code from `charmarr-lib` into the gene.
4. Remove Istio: `service-mesh`, `require-cmr-mesh`, `provide-cmr-mesh`, `istio-ingress-route`, and the options `ingress-path` and `ingress-port`. Update the charm's Terraform module.
5. Delete the old code.

**A port is done when:**

- [ ] the tests from step 2 pass on the new code
- [ ] a second run writes nothing
- [ ] the manifest check is green
- [ ] the charm no longer imports `charmarr_lib`
- [ ] a locally packed charm deploys, and upgrades from `latest/edge`, on ck8s

## Order and notes

### 1. Sonarr
Radarr's recipe with other arguments. If it needs new gene code, Radarr's genes are wrong: stop and report.

### 2. Prowlarr
- New: `applications` (connections to the arrs) and `flaresolverr_client`.
- Prowlarr stores its own API key inside every indexer it pushed to the arrs, so a new key needs a forced sync: `Once(inputs=(api_key,))`. It replaces the marker file. `sync-indexers` reruns it.
- Updating the FlareSolverr proxy sometimes returns 400. Today it retries, then deletes and recreates. Try once, then recreate, without sleeping.
- Drop the mesh label workaround.

### 3. qBittorrent
- **Safety:** without a VPN relation the app must not run unless `unsafe-mode=true`. Make this a derived fact, `EgressAllowed`, that returns `Blocked`. **Both** the service and `vpn_client` must depend on it. If only the service did, removing the relation would take away the kill switch while the app keeps running, and leak traffic. Test exactly this case.
- Turn the kill switch on (`killswitch=True`).
- Credentials are a username and password, label `credentials`.
- The config stores a password hash with a **random salt**, so a newly built config never equals the old one. Verify the stored hash against the password, and write only if it does not match.
- Also: categories, and preferences set through the API.

### 4. SABnzbd
- Same safety rule and kill switch as qBittorrent.
- The INI file also holds the user's Usenet servers. Edit it, never replace it.

### 5. FlareSolverr
The smallest charm: service, ports and one published URL.

### 6. Plex
- The claim token comes from the user and is used once. Without it, the charm stays waiting. `force-reclaim` stays an action.
- New: `hardware_transcoding`, `media_server`, `libraries`.
- Temporary directories need the right owner before start.

### 7. Jellyfin
- First-run setup is several API calls in order. Keep it as **one** handler. Save the admin credentials before the wizard runs, so an interrupted setup can continue.
- Read `/Startup/User` before posting to it. Creating a library twice creates two.
- The API key is made by Jellyfin, so `create` asks the app for it. On rotation it uses the old key to log in, so it still works if the admin password was changed.
- If a person already completed the wizard, keep today's warning and manage no libraries.
- `media-server` publishes only once the credentials exist.
- `system.xml` must belong to the app user, or Jellyfin does not start.

### 8. Seerr
- Seerr writes its own API key at first start. Its `create` function returns that key the first time and a random one on rotation. Afterwards Juju owns the key and overwrites changes.
- Setup against Jellyfin is one handler. Setup against Plex stays manual.
- If Seerr was set up against another media server, return `Blocked` with a clear message. It cannot be switched.
- A chosen default profile is a user preference. Never overwrite it.
- `import-config` stays a plain `ops` action.

### 9. Crowsnest
- No container. It runs a local HTTP process, so use the `Process` port.
- Polling the other charms is `observe`. One attempt per peer with a short timeout, and an unreachable peer is a normal result.
- `_build_aggregate_graph` splits into fetching and one pure function. Test the pure part with today's cases, including cross-model names.
- Runs on every unit, but only the leader publishes the SLO catalogue.
- Start the process in its own session, or it dies with the hook.

## Done when

- [ ] All nine are merged into `epic/arrna-framework`.
- [ ] The full stack deploys on ck8s from locally packed charms and goes active.
- [ ] The real-image job is green. Once every charm is ported, a PR job starts each app's image from its `charmcraft.yaml` in a container runtime, without Juju or Kubernetes, and runs the charm's real handlers against it: for Radarr, write `config.xml`, start, add a client, remove it, rotate the key and run Recyclarr. A second run must write nothing, which the fakes cannot show: Radarr masks stored secrets, and the fakes did not. It runs when the handlers or an image version change.
