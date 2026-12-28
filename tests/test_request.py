"""A request for an album whose artist Lidarr has never imported.

The bridge imports the artist and monitors the album, but Lidarr has the last
word: a few seconds to a couple of minutes after the add, once its first
refresh and disk scan are done, ArtistScannedHandler applies the add options
(AlbumMonitoredService.SetAlbumMonitoredStatus). Added with monitor "none",
that step unmonitored every album of the artist, the requested one included,
long after the bridge had read the flag back and answered success. Ninety-five
requests were lost that way. The fake below plays that step after the bridge
has answered, with the rules Lidarr's source applies.
"""

import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import bridge  # noqa: E402

REQUESTED = "13045772-371a-470a-95da-44b7e3488224"
OTHERS = ["0b9a3e1c-0000-4000-8000-000000000001", "0b9a3e1c-0000-4000-8000-000000000002"]


class FakeLidarr:
    """Just enough of Lidarr's API for a request, plus its post-add step."""

    def __init__(self):
        self.artist = None
        self.add_options = None
        self.albums = []
        self.searches = []
        # Album ids whose search request is where Lidarr's post-add step lands.
        self.post_add_on_search = set()
        self.artist_reads_fail_after_search = False

    def get(self, url, headers=None):
        parsed = urllib.parse.urlparse(url)
        path, query = parsed.path, urllib.parse.parse_qs(parsed.query)
        if path == "/api/v1/album/lookup":
            return [{"foreignAlbumId": REQUESTED, "title": "Uptown Special",
                     # Lidarr's lookup fills in its own default for new albums.
                     "artist": {"foreignArtistId": "c3c82bdc-d9e7-4836-9746-c24ead47ca19",
                                "artistName": "Mark Ronson", "monitorNewItems": "all"}}]
        if path == "/api/v1/importlist":
            return [{"id": 1, "implementation": "CustomImport", "qualityProfileId": 1,
                     "metadataProfileId": 1, "rootFolderPath": "/music/"}]
        if path == "/api/v1/artist":
            return [dict(self.artist)] if self.artist else []
        if path == "/api/v1/album" and "foreignAlbumId" in query:
            return [dict(a) for a in self.albums if a["foreignAlbumId"] == query["foreignAlbumId"][0]]
        kind, _, item_id = path.removeprefix("/api/v1/").partition("/")
        if kind == "artist":
            if self.artist_reads_fail_after_search and self.searches:
                raise OSError("Lidarr timed out")
            return dict(self.artist)
        if kind == "album":
            return dict(next(a for a in self.albums if a["id"] == int(item_id)))
        raise AssertionError(f"unexpected GET {url}")

    def send(self, url, body, method, headers=None):
        path = urllib.parse.urlparse(url).path
        if method == "POST" and path == "/api/v1/artist":
            self.add_options = body.get("addOptions") or {}
            self.searches = []
            # AddArtistService: an artist added with monitor "none" is stored
            # unmonitored, whatever the request said.
            monitored = body.get("monitored", False) and self.add_options.get("monitor") != "none"
            self.artist = {**body, "id": 7, "monitored": monitored}
            # The first refresh lists the discography.
            for mbid, title in [(REQUESTED, "Uptown Special"), (OTHERS[0], "Version"),
                                (OTHERS[1], "Record Collection")]:
                self.list_album(mbid, title)
            self.refresh_saw_artist_monitored = monitored
            return dict(self.artist)
        if method == "PUT":
            kind, _, item_id = path.removeprefix("/api/v1/").partition("/")
            if kind == "artist":
                self.artist["monitored"] = body["monitored"]
            else:
                next(a for a in self.albums if a["id"] == int(item_id))["monitored"] = body["monitored"]
            return body
        if method == "POST" and path == "/api/v1/command":
            if body.get("name") == "AlbumSearch":
                self.searches.extend(body["albumIds"])
                if self.post_add_on_search & set(body["albumIds"]):
                    # The step runs once per add.
                    self.post_add_on_search = set()
                    self.post_add()
            return {"id": 1}
        raise AssertionError(f"unexpected {method} {url}")

    def hold_artist(self):
        """An artist Lidarr added long ago: listed, and no add pending."""
        self.send("http://lidarr/api/v1/artist", {
            "foreignArtistId": "c3c82bdc-d9e7-4836-9746-c24ead47ca19", "artistName": "Mark Ronson",
            "monitored": True, "monitorNewItems": "none", "addOptions": None}, "POST")
        self.artist["addOptions"] = None

    def list_album(self, mbid, title):
        """A refresh finding a release group: RefreshAlbumService monitors it
        when the artist's monitorNewItems is "all"."""
        self.albums.append({"id": 30 + len(self.albums), "artistId": 7, "foreignAlbumId": mbid,
                            "title": title, "monitored": self.artist.get("monitorNewItems") == "all"})

    def post_add(self):
        """ArtistScannedHandler, once the bridge has long since answered."""
        options = self.add_options
        wanted = options.get("albumsToMonitor") or []
        # RefreshEntityServiceBase saves the artist it loaded when the refresh
        # began, so the flag the add stored comes back.
        self.artist["monitored"] = self.refresh_saw_artist_monitored
        if wanted:
            for album in self.albums:
                album["monitored"] = album["foreignAlbumId"] in wanted
        elif options.get("monitor") == "none":
            for album in self.albums:
                album["monitored"] = False
        elif options.get("monitor") != "all":
            raise AssertionError(f"monitor {options.get('monitor')!r} is not modelled here")
        # ArtistScannedHandler.RemoveAddOptions comes last: once the API stops
        # showing them, the albums have already been set.
        self.artist["addOptions"] = None


@pytest.fixture
def lidarr(monkeypatch, tmp_path):
    fake = FakeLidarr()
    monkeypatch.setattr(bridge, "_get_json", fake.get)
    monkeypatch.setattr(bridge, "_send_json", fake.send)
    monkeypatch.setattr(bridge, "LIDARR_API_KEY", "test")
    monkeypatch.setattr(bridge, "LIDARR_IMPORTLIST_ID", "1")
    monkeypatch.setattr(bridge, "REQUESTED_PATH", str(tmp_path / "requested.json"))
    real_sleep = time.sleep
    monkeypatch.setattr(bridge.time, "sleep", lambda seconds: real_sleep(0.001))
    monkeypatch.setattr(bridge, "REASSERT_SECONDS", 5)
    yield fake
    # A request leaves a thread watching the add; it must not outlive this
    # fake and start reading the next test's.
    settle()


def settle():
    """Wait for the work a request leaves running after it has answered."""
    for thread in threading.enumerate():
        if thread.name.startswith("reassert-"):
            thread.join(timeout=10)


def request(mbid):
    server = ThreadingHTTPServer(("127.0.0.1", 0), bridge.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/request",
                                     data=json.dumps({"mbid": mbid}).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.load(resp)
    finally:
        server.shutdown()
        server.server_close()


def test_the_requested_album_is_still_monitored_after_lidarr_finishes_adding_the_artist(lidarr):
    status, answer = request(REQUESTED)
    assert (status, answer["requested"]) == (200, "Uptown Special")

    lidarr.post_add()

    requested = next(a for a in lidarr.albums if a["foreignAlbumId"] == REQUESTED)
    assert requested["monitored"] is True
    # Lidarr's missing list only holds albums of monitored artists.
    assert lidarr.artist["monitored"] is True


def test_a_request_never_monitors_the_rest_of_the_discography(lidarr):
    request(REQUESTED)

    lidarr.post_add()

    assert [a["foreignAlbumId"] for a in lidarr.albums if a["monitored"]] == [REQUESTED]
    assert lidarr.add_options.get("searchForMissingAlbums") is False


def test_albums_lidarr_lists_later_are_not_monitored_for_a_requested_artist(lidarr):
    request(REQUESTED)
    lidarr.post_add()

    # A later refresh finds a release group that was not listed before: a
    # back-catalogue addition, or a profile widened to more release types.
    lidarr.list_album("0b9a3e1c-0000-4000-8000-000000000003", "Here Comes the Fuzz")

    assert [a["foreignAlbumId"] for a in lidarr.albums if a["monitored"]] == [REQUESTED]


def test_a_second_album_asked_for_before_lidarr_finishes_adding_the_artist_stays_monitored(lidarr):
    # One click after another on the same new artist: the panel's usual burst.
    first, _ = request(REQUESTED)
    second, _ = request(OTHERS[0])
    assert (first, second) == (200, 200)

    lidarr.post_add()
    settle()

    assert {a["foreignAlbumId"] for a in lidarr.albums if a["monitored"]} == {REQUESTED, OTHERS[0]}
    assert lidarr.artist["monitored"] is True


def test_an_album_whose_artist_add_finishes_while_it_is_being_requested_stays_monitored(lidarr):
    request(REQUESTED)
    album = next(a for a in lidarr.albums if a["foreignAlbumId"] == OTHERS[0])
    # The post-add step lands inside the second request, after its album was
    # monitored and read back.
    lidarr.post_add_on_search = {album["id"]}

    status, _ = request(OTHERS[0])
    settle()

    assert status == 200
    assert album["monitored"] is True


def test_a_request_for_an_artist_lidarr_already_holds_answers_success_once_its_work_is_done(lidarr):
    lidarr.hold_artist()
    album = next(a for a in lidarr.albums if a["foreignAlbumId"] == REQUESTED)
    # Lidarr stops answering just after the search went out.
    lidarr.artist_reads_fail_after_search = True

    status, answer = request(REQUESTED)

    assert (status, answer["requested"]) == (200, "Uptown Special")
    assert album["monitored"] is True
    assert lidarr.searches == [album["id"]]
