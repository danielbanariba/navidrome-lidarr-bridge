# navidrome-lidarr-bridge

Star an artist in Navidrome and Lidarr starts monitoring them. Open an artist
page and the albums you are missing appear greyed out in the grid, each with a
button that asks Lidarr to go find it — and the ones you already hold in a lossy
format carry a badge saying so, with a button that asks for a better copy.

![Architecture](docs/architecture.png)

The loop closes on its own: what Lidarr imports lands inside Navidrome's own
music folder, so the album is indexed and stops being missing without anyone
touching anything.

## Quick start

1. Copy `.env.example` to `.env` and fill in the Navidrome credentials and the
   Lidarr API key.
2. Add the service to the compose file that already runs Lidarr — see
   `docker-compose.example.yml` — and bring it up.
3. In Lidarr, add an import list of type **Custom List** pointing at
   `http://navidrome-lidarr-bridge:8687/artists.json`, with the quality profile
   and root folder you want new artists to use.
4. Install a panel in Navidrome — see
   [The panel inside Navidrome](#the-panel-inside-navidrome).

Star an artist and it appears in Lidarr within `REFRESH_SECONDS`.

## Why a name→id lookup step

Lidarr's `CustomImport` accepts only MusicBrainz ids:

```json
[{"MusicBrainzId": "24e1b53c-3085-4581-8472-0b0088d2508c"}]
```

Libraries tagged without MusicBrainz fields therefore need every starred artist
resolved by name first. The bridge asks Lidarr's own `/api/v1/artist/lookup`,
so the id it emits is exactly the one Lidarr uses when adding the artist.

## Ambiguity is settled by the library, not by a coin toss

Ten different artists are called "Delirium". Picking the first would silently
monitor the wrong discography, and asking the user to pick is just handing the
problem back.

But unrelated bands sharing a name do not share a back catalogue. Holding
`Abismo` and `Los signos del Fauno` identifies exactly one of those ten — the
Honduran metal band — and nothing else comes close. So each candidate's
discography is fetched from MusicBrainz and compared against what the library
already holds; the one that overlaps wins.

![How the band is identified](docs/identity.svg)

**Being the only match is not the same as being the right band.** That check
first ran only when several artists shared a name, so a single match was taken
on trust — and exactly one artist in MusicBrainz is called "Nihilismo", a punk
band that shares not one album with the four under that name here. It was
accepted without question and the panel offered eight of its records.

A lone candidate is now checked like any other. The check is a veto rather than
a requirement: a catalogue that cannot be read, or that lists nothing at all,
proves nothing and lets the match stand, because an artist MusicBrainz happens
not to cover must not stop resolving.

Titles are compared with one rule, in one place. When identification and the
missing list answered "does the library have this?" differently, `Raping Uranus`
in the catalogue and `Raping Uranus: The Lost Tracks Of Alien Fucker` on disk
counted as owned by one and unknown to the other — and that artist, correctly
matched, read as a stranger.

A tie is not an answer either: if two catalogues match equally well, the library
cannot tell them apart, and the name is left unresolved. So is a name where
nothing matches at all, and one that everything contradicts. Those appear on
`/status` with every candidate and what each had in common, so the pin is an
informed one:

```json
{
  "unresolved": {
    "Delirium": {
      "reason": "ambiguous: 6 artists share this name",
      "candidates": [
        {"mbid": "03a6ea55-...", "disambiguation": "Italian progressive rock band"},
        {"mbid": "a76754ec-...", "disambiguation": "Dutch punk band"}
      ]
    }
  }
}
```

Pin the right one in `overrides.json` inside the state volume:

```json
{"Delirium": "03a6ea55-25e8-4d03-a98b-ba0f2ccb4ca5"}
```

Overrides are merged when the feed is published and never written into
`resolved.json`, so editing or deleting an entry takes effect on the next sync.
A value that is not a MusicBrainz id is refused and reported on `/status`
instead of being handed to Lidarr.

A name that cannot be resolved is retried with exponential backoff (starting at
`REFRESH_SECONDS`, capped by `MAX_BACKOFF_SECONDS`) rather than on every pass,
because `/artist/lookup` reaches the rate-limited `api.lidarr.audio`. When
Navidrome already carries a MusicBrainz tag for a starred artist, the bridge
uses it directly and skips the lookup entirely.

## Pushing the change to Lidarr

`CustomImport` declares `MinRefreshInterval = 6h`, so the scheduled
`ImportListSync` reads the list at most every six hours no matter how often it
runs — star an artist and it sits there, with Lidarr logging `No list items to
process` while the feed already serves it.

So whenever the published set changes, the bridge posts an `ImportListSync`
command carrying `definitionId`. That takes Lidarr's single-list path, which
fetches immediately instead of consulting the interval.

The set it last pushed is persisted, so a restart is not mistaken for a change.
A push that fails is logged and reported on `/status` but never fails the sync:
Lidarr still picks the change up on its own six-hour refresh.

## Endpoints

| Path              | Purpose                                             | Status                                |
|-------------------|-----------------------------------------------------|---------------------------------------|
| `/artists.json`   | the list Lidarr consumes (also served at `/`)       | `503` until the first successful sync |
| `/status`         | last sync, counts, unresolved names + candidates    | `503` when the last sync failed       |
| `/sync`           | force a refresh now (`GET` or `POST`)               | `500` if that refresh fails           |
| `/missing?id=`    | what an artist is missing, and what is held, by Navidrome artist id | `502` if either service is unreachable |
| `/request`        | `POST {"albumId"\|"mbid"}` — monitor it and search   | `400` on a malformed body or mbid, `502` if Lidarr cannot be reached or will not carry the album |
| `/importable?artist=` | whether Lidarr's metadata server carries this artist at all (also `?mbid=` for one release group) | `400` on a malformed id; never `false` on a failed lookup — it answers `{"importable": true, "unknown": true}` |
| `/reap`           | drop downloads that have stopped moving (`GET` or `POST`) | `502` if Lidarr's queue cannot be read |
| `/panel.user.js`  | the userscript that draws the panel in Navidrome    | `404` if the file is missing          |

`/missing` answers with two lists. `missing` is the gap — studio albums the
library does not hold — and `held` is everything it does, each entry carrying
the Lidarr album id, the MusicBrainz release-group id, the Navidrome album id it
was paired with, and whether it has already been requested. A caller can then
badge a lossy copy and offer to improve it without asking a second question.

`/request` takes either a Lidarr album id or a MusicBrainz release-group id.
Lidarr stores that release-group id as `foreignAlbumId`, so a caller that
already speaks MusicBrainz — as any MusicBrainz-driven panel does — needs no
translation step.

An album whose artist Lidarr has never imported is still requestable: Lidarr
resolves a release-group id to its artist even for artists it does not hold, so
the bridge imports that artist and carries on rather than sending the caller
away to add it first. Only the one album that was actually asked for is
monitored — added the usual way, a single click would queue the entire
discography.

That last step has an order to it, and Lidarr has the last word. The add options
are not applied when the artist is added but once its first refresh and disk
scan are done — on this library anywhere from a second to almost two minutes
later, long after the bridge has monitored the album, read the flag back and
answered. Added with `monitor: none`, that step unmonitored every album of the
artist, the requested one included, and Lidarr also stores an artist added with
`none` as unmonitored, which keeps all its albums off the missing list.
Ninety-five requests were lost that way before anyone noticed. So the artist is
added monitored, with `albumsToMonitor` naming the requested release group: when
the step runs it monitors exactly that album and unmonitors the rest, whatever
the rule. The rule is `monitor: unknown`, which does nothing on its own and,
unlike `none`, leaves the artist monitored. The artist also gets
`monitorNewItems: none`, so a release group Lidarr lists later is not wanted
just because the artist is monitored now.

That list can only name the album whose request added the artist, and the panel
is used one click after another: sixteen albums of one new band in eighteen
seconds. Every album requested after the first, while Lidarr is still adding
the artist, is monitored, searched and answered for, and then unmonitored by the
same step. So a request whose artist still shows `addOptions` leaves a thread
watching them; once they are gone, the step is done, and the thread monitors the
album and the artist again and searches the album once more. It gives up after
`REASSERT_SECONDS` (600 by default) and logs that the album may need monitoring
by hand.

The bridge still monitors the artist and then the album itself, for an artist
Lidarr already holds: Lidarr accepts a write monitoring an album whose artist is
unmonitored, and then silently drops the flag. Profiles and root folder for the
new artist are read from the import list, so a requested artist lands exactly
where a starred one would.

## The panel inside Navidrome

Navidrome exposes no UI extension point — the eight plugin capabilities are
metadata, lifecycle, lyrics, scheduler, scrobbler, sonicsimilarity, taskworker
and websocket, and none of them renders anything. `ui/src/plugin/` is the admin
screen *for* plugins, not an extension point. So the panel is injected, and
there are two ways to do it.

**A userscript.** [navidrome-missing-albums-userscript][mau] reads the full
discography from MusicBrainz, greys out the albums you do not have inside
Navidrome's own grid, and puts a request button over each cover — it probes this
bridge and only draws the button when it answers. Install it in Tampermonkey or
Violentmonkey; it self-updates. The `/panel.user.js` served by this bridge is a
simpler alternative that draws a floating card instead.

[mau]: https://github.com/danielbanariba/navidrome-missing-albums-userscript

**An nginx front.** `nginx/navidrome-panel.conf` proxies Navidrome and injects
the panel into the HTML with `sub_filter`, so every browser and phone gets it
with nothing installed. Navidrome keeps serving its own port untouched.

Both draw over the page rather than into it: Navidrome is a React app and would
drop an injected child on its next render. The userscript hangs its button on
the tile wrapper rather than the cover container, because that container carries
`grayscale` and reduced `opacity` and children inherit both — the cover is meant
to look faded, the button is not.

### Discogs decides what the discography is

Lidarr can only ever act on what MusicBrainz knows, because every id it stores
is a MusicBrainz id. That does not make MusicBrainz the authority on what a band
released. For one Honduran metal band here, MusicBrainz lists seven albums and
Discogs lists ten — including the 2017 record already sitting in the library.

So the missing list is Lidarr's catalogue, widened by whatever Discogs adds.
Anything only Discogs knows is marked `requestable: false`: Lidarr has no id for
it and cannot fetch it, but a record you did not know existed is worth naming
even when nothing can go and get it.

Finding the artist on Discogs is the same trick as before, and it works better
there. Discogs lists 326 artists called "Delirium", so asking by name is
hopeless — but asking for one of their records is not. A release title that
returns a single hit has identified the band, because no other band by that name
put out a record by that title.

Read access needs no OAuth: key and secret go in a header, which also lifts the
rate limit from 25 requests a minute to 60. Both are optional.

### Why "missing" is not Lidarr's own count

Lidarr only sees its own root folder. A library organised anywhere else reads
as entirely missing — for one artist here Lidarr reported 13 missing albums
while 11 of them sat in the library in FLAC. So `/missing` diffs Lidarr's
discography against what Navidrome actually holds, and Navidrome wins.

Titles are compared with case, punctuation, accents and parenthesised edition
notes stripped, since one side reports file tags and the other reports
MusicBrainz. Abbreviations are folded too — `M.` and `Mr`, `St.` and `Saint`,
`&` and `and` — because a difference of one character is not a different record,
and `Mr Patate` on disk against `M. Patate` in the catalogue had one album
listed as both owned and missing at the same time.

A bracketed group counts as an edition note only when it stands on its own. One
written inside a word is part of the title: stripping it turned `Pussy(De)Luxe`
into `pussy luxe` while the same record spelled `Pussy De Luxe` became `pussy de
luxe`, so one album appeared twice in the missing list and was offered for
download twice.

Splits are compared without regard to order, and only splits. Two acts share the
sleeve and no two catalogues write them the same way — the library here holds
`Mizar vs Spasm` where MusicBrainz has `Spasm / Mizar`, the same record reversed
— so the slash survives normalisation as the word it means and a title naming
more than one act is compared as an unordered set of parts. An ordinary album is
never compared that way: matching without regard to order is looser than
matching by string, and it is safe only where the order carries no meaning.

That also collapses a `(Live)` variant onto the studio album of the same name,
which can hide a live release — the safe direction, since the cost is a missing
suggestion rather than re-downloading something already owned.

Pairing runs once, exactly, and one-to-one. The prefix rule that lets
`Raping Uranus: The Lost Tracks Of Alien Fucker` satisfy plain `Raping Uranus`
is greedy, and greed across two genuinely different records is dangerous:
MusicBrainz files Ultra Vomit's 1999 demo as `Ultra Vomit`, which is a prefix of
their 2024 album `Ultra Vomit et le pouvoir de la puissance`. On a single pass
the demo claimed the album, and a request from that cover would have gone
looking for the wrong record. Exact titles take their copy first, no copy is
claimed twice, and each answer carries the Navidrome album id it was paired
with — so the browser never has to match titles a second time.

`/artists.json` answers `503` rather than an empty `200` while Navidrome has
never been reached: an empty list means "nothing is starred", which is a very
different statement from "the source is down". `/status` drives the container
`HEALTHCHECK`, so a service whose syncs keep failing reports `unhealthy`
instead of looking fine forever.

### Owning an album is not the same as being done with it

A missing album is easy to see: there is a gap in the grid. A record held as a
160 kbps rip looks exactly like a record held in 24-bit FLAC, so nobody ever
goes looking for a better copy of it — the shelf gives no reason to.

So `/missing` names the albums the library *does* hold as well, with the Lidarr
id needed to act on each one. The panel puts a small badge on any cover whose
files are lossy — `MP3 192`, `MP3 320` — and a button over it that asks for a
lossless copy. Nothing is promised: if a better release turns up it replaces the
old one, and if it does not, the copy already there is untouched.

Whether the button appears is a question of catalogue, not of quality. Lidarr
can only act on an album it holds an id for, and its metadata profile decides
what it holds. The default profile allows one primary type and one secondary —
studio albums — so a demo, an EP or a live set sitting in the library in 160 kbps
was invisible to it: the badge appeared, correctly, and there was nothing to
press. Widening the profile to every type fixes that, and the missing list
filters instead, so a single is catalogued and can carry a badge without ever
being reported as a gap.

Widening a profile is not free, and the order matters. Lidarr monitors newly
discovered albums according to each artist's `monitorNewItems`, so a wider
profile on `all` would have monitored an entire back catalogue at once. Setting
every artist to `new` first means only genuinely future releases are picked up
automatically, and everything the widening reveals lands unmonitored — visible,
badgeable, and downloaded only when somebody presses the button.

### Lidarr chasing what is already on the shelf

Lidarr only sees its own root folder, so a library organised anywhere else is
invisible to it. Every album it catalogues and finds no file for reads as
missing, and it keeps searching indexers for it — forever. On this library that
was eighty-six of a hundred and forty-six wanted albums: fifty-nine per cent of
the work spent hunting music that was never gone.

```
tools/reconcile-monitoring.py            # print a plan, change nothing
tools/reconcile-monitoring.py --apply    # unmonitor them
```

Navidrome decides, using the same title rule as everything else here. Nothing is
deleted and monitoring is one click to restore.

An album somebody actually asked for is exempt, which is the whole reason the
request record below had to exist first: an upgrade request is by definition a
request for a record already owned, so without it this tool could not tell a
deliberate request from a phantom, and cleaning up the phantoms would have
cancelled the requests.

### A request has to survive a reload

The first version of the button remembered what had been asked for in the
browser's own storage. That is the wrong place for it: clearing the browser
forgets it, a second device never knew, and a request made on a phone was
invisible on a laptop.

Lidarr's own `monitored` flag stood in for it, and it cannot: Lidarr monitors an
album the moment it enters the catalogue, whether or not a human ever wanted it.
Eighty-six records here were reported as requested that nobody had ever
requested — and worse, that made the phantoms indistinguishable from the real
thing, so neither could be cleaned up without losing the other.

So `/request` writes down what it was actually asked to do, in `requested.json`
in the state volume. `/missing` reads that, and still honours `monitored` for
anything predating the record, so a request already in flight is never
forgotten. The answer is the same on every device and survives a wiped browser,
which a note in one browser's storage does not.

## Ending the guesswork: `tools/tag-mbids.py`

Every part of this works out which band a folder belongs to by comparing names,
and each part guesses separately. An id in the file ends the argument.

`tag-mbids.py` writes the MusicBrainz artist, album-artist and release-group ids
into an artist's files, using the Picard tag names Navidrome's `mappings.yaml`
already lists as aliases. Navidrome then reports the id over Subsonic and the
bridge skips name resolution entirely — exact, and free.

It also settles the names no catalogue will ever match, because the library
spells them its own way: `AC-DC` is never going to find `AC/DC` by asking.

```
tools/tag-mbids.py --artist <navidrome-artist-id>            # print a plan
tools/tag-mbids.py --artist <navidrome-artist-id> --apply    # write it
```

Paths come from Navidrome's own API rather than Subsonic's. The Subsonic `path`
is synthesised from tags — `Delirium/Abismo/01 - …` for a file that lives four
directories deeper under a genre tree — so joining it to the music folder yields
a path that does not exist.

## When the catalogue has never heard of the band: `tools/metal-archives-seed.py`

Lidarr is keyed entirely on MusicBrainz ids. A band MusicBrainz does not have
cannot be imported, monitored or requested, and the panel can only say — quite
correctly — that it knows nothing. For underground metal that is most of the
shelf. One Honduran black metal band here has three records and a split
documented in full on Encyclopaedia Metallum, and is absent from both
MusicBrainz and Discogs.

Reading a third catalogue would not fix that. It would only let the panel name a
record nothing can go and fetch, which is what `requestable: false` already does
for anything only Discogs knows. The fix is to put the band in the catalogue the
pipeline already speaks — once — after which every part of this starts working on
its own, and the next person looking for that record finds it too.

```
tools/metal-archives-seed.py --artist <navidrome-artist-id>
tools/metal-archives-seed.py --unresolved      # every name the bridge gave up on
```

It gathers what Metal Archives holds, times each track against the file actually
on disk, and writes a page of MusicBrainz forms with every field filled in.
Nothing is submitted from here: a person reviews each form and presses the
button. That is the point — this does the transcription, not the judgement.

`--unresolved` reads the bridge's own `/status`, so the list of names it works on
is exactly the list of names the library could not answer.

Which band is settled the way it is settled everywhere else here. Sixty-seven
bands are called "Delirium" on Metal Archives, so the one whose discography
matches the library wins, a tie is refused, and a name nothing confirms is left
alone rather than guessed at.

Splits are left out on purpose: they need a credit per track, and a half-seeded
form is worse than an empty one. So is anything with no track list to copy. Both
are named on the page rather than silently dropped.

One warning the page repeats, because it is the whole reason this project exists:
MusicBrainz will offer to match by name, and there is already an unrelated punk
band called Nihilismo in it. Create the artist first, paste its id, and every
form credits the right band.

## Judging a release by what is inside it: `tools/best-release.py`

Lidarr can only act on what a release calls itself. Of ten torrents for one
album here, not one named its format, so every one was classified `Unknown` —
ranked below the MP3 already held, and therefore never taken as an upgrade. That
is the right call from Lidarr: it cannot prove any of them is better. The one
with 39 seeders was MP3.

The only way to know what a release is, is to look.

![How a release is auditioned](docs/audition.svg)

`best-release.py` auditions several candidates at once and keeps the best,
checking cheapest first:

1. **The torrent's own file list**, which costs no download at all and rules out
   everything carrying no lossless file.
2. **The audio streams** of whatever survives: codec, bit depth, sample rate.
3. **The spectrum**, because a FLAC decoded from an MP3 is still an MP3 — it
   just weighs more. A 24-bit file padded up from 16-bit is the same lie told
   about depth, and the bottom eight bits give that one away.

```
tools/best-release.py --album-id 58                # free pass: look, download nothing
tools/best-release.py --album-id 58 --download     # audition for real
```

The verdict is per album, not per track: one odd file does not decide a record.
What the library already holds competes on the same terms, so an audition that
finds nothing better says so instead of fetching a copy that changes nothing.
Losers are deleted and the winner is handed to Lidarr, which imports it the
ordinary way. Only torrents carrying this tool's own tag are ever deleted, and
they are deleted however the audition ends: nothing finished in time, nothing
could be analysed, an error, or a stop at `audit-queue.py`'s timeout. That
timeout sends SIGTERM first and waits `AUDIT_GRACE` seconds (default 90)
before it kills, because a killed run cleans up nothing. That is how 56
torrents, 13.9 GB, once piled up in the audition's folder.

### A torrent is not always one album

Discographies and box sets are common, and the album wanted is often inside one.
Searching for "artist album" never finds those; searching for the artist alone
finds them and drowns in everything else. So both searches run, and the file
list decides: a release that does not contain the album is not a candidate,
whatever it is called.

When the album is inside a larger torrent, only its files are fetched — the rest
are set to skip before the download starts, so a twenty-gigabyte discography
costs one album's worth of disk. The audit then reads that album's own folder
rather than the box around it, which would otherwise average this record
together with every other one in the set.

That distinction matters in the other direction too. An unreadable file list
says nothing and leaves a release in the running; a readable one that does not
list the album is a real answer, and rules it out.

A title's brackets can name a different recording, not just a different label
on the same one. For "Armee der Tristen (live in Mexico City)" a file only
counts when its path also says "live". The same goes for acoustic, unplugged,
remix, demo, instrumental, orchestral, karaoke and edit. Without that, the
studio track off *Zeit* passed for the live single.

A winner picked out of a larger torrent is also not left for Lidarr to place.
Lidarr reads the torrent's own title, and "Discography (1990-2008)" sent a
singles compilation to three albums it was not. So once Lidarr tracks the
download, the audition sends a ManualImport naming the album, and pairs each
of the album's tracks with the file whose name says it. If any track has no
file, nothing is imported and the audition says it needs importing by hand.

### Why the spectrum is measured as a cliff

A first attempt compared each track's high frequencies against its loudest bin.
That bin is always bass, forty to sixty decibels up, so every honest record read
as cut off around 17 kHz — including a known 320 kbps file whose real shelf is
at 20.5.

What an encoder leaves behind is a step, not a level: the spectrum runs along,
falls off a wall, and stays down. Measured that way against files of known
provenance:

| known file    | drop  | verdict           |
|---------------|-------|-------------------|
| MP3 320 CBR   | 57 dB | encoder lowpass   |
| MP3 V0        | 12 dB | gentler rolloff   |
| FLAC 16/44    | 13 dB | genuine           |
| FLAC 24/96    | 3 dB  | genuine           |

A V0 leaves too little wall to catch that way, so it is caught by where it stops
instead — 20.0 kHz, against 20.9 for a genuine rip of the same era. That margin
is under a kilohertz and will occasionally demote an honest but dull master. The
cost of being wrong in that direction is a choice between two lossless copies;
the cost the other way is keeping a decoded MP3 and never knowing. Every number
is printed, so the call can be overruled.

Both tools need `mutagen` and `numpy`:

```
python3 -m venv .venv && .venv/bin/pip install mutagen numpy
```

## When the album is one file: `tools/split-cue.py`

An EAC rip is often one audio file plus a cue sheet saying where each track
begins. Navidrome reads that happily. Lidarr cannot read a cue sheet at all — it
works per track, so a whole album in one FLAC reaches it as a single unmatched
file and the import fails with "Couldn't find similar album", which says nothing
about the real reason.

```
tools/split-cue.py <folder>                 # print a plan
tools/split-cue.py <folder> --out <dir>     # cut the tracks
```

The original is never touched. Two details cost a while to find and are worth
naming: cue sheets are rarely UTF-8, and reading one as UTF-8 turned "The Sunken
Norwegian" into mojibake and carried it into the file name; and ffmpeg's FLAC
decoder refused one track of an image that both the reference decoder and the
rip's own CRC call perfect, so when it fails the reference decoder takes the
excerpt and ffmpeg only re-encodes it.

## The albums with no cover: `tools/fetch-covers.py`

Navidrome draws its own placeholder when a folder holds no image and the files
carry none embedded — a blue record with the word "navidrome" on it. It is not
wrong, but a shelf of them is unreadable: covers are how anyone finds an album
at a glance, and 166 albums here had none.

Half of that is a switch rather than a program. Lidarr writes cover art for what
it manages once its metadata provider is enabled — Settings → Metadata → Kodi /
Emby, with only the image options on, since the `.nfo` files it also offers are
noise in folders that are already organised. Nothing writes it for the rest of a
library, which is most of it.

```
tools/fetch-covers.py                    # list what is missing, write nothing
tools/fetch-covers.py --apply            # fetch and write cover.jpg
tools/fetch-covers.py --apply --limit 20 # a few at a time
```

Three sources, best first. The Cover Art Archive is asked by release-group id
whenever the files carry one, which is exact; failing that MusicBrainz is
searched for the id; Discogs answers last, because its images are smaller and
its match is looser. The largest on offer wins, and anything under 400 pixels is
refused — a thumbnail stretched across a tile looks worse than the placeholder.

A title carries what the pressing added to it: `Zero Days (SPV279182CD)`,
`QR III [32DP 469]`. Handed to a catalogue search that matches nothing at all,
which is why the first run found covers for two albums out of twelve. Searching
the bare title finds them.

The folder is touched after writing, because Navidrome decides what to revisit
from the directory's timestamp and would otherwise never look inside again.

## Downloads that stop moving

A seeder threshold filters out what is obviously dead, and it is not enough.
Indexers report the seeder count they saw when they indexed, not the one that
exists when Lidarr grabs — so a release passes the threshold and still lands in
a swarm nobody is left in. Five of six queued downloads here sat at zero bytes
for up to twenty-five hours, each holding a slot and blocking the album behind
it.

So the sync loop checks the queue, and gives up on anything that has stopped
moving. What it measures is progress, not age: a twenty-gigabyte discography
crawling along is working, and a two-megabyte single that has not moved since
yesterday is not. `STALLED_HOURS` is how long a download may sit without a
single byte arriving — six by default, and zero turns the whole thing off.

The release is blocklisted so Lidarr does not immediately grab the same dead
copy again, and a fresh search is asked for, so the album stays wanted rather
than quietly disappearing.

Both the total size and the remaining bytes are watched, because a torrent still
waiting on its metadata reports zero for each — and testing the remaining bytes
alone reads that as a completed download and skips it forever. Those are exactly
the ones worth dropping: the five that sat here for up to twenty-five hours had
never learned what they were supposed to be fetching.

Anything already fully downloaded is left alone. A finished download that will
not import is a different failure with a different cause, and guessing at it
here would delete files somebody may still want.

`GET` or `POST /reap` runs the check now instead of waiting for the loop, and
`/status` reports the last time it dropped anything.

## Asking the question on its own: `tools/audit-queue.py`

`best-release.py` answers "is there a better copy of this?" and somebody has to
ask it, album by album. That was the one part of this system a person still had
to drive, and it is the part they most want driven: a library gains a
badly-encoded record now and then and nobody notices, because a 128 kbps rip
looks exactly like a 24-bit master on the shelf.

```
tools/audit-once.sh              # audition the most overdue album
tools/audit-once.sh --dry-run    # name it and stop
tools/audit-once.sh --status     # what has been asked, and what came back
```

One album per run, worst encoding first, recorded in `audited.json` so the next
run takes another. `systemd/` holds a timer that fires every half hour; installed
under `~/.config/systemd/user/`, a library of ninety lossy albums is covered in
under two days and afterwards only has to keep up with what arrives.

**The pace is the point, not a compromise.** Twenty auditions run back to back
tripped the indexers' rate limits, Prowlarr disabled two of them, and every
answer after that was "no better copy" about a search that never happened.

For the same reason an album is asked about again after `AUDIT_RETRY_DAYS`: the
answer expires. The one release proven to hold an album here in flac had five
seeders when its file list was read and none an hour later, which is not "no
flac exists" but "nobody was sharing it just then".

A run that could not reach an indexer is recorded as unanswered rather than as
a verdict, so the album comes back around instead of being taken as settled.

The tools run on the host rather than in the bridge's container, which carries
neither ffmpeg nor numpy. `audit-once.sh` exists because systemd cannot be told
to override the `.env`: `EnvironmentFile` is read immediately before the process
starts and wins over `Environment=` whatever order they appear in, and that file
names Docker's own hostnames, which do not resolve from the host.

## The backlog nobody searches: `tools/search-backlog.py`

Lidarr never searches its own catalogue. The RSS sync sees only what an indexer
has just published, so a record from 2016 sits wanted forever while nothing
looks for it. Sixty-seven wanted here and three downloads running.

Its own "Search for Missing" asks for all of them at once, which is how this
machine lost every one of its indexers for a day.

```
tools/search-backlog.py --target 15                   # keep fifteen going
tools/search-backlog.py --service radarr --target 10  # films, same pacing
tools/search-backlog.py --dry-run                     # name what it would ask
```

Radarr and Sonarr have the same problem for the same reason, and Prowlarr feeds
all three — so a burst from any of them takes the indexers down for all of them.
One implementation means the guards cannot drift apart, and they were expensive
to learn.

It stops the moment an indexer falls over, refuses to start when they are all
out, and keeps a ledger per service so a film asked about last week is not asked
about again this week.

**Check which indexers are actually up before reading anything into an empty
result.** A search nobody could make is not an answer about what exists.

## Configuration

Copy `.env.example` to `.env` and fill in the Navidrome credentials and the
Lidarr API key. `best-release.py` also wants `PROWLARR_API_KEY`. Unstarring an artist removes them from the feed on the next
sync; Lidarr keeps artists it already added unless the list is set to remove.

## Installing the panel once and never again

`GET /userscript.js` mirrors the panel userscript from its repository and
rewrites `@updateURL` and `@downloadURL` to point back here. Install from that
address instead of from GitHub and Tampermonkey then updates itself from the
bridge, on the same origin as Navidrome — an address a shield or a blocklist
cannot quietly break, which GitHub's raw host demonstrably can.

After that the loop is: merge upstream, the bridge picks the new version up
within `USERSCRIPT_TTL`, and Tampermonkey installs it on its next check. Nothing
to copy by hand.

**`PUBLIC_SCRIPT_URL` is required behind a proxy that strips a path prefix.**
Caddy's `handle_path` and nginx's `location` both hide the prefix from the
bridge, so the `@updateURL` it derives comes out missing it — and Tampermonkey
follows that broken address without complaining, so updates simply stop. Set it
explicitly:

```
PUBLIC_SCRIPT_URL=https://navidrome.example/ndlb/userscript.js
```

## Behind a reverse proxy

`deploy/Caddyfile` and `nginx/navidrome-panel.conf` are both in the repository
and both validated on every push, because a proxy config is only ever read by
the proxy — at three in the morning, when it refuses to start and takes the
whole site with it.

They do different jobs and can be run together. Caddy puts Navidrome and the
bridge on one origin over HTTPS, which is what makes the panel work at all from
a browser: a page served over HTTPS cannot call plain `http://host:8687`, the
browser blocks it as mixed content. nginx injects the panel into the HTML, so
nothing has to be installed in any browser.

```
docker compose -f deploy/docker-compose.yml --profile caddy up -d
docker compose -f deploy/docker-compose.yml --profile panel up -d
```



Serving Navidrome under a hostname breaks two things at once: the userscript's
`@match` no longer fires, and — once the proxy terminates TLS — the page can no
longer call the bridge on plain `http://host:8687`, because a browser blocks
that as mixed content.

Mount the bridge on the same origin instead. Caddy:

```caddyfile
navidrome.example {
    handle_path /ndlb/* {
        reverse_proxy localhost:8687
    }

    reverse_proxy localhost:4533
}
```

`handle_path` strips the prefix, so `/ndlb/missing` arrives as `/missing`. The
equivalent nginx block is in `nginx/navidrome-panel.conf`.

The userscript picks the right target on its own: it uses the bridge's port only
when the page is Navidrome's own `:4533`, and the same-origin `/ndlb` prefix
everywhere else. Add the proxy host to its `@match` list.
