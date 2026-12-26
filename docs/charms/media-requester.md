# Media Requester

## Seerr

The Seerr charm (`seerr-k8s`) manages [Seerr](https://seerr.dev/) in your Charmarr stack. Seerr is where users request movies and TV shows. It's the successor to Overseerr and Jellyseerr, maintained as a single unified project upstream.

### Relations

The charm talks to other charms to figure out how to set up Seerr. The order in which these connections happen doesn't matter - the charm sorts it out.

| Connects To | Interface | What It Learns |
|-------------|-----------|----------------|
| **Radarr/Sonarr** | `media-manager` | API URL, quality profiles, root folders. Configures them automatically in Seerr. |
| **Plex/Jellyfin** | `media-server` | Which server it is, its URL, and for Jellyfin the administrator credentials. Allows Seerr to talk to the media server. |
| **Ingress** | `ingress` | Enables external access to Seerr |

The charm aggressively reconciles Radarr/Sonarr servers. If you manually add a server in Seerr that isn't a Juju relation, it gets deleted. Charms are declarative and Charmarr is designed to ✨just work✨.

### Lifecycle

With Jellyfin, the charm runs the setup wizard itself and no user step is left:

```mermaid
sequenceDiagram
    participant SC as Seerr Charm
    participant Seerr as Seerr App
    participant JF as Jellyfin Charm
    participant RC as Radarr/Sonarr

    SC->>Seerr: Start
    Seerr-->>SC: API key

    JF-->>SC: Server URL + admin credentials
    SC->>Seerr: Sign in to Jellyfin, creating the admin account
    SC->>Seerr: Enable every Jellyfin library for sync
    SC->>Seerr: Finalise setup
    Seerr-->>SC: Ready

    RC-->>SC: API URLs, profiles, folders
    SC->>Seerr: Configure Radarr/Sonarr servers
```

With Plex, the wizard is still yours to run:

```mermaid
sequenceDiagram
    participant SC as Seerr Charm
    participant Seerr as Seerr App
    participant RC as Radarr/Sonarr
    participant User

    SC->>Seerr: Start
    Seerr-->>SC: API key
    Note over SC: Waits for web UI setup

    User->>Seerr: Complete web UI setup (manual)
    Seerr-->>SC: Ready

    RC-->>SC: API URLs, profiles, folders
    SC->>Seerr: Configure Radarr/Sonarr servers
```

!!! note
    Plex setup cannot be automated: the OAuth login is what creates the Seerr admin account, so the charm waits for you to complete it before configuring Radarr/Sonarr. Jellyfin has no such constraint, because Seerr accepts a plain username and password. See [Post-Deploy](../setup/post-deploy.md#3-seerr-setup) for details.

The bootstrap is idempotent and resumable. If Seerr is unreachable or Jellyfin has no libraries yet, the charm retries on the next event and picks up wherever it stopped.

Seerr stays bound to the Jellyfin it was set up against. If that Jellyfin is redeployed with fresh storage, it comes back as a different server with a new administrator, so the charm goes Blocked and asks you to remove Seerr with its storage and deploy it again. A Jellyfin that is only restarting does not block Seerr.

### Configuration

See [seerr-k8s on Charmhub](https://charmhub.io/seerr-k8s) for all options.

## Overseerr (deprecated)

!!! warning
    Upstream Overseerr has merged with Jellyseerr into Seerr. The
    `overseerr-k8s` charm is in maintenance mode and will be removed in
    a future release. New deployments should use Seerr above. To move an
    existing Overseerr deployment, see the
    [migration runbook](../migration/overseerr-to-seerr.md).

The Overseerr charm (`overseerr-k8s`) manages [Overseerr](https://overseerr.dev/) in your Charmarr stack. Overseerr is where users request movies and TV shows.

### Relations

The charm talks to other charms to figure out how to set up Overseerr. The order in which these connections happen doesn't matter. The charm sorts it out.

| Connects To | Interface | What It Learns |
|-------------|-----------|----------------|
| **Radarr/Sonarr** | `media-manager` | API URL, quality profiles, root folders. Configures them automatically in Overseerr. |
| **Plex** | `media-server` | Allows Overseerr to talk to Plex |
| **Ingress** | `istio_ingress_route` | Enables external access to Overseerr |

The charm aggressively reconciles Radarr/Sonarr servers. If you manually add a server in Overseerr that isn't a Juju relation, it gets deleted. Charms are declarative and Charmarr is designed to ✨just work✨.

### Lifecycle

```mermaid
sequenceDiagram
    participant OC as Overseerr Charm
    participant Overseerr as Overseerr App
    participant RC as Radarr/Sonarr
    participant User

    OC->>Overseerr: Start
    Overseerr-->>OC: API key
    Note over OC: Waits for web UI setup

    User->>Overseerr: Complete web UI setup (manual)
    Overseerr-->>OC: Ready

    RC-->>OC: API URLs, profiles, folders
    OC->>Overseerr: Configure Radarr/Sonarr servers
```

!!! note
    The web UI setup cannot be automated. The charm waits for the user to complete it before configuring Radarr/Sonarr. See the [track 1 post-deploy guide](https://charmarr.tv/en/track-1/setup/post-deploy/) for the Overseerr setup steps.

### Configuration

See [overseerr-k8s on Charmhub](https://charmhub.io/overseerr-k8s) for all options.
