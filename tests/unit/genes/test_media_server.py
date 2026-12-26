# Copyright 2025 The Charmarr Project
# See LICENSE file for licensing details.

from typing import Any

from arrna import Identity, Peer, Peers
from arrna.testing import App
from genes import media_server
from genes.media_manager.facts import MediaManagerData
from genes.media_server.decide import libraries, offer
from genes.media_server.facts import Library, MediaServerData, TranscodingSettings

ME = Identity(
    app="plex",
    model="media",
    unit="plex/0",
    leader=True,
    planned_units=1,
    service_host="plex.media.svc.cluster.local",
)


def manager(name: str, kind: str, *folders: str, variant: str = "standard") -> Peer[Any]:
    data = MediaManagerData(
        api_url=f"http://{name}:7878",
        api_key_secret_id="secret:1",
        manager=kind,
        instance_name=name,
        quality_profiles=[],
        root_folders=list(folders),
        variant=variant,  # type: ignore[arg-type]
    )
    return Peer(app=name, data=data)


def test_a_library_per_root_folder_named_for_what_it_holds() -> None:
    peers = Peers(
        ready=(
            manager("sonarr-anime", "sonarr", "/data/media/anime", variant="anime"),
            manager("radarr", "radarr", "/data/media/movies"),
            manager("radarr-4k", "radarr", "/data/media/movies-4k", variant="4k"),
            manager("sonarr", "sonarr", "/data/media/tv"),
        )
    )

    assert libraries(peers).libraries == (
        Library(name="Anime", kind="shows", path="/data/media/anime"),
        Library(name="Movies", kind="movies", path="/data/media/movies"),
        Library(name="Movies (4K)", kind="movies", path="/data/media/movies-4k"),
        Library(name="TV Shows", kind="shows", path="/data/media/tv"),
    )


def test_a_folder_two_managers_share_is_one_library() -> None:
    peers = Peers(
        ready=(
            manager("radarr", "radarr", "/data/media/movies"),
            manager("radarr-2", "radarr", "/data/media/movies"),
        )
    )

    assert [lib.path for lib in libraries(peers).libraries] == ["/data/media/movies"]


def test_the_offer_shares_the_admin_login_only_when_given() -> None:
    plex = offer(ME, server="plex", port=32400)
    jellyfin = offer(ME, server="jellyfin", port=8096, credential="admin")

    assert plex.secrets == {}
    data = MediaServerData.model_validate(plex.values)
    assert (data.name, data.api_url) == ("plex", "http://plex.media.svc.cluster.local:32400")
    assert jellyfin.secrets == {"credentials_secret_id": "admin"}


def pod(app: App) -> tuple[list[str], list[str]]:
    spec = app.fakes.kube.objects["StatefulSet", "plex"]["spec"]["template"]["spec"]
    container = next(c for c in spec["containers"] if c["name"] == "plex")
    volumes = [v["name"] for v in spec.get("volumes") or []]
    return volumes, [m["mountPath"] for m in container.get("volumeMounts") or []]


def test_the_gpu_is_in_the_pod_only_while_the_option_is_on() -> None:
    app = App("plex", [media_server.transcoding(containers=("plex",))], containers=("plex",))
    app.settings[TranscodingSettings] = TranscodingSettings(hardware_transcoding=True)
    app.run()
    assert pod(app) == (["dev-dri"], ["/dev/dri"])

    app.settings[TranscodingSettings] = TranscodingSettings(hardware_transcoding=False)
    app.run()
    assert pod(app) == ([], [])


def test_without_the_option_a_pod_that_never_had_the_gpu_is_left_alone() -> None:
    app = App("plex", [media_server.transcoding(containers=("plex",))], containers=("plex",))

    assert not app.run().pod_outdated
