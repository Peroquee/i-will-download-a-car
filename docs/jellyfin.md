# Jellyfin (external) (issue #7)

Jellyfin is **not** part of this stack. It runs in its own privileged LXC (Proxmox id 100,
`192.168.178.108`) and keeps running there. This stack only tells it to refresh a library
after a download, through its API. The `jellyfin` service and `JELLYFIN_TAG` were removed from
`docker-compose.yml` and `.env.example`; there is nothing to start or update here.

## What the app needs

Two settings in `.env` on the VM (the app gets both; the compose file does not require them
yet because the app is still a placeholder):

| Setting | Value |
|---|---|
| `JELLYFIN_URL` | Jellyfin's base address, `http://192.168.178.108:8096` (confirmed: it answers from the VM). |
| `JELLYFIN_API_KEY` | A secret you create in Jellyfin, below. Never in Git, never in chat. |

## Create the API key

1. In a browser open Jellyfin and sign in as an administrator.
2. **Dashboard > Advanced > API Keys** (older versions: *Dashboard > API Keys*), click **+**.
3. Name it `youtube-premium` and confirm. The key appears in the list.
4. Copy it into `.env` on the VM, with an editor, not on a command line:

```bash
nano .env      # JELLYFIN_API_KEY=<paste the key>, Ctrl+O, Ctrl+X
chmod 600 .env
```

To revoke it later, delete the entry in the same list. The app then gets "unauthorized"
and shows that in its job list instead of failing silently.

## How the libraries relate to this stack

- **Jellyfin manages its libraries itself** (Dashboard > Libraries). They already point at the
  media subfolders: `Filme`, `Serien`, `Hörbücher`, `Musik`, `Podcasts`, `Youtube`. Nothing in this repo
  creates or changes a library.
- **A library must never point at `/media/jellyfin` as a whole.** That share also holds
  `downloads/` (unfinished and seeding torrents), which would then show up in Jellyfin.
  Always use the subfolders.
- **Two views of the same folders.** The app and qBittorrent see the share as `/data/<dir>`;
  Jellyfin sees it as `/media/jellyfin/<dir>`. The app asks Jellyfin to scan its libraries
  (`POST /Library/Refresh`; the per-library refresh would not find new files) rather than passing
  file paths, so no path translation is needed. If a
  later feature ever has to give Jellyfin a path, it must translate `/data` to `/media/jellyfin`.
- **Permissions.** Jellyfin runs as uid 103 / gid 112 and reads through the "other" permission
  bits; the new files hardlinked by the app inherit mode 664/775 from `UMASK=002`, which keeps
  them readable.

## Channel cover and background for the YouTube library (issue #148)

The app writes `folder.jpg` (the channel avatar) and `backdrop.jpg` (the banner) into each channel
folder of the YouTube library (see [youtube.md](youtube.md#channel-avatar-and-banner-for-jellyfin-148)).
Both names are on Jellyfin's lists of local images (cover: `folder`, `poster`, `cover`; background:
`backdrop`, `fanart`, `background`, `art`) and Jellyfin reads them on the next scan, which the app's
debounced refresh asks for after it wrote or changed one. Nothing is written through the Jellyfin API
and no new right is needed (the file mode is the one of the videos, so the `other` bits let Jellyfin
read them).

How well a plain folder of a Home Videos or Mixed library shows them is checked with the opt-in system
test `tests/system/test_c148_jellyfin_channel_images.py` against the real Jellyfin (below). If a
client wants other names, they are two constants in `ytp/channel_images.py` (`COVER_STEM`,
`BACKDROP_STEM`).

```bash
# Needs the real Jellyfin; the test makes a folder inside the YouTube library folder on THIS machine
# (the one Jellyfin also sees), writes folder.jpg + backdrop.jpg, asks for a refresh, waits until
# the folder's item has a Primary and a Backdrop image, and removes everything again.
YTP_NETWORK_TESTS=1 YTP_JELLYFIN_URL=http://192.168.178.108:8096 YTP_JELLYFIN_API_KEY=... \
  YTP_JELLYFIN_TEST_FOLDER=/data/Youtube \
  pytest tests/system/test_c148_jellyfin_channel_images.py
```

## Collections and playlists of YouTube playlists (#156)

What is downloaded from a YouTube playlist ([youtube.md](youtube.md#playlists-156)) is filed as always (a
video by its channel, a music track per artist and album), and **additionally** told to Jellyfin through its
API (no plugin, `ytp/playlist_sync.py`, `ytp/clients/jellyfin.py`):

- **Videos:** a **collection** (a BoxSet) named after the playlist holds them. A collection is the same for
  every user who can see its items.
- **Music:** a **playlist** named after the playlist, **in the playlist's order and shared with all users**
  (`IsPublic`, Jellyfin 10.9 and later; the installed 10.11.11 has it). A Jellyfin playlist belongs to a user and an
  API key is none: the owner is the **first administrator**, or the user named in `JELLYFIN_PLAYLIST_USER`
  ([configuration.md](configuration.md)). Whoever owns it, everybody sees it.

The order of the steps: (1) the file is filed and noted (`playlist_files`: job, playlist, path below the
library folder); (2) the debounced `POST /Library/Refresh` every download asks for; (3) a scheduled run (every
minute) finds the Jellyfin items by their path (`GET /Library/VirtualFolders`, then the items of the library with
`Fields=Path`; the app's `/data/<folder>` is Jellyfin's `/media/jellyfin/<folder>`, so only the part below the
library folder is compared, Unicode-normalised); (4) it creates or updates the collection / playlist.

- **Items Jellyfin has not scanned yet** are simply not found: their file stays pending and is looked for at the
  next run (for three days, then it is left alone). Nothing is lost and nothing is made for an empty list.
- **Idempotent:** the Jellyfin id of a playlist's collection and playlist is stored (`playlists.jellyfin_*`) and
  checked before use; only what is missing is added; the same playlist id updates and never duplicates. One that was
  deleted in Jellyfin is made again. The app never deletes anything in Jellyfin and never touches a file.
- **Fails soft:** a Jellyfin that is down or refuses the key is logged and tried again; a download never waits for it.
- **Music names:** a track of a playlist is filed under what YouTube Music itself says (`artist`, `album`, `track` of
  yt-dlp) where the names are still the suggested ones; otherwise the channel without " - Topic" and the album
  `Singles`. **Never the playlist's name as the album.** A name the person changed in the dialog is never touched.

**Prove it on the real Jellyfin** (the fake cannot): the opt-in system test makes two tracks in a music folder,
lets the app make the playlist and asks Jellyfin whether it is open to every user and in which order it holds the
tracks (it cleans up after itself). It needs the key, so whoever has it runs it once after the update:

```bash
# Needs the real Jellyfin; the folder is the music library's folder on THIS machine (ffmpeg makes the tracks)
YTP_NETWORK_TESTS=1 YTP_JELLYFIN_URL=http://192.168.178.108:8096 YTP_JELLYFIN_API_KEY=... \
  YTP_JELLYFIN_MUSIC_FOLDER=/data/Musik \
  pytest tests/system/test_c156_jellyfin_playlists.py
```

If it shows that Jellyfin cannot share a playlist this way, do not work around it: report it (issue #156).

## Podcasts: which library type (issue #34)

Jellyfin has no podcast library type. Recommended: a library of type **Music** pointing at
`/media/jellyfin/Podcasts`; each podcast is then an artist/album and each episode a track, from
the tags in the files. Details and the alternative (Audiobookshelf) in [podcasts.md](podcasts.md#jellyfin).

## Audiobooks: open question for the owner

The library folder `Hörbücher` exists, but Jellyfin has no first-class audiobook support. Two
options; **not decided, nothing implemented**:

| | Jellyfin with the Bookshelf plugin | Audiobookshelf on the same folder |
|---|---|---|
| Effort | one plugin in the existing Jellyfin | one more container (this stack or the LXC) |
| Fit | everything in one app and one login | built for audiobooks and podcasts: progress sync, chapters, mobile apps |
| Risk | third-party plugin, less polished for audiobooks | one more service to run and update |
| Needs from this repo | nothing, the app refreshes the library | a refresh call to Audiobookshelf's API (another setting and client) |

Recommendation if the owner has no preference: start with Jellyfin and the plugin (no new
service); switch to Audiobookshelf if the listening experience is not good enough, since both
read the same `Hörbücher` folder and nothing is lost by changing.
