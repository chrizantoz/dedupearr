# Installing Dedupearr (first time)

You need: a machine that runs Docker (Unraid, a NAS, a Linux box) and the share where your arr apps and your torrent client keep their files. Connecting Sonarr, Radarr and your download clients is optional. Two minutes.

## The one thing to get right: one mount for library and downloads

Dedupearr tells a hardlink from a copy by looking at the files themselves, so it must see your library **and** your download folder through **one** mount. On most setups that is one share such as `/mnt/user/media` (Unraid) or `/srv/data` (Linux) that holds `media/` and `torrents/` side by side; mount that share at `/data` inside the container. Read-only is enough to look. The fixes (`FIX_MODE=on`) need it read-write.

If your library and your downloads live on two different shares, hardlinks between them cannot exist, so every import is a copy. Dedupearr will show that as "Stored twice" on every file. After the first scan the **Setup** tab runs the shared-mount test for you: it says whether a library file and a download can be one file, from Dedupearr's own mounts and from each arr's import history, and gives the one-line change when they cannot. The fix is in the arr guides: one share, two folders ([TRaSH Guides: hardlinks](https://trash-guides.info/File-and-Folder-Structure/Hardlinks-and-Instant-Moves/)).

## Unraid

1. **Apps** tab → search *Dedupearr* → Install (the template lives in [chrizantoz/unraid-templates](https://github.com/chrizantoz/unraid-templates), the same feed as Auditarr). Not in your Apps tab yet? The feed refreshes within a few hours. Meanwhile, add `https://github.com/chrizantoz/unraid-templates` under Docker → **Template Repositories**. The template is also kept in this repository: `docs/unraid-template.xml`.
2. Set **TZ**, check the **Data** path (the share that holds both library and downloads; read-only, or read-write if you will switch fixes on), and fill in what you have: Sonarr/Radarr address and key, your download client, your seeding rule. Leave the rest.
3. Apply, then open the Web UI (port 3092). The first scan starts on its own; 15,000 files take under a minute.
4. Read the sentence at the top of **Files**: it says how big your library is and how much is wasted.

On a user share (`/mnt/user/...`) a library file can sit on an array disk while its download is still on the cache pool. Dedupearr asks the share which pool or disk holds a file (read-only, no extra mount or setting), names both disks on such a row and offers no fix there. The **Setup** tab says whether your share answers.

If Dedupearr calls a folder **Unsorted folder**, it could not tell from the name whether it is library, downloads or a recycle bin. Add the folder to `LIBRARY_DIRS`, `DOWNLOAD_DIRS` or `RECYCLE_DIRS` (comma-separated, container paths such as `/data/films`) and it is judged on the next scan.

Folder names are read from the top down, and the first one that says library, downloads or recycle bin decides: `/data/torrents/tv` is downloads, and a show called *Trash* in `/data/media/tv` is library. Every root folder of a connected arr is library, whatever is inside it is called. So if your download folder sits **inside** a folder with a library name (such as `/data/media/downloads`), name it in `DOWNLOAD_DIRS`; a recycle bin with a plain name inside one (such as `/data/media/trash`) goes in `RECYCLE_DIRS`. A bin whose name starts with a dot or a sign (`.recycle`, `.trash`, `#recycle`) is found without that, unless it is inside an arr's root folder.

## Docker compose (any Linux / NAS)

```bash
mkdir dedupearr && cd dedupearr
curl -O https://raw.githubusercontent.com/chrizantoz/dedupearr/main/docs/docker-compose.yml
# edit the data line: /path/to/your/share:/data:ro
docker compose up -d
```

Open `http://<host>:3092`.

## Running next to Auditarr

Both apps read the same share, and they coordinate. With `AUDITARR_URL` set, Dedupearr reads Auditarr's list of the files it changed and where its trash is. It leaves Auditarr's trash folder alone and does not count it as library. It never relinks a pair whose header differs, which is what Auditarr's language fixes leave behind. Before either app changes a file it takes a lock on it in a shared folder (`LOCK_DIR`, `.fix-locks` by default), so the two never change one file at the same moment; both must see the same folder. Give Dedupearr its own port (3092), its own config folder and a scan time an hour away from Auditarr's run.

## Connecting Plex (optional)

With Plex connected, Dedupearr names the library files Plex does not show: a folder no Plex library looks in, or a file Plex has not indexed. Set it on the container, or type the same on the **Setup** tab:

| Setting | What it is |
|---|---|
| `PLEX_URL` | Plex's address, such as `http://192.168.1.10:32400` |
| `PLEX_TOKEN` | Plex's token. In Plex, open any film's **Get Info → View XML**; the address of the page that opens ends in `X-Plex-Token=…`. It is sent to Plex in a request header only and never shown on the page or written to a log |
| `PLEX_PATH_MAP` | Only when Plex sees your files under another path than Dedupearr: `plexpath=ourpath`, several separated by commas, such as `/movies=/data/media/movies,/tv=/data/media/tv`. Container only |

Leave `PLEX_URL` empty and nothing about Plex appears anywhere. Dedupearr only reads Plex. If the About tab says *Plex could not be read*, the reason is beside it, and no file is judged by Plex until it is solved.

## Updating

- **Unraid:** Docker tab → check for updates → **update** on Dedupearr. The database and the ignore list live in the config folder and survive.
- **Docker compose:** `docker compose pull dedupearr && docker compose up -d dedupearr`.
- **Staged, with a rollback:** `docs/dedupearr-deploy.sh update` pulls the new image, runs it on a copy of your database with fixes off and the media read-only, compares its verdicts with the running one and only then swaps it in. If the running one last scanned more than 2 hours ago (`PROD_SCAN_MAX_AGE`), it is asked to scan first, so the comparison is not with yesterday's library; like the nightly scan, that scan also empties held files whose holding time is over. `rollback` goes back one image. Settings go in a `dedupearr-deploy.env` beside the script (the list is at the top of the script). Start the first container with `dedupearr-deploy.sh run`; `update` needs a running one to compare with.

## After the first scan

- The **Files** tab opens on *Needs a decision*: second copies, downloads with no match, old recycle-bin files and unsorted folders. Everything that is fine is one filter away.
- Each row has one plain sentence and an **evidence** link that shows the inodes, link counts, sizes and checksums behind it.
- Connect Sonarr and Radarr on the **Setup** tab if you did not set them on the container: Dedupearr then finds their download clients by itself; type the clients' passwords there and press **Test**.
- *Ignore* hides a row you have decided about. A row that can be fixed has **Preview fix**: out of the box it only shows the steps. Set `FIX_MODE=on` (and a read-write mount) and the button makes the change; a moved file waits in the holding bin, and **Put back** works for 14 days.

The full tour of the page is in [USER-GUIDE.md](USER-GUIDE.md).
