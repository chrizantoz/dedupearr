"""Edge-case worlds for the UI bots, derived from the base fixtures: a library with nothing wrong, a huge one, the app unreachable,
and a scan that failed. Writes uibot/fixtures-edge/<name>/{state,about}.json plus edge.json naming the case.
Usage: python3 uibot/edge_fixtures.py"""
import copy, json, os, random
HERE = os.path.dirname(os.path.abspath(__file__)); SRC = os.path.join(HERE, "fixtures"); DST = os.path.join(HERE, "fixtures-edge")
base = {n: json.load(open(os.path.join(SRC, n + ".json"))) for n in ("state", "about", "settings", "setup")}
def kinds(st):
    """Per-kind totals recomputed from the items, the way the app does it, so an edge world never carries the base world's totals."""
    out = {}
    for i in st.get("items", []):
        k = out.setdefault(i.get("category", "other"), {"key": i.get("category", "other"), "label": i.get("category_label", "Other"), "files": 0, "needs": 0, "wasted": 0})
        k["files"] += 1; k["needs"] += 1 if i.get("needs_you") else 0; k["wasted"] += i.get("wasted", 0)
    return [dict(v, wasted_h=f"{v['wasted'] / 1e9:.1f} GB") for v in out.values()]
def write(name, d, case=None):
    if isinstance(d.get("state"), dict) and "items" in d["state"]: d["state"]["categories"] = kinds(d["state"])
    os.makedirs(os.path.join(DST, name), exist_ok=True)
    for k, v in d.items(): json.dump(v, open(os.path.join(DST, name, k + ".json"), "w"))
    json.dump({"case": case or name}, open(os.path.join(DST, name, "edge.json"), "w"))

# 1. tidy: every file is a real copy or the only copy; nothing needs a decision (this is what success looks like)
e = copy.deepcopy(base); s = e["state"]
s["items"] = [i for i in s["items"] if not i["needs_you"]]
s["counts"] = {}; s["wasted_by"] = {}; s["wasted_by_h"] = {}
for i in s["items"]: s["counts"][i["code"]] = s["counts"].get(i["code"], 0) + 1; s["wasted_by"][i["code"]] = 0; s["wasted_by_h"][i["code"]] = "0 B"
s.update(reclaim_bytes=0, reclaim_h="0 B", decide_bytes=0, decide_h="0 B", lead=f"Your library is {s['library_h']}. Nothing is wasted: every file is the real copy or a hardlink.")
write("tidy", e)

# 2. empty: a fresh install whose first scan found no video files at all
e = copy.deepcopy(base); s = e["state"]
s.update(items=[], counts={}, wasted_by={}, wasted_by_h={}, reclaim_bytes=0, reclaim_h="0 B", decide_bytes=0, decide_h="0 B", library_bytes=0, library_h="0 B", lead="Your library is 0 B. 0 B is wasted on second copies and old recycle-bin files.")
s["last_run"] = dict(s["last_run"], files=0, bytes=0, wasted=0); s.pop("plex", None)   # and no Plex connected: the Not in Plex chip must be gone
write("empty", e)

# 3. huge: 3,000 files that need a decision, long names, every verdict
e = copy.deepcopy(base); s = e["state"]; rnd = random.Random(3)
codes = [c for c in s["labels"]]; items = []
for n in range(3000):
    src = rnd.choice(base["state"]["items"]); i = copy.deepcopy(src)
    i["path"] = f"/data/torrents/tv/Show {n:04d}/Some.Very.Long.Release.Name.S{n % 40:02d}E{n % 24:02d}.2160p.WEB-DL.DDP5.1.Atmos.H.265-GROUP{n}.mkv"
    i["title"] = f"Some Very Long Release Name {n} S{n % 40:02d}E{n % 24:02d}"; i["code"] = codes[n % len(codes)]; i["label"] = s["labels"][i["code"]]
    i["needs_you"] = i["code"] in ("DUPLICATE_COPY", "DUPLICATE_HEADER", "DOWNLOAD_UNMATCHED", "DOWNLOAD_OTHER_RELEASE", "LEFTOVER", "ORPHAN", "BIN_OLD", "OTHER", "NOT_IN_PLEX_FOLDER"); i["ignored"] = False
    i["size"] = rnd.randint(500_000_000, 60_000_000_000); i["wasted"] = i["size"] if i["needs_you"] and i["code"] != "NOT_IN_PLEX_FOLDER" else 0; i["size_h"] = f"{i['size'] / 1e9:.1f} GB"; i["wasted_h"] = f"{i['wasted'] / 1e9:.1f} GB" if i["wasted"] else "0 B"
    if i["code"] in ("NOT_IN_PLEX_FOLDER", "NOT_IN_PLEX"): i.update(fixable=False, fix_kind="", bulk=False, removable=False, wait="", pack=None)   # the app never offers a fix for these
    i["skip_dir"] = f"/data/torrents/tv/Show {n:04d}" if i["code"] in ("NOT_IN_PLEX_FOLDER", "OTHER") else ""   # #38: a folder to skip only on the rows about a whole folder
    items.append(i)
s["items"] = items; s["counts"] = {}; s["wasted_by"] = {}
for i in items: s["counts"][i["code"]] = s["counts"].get(i["code"], 0) + 1; s["wasted_by"][i["code"]] = s["wasted_by"].get(i["code"], 0) + i["wasted"]
s["wasted_by_h"] = {k: f"{v / 1e12:.1f} TB" for k, v in s["wasted_by"].items()}
s["last_run"] = dict(s["last_run"], files=len(items)); write("huge", e)

# 4. down: the app does not answer (the bot's fetch returns 503 for everything)
write("down", copy.deepcopy(base))

# 5. errors: the last scan failed, a root is missing, recent errors are listed
e = copy.deepcopy(base); s = e["state"]; a = e["about"]
s["last_run"] = dict(s["last_run"], note="failed: [Errno 13] Permission denied: '/data/torrents'", files=0)
a["health"] = [{"level": "warn", "text": "The last scan failed: [Errno 13] Permission denied: '/data/torrents'"}, {"level": "warn", "text": "Scan root /data/usenet is not mounted or not a folder."}, {"level": "warn", "text": "3 errors in the last 24 hours."}]
a["errors"] = [{"at": 1794438000, "text": "cannot list /data/torrents: [Errno 13] Permission denied"}] * 3
# errors world: the page may not change settings (no sign-in, reached through a proxy), and a rule is set on the container
for k in ("settings", "setup"): e[k]["writable"] = False; e[k]["why_not"] = "Settings can only be changed from your own network while the page has no sign-in. Turn on Protect the page (About tab) to change them from anywhere."
next(i for i in e["settings"]["items"] if i["name"] == "RECYCLE_DAYS").update(source="container", locked=True)
e["setup"]["mount"] = {"ok": False, "lead": "Your library (/data/media) and your downloads (/data/torrents) are two separate mounts here, so they can never be one file, and Make them one file cannot work.", "lines": [{"level": "warn", "text": "The one-line change: mount the folder on your server that holds both once, for example -v /mnt/user/data:/data, instead of one -v line for each, and point Dedupearr's scanned folders at the folders inside it."}]}
write("errors", e)
# errors world also checks the home-network case: sign-in on but the LAN let you in, so no Sign out
e["state"]["auth"] = {"enabled": True, "via": "lan", "user": "owner", "source": "env", "local_no_login": True, "local_env": False, "warning": "Only for a page your visitors reach from outside through a reverse proxy or tunnel (Nginx Proxy Manager, SWAG, Traefik, Caddy, Cloudflare Tunnel). If your router forwards this port straight to the app, leave it off: some routers make every outside visitor look like they are at home."}; write("errors", e)
# live: FIX_MODE=on with the holding bin in use (P3.1): orphans offer a real move, everything else still previews, two files wait in the bin
e = copy.deepcopy(base); s = e["state"]; s["fix_mode"] = "on"; s["live_kinds"] = ["bin", "empty", "relink", "remove"]; s["auth"] = {"enabled": True, "via": "", "user": "owner", "source": "page", "local_no_login": False, "local_env": False, "warning": "Only for a page your visitors reach from outside through a reverse proxy or tunnel (Nginx Proxy Manager, SWAG, Traefik, Caddy, Cloudflare Tunnel). If your router forwards this port straight to the app, leave it off: some routers make every outside visitor look like they are at home."}
s["holding"] = {"days": 14, "dir": "/data/.dedupearr-holding", "bytes": 3 * 10**9, "bytes_h": "3 GB", "items": [
    {"id": 7, "orig": "/data/torrents/tv/Old.Show.S01E01.mkv", "title": "Old Show S01E01", "size": 2 * 10**9, "size_h": "2 GB", "kind": "bin", "why": "ORPHAN: Move the file into the holding bin.", "when": "2026-11-10T03:30", "days_left": 11.5, "note": ""},
    {"id": 8, "orig": "/data/usenet/movies/Some Film (2001).mkv", "title": "Some Film (2001)", "size": 10**9, "size_h": "1 GB", "kind": "bin", "why": "ORPHAN: Move the file into the holding bin.", "when": "2026-11-11T03:30", "days_left": 12.5, "note": ""}]}
if not any(i.get("fixable") and i.get("fix_kind") == "bin" for i in s["items"]): raise SystemExit("live world: the base fixtures have no orphan to move")
if not any(i.get("fixable") and i.get("fix_kind") == "remove" and (i.get("client") or {}).get("client") == "Deluge" for i in s["items"]): raise SystemExit("live world: the base fixtures have no torrent to remove")
for i in s["items"]: i["bulk"] = bool(i.get("fixable") and i.get("fix_kind") in ("bin", "empty", "remove") and not (i.get("fix_kind") == "remove" and (i.get("client") or {}).get("client") in ("Deluge", "qBittorrent")))   # the same rule as in_bulk() in the app
if sum(1 for i in s["items"] if i["bulk"] and i.get("needs_you")) < 2: raise SystemExit("live world: the base fixtures have fewer than two plain moves for 'Move all shown'")
# 2026-11-15 (#26): a real name full of brackets and dashes made a selector built from the path spin forever in the bot. The first row a bot presses carries such a name
nasty = next(i for i in s["items"] if i.get("fixable") and i.get("needs_you") and i.get("fix_kind") != "relink"); nasty["path"] = "/data/torrents/tv/[Grp] Some Show/[Grp] - Some Show -S02E013 (040) [1080p][ABCD1234] - - -.mkv"; nasty["wasted"] = max(i.get("wasted", 0) for i in s["items"]) + 1; s["items"].sort(key=lambda i: -i.get("wasted", 0))
next(i for i in e["settings"]["items"] if i["name"] == "RECYCLE_DAYS").update(source="page", value="21")   # a rule saved on the page: 'Use the default' appears
pk = next(i for i in s["items"] if i.get("fixable") and i.get("fix_kind") == "remove" and (i.get("client") or {}).get("client") == "Deluge"); pk["pack"] = {"files": 3, "stay": 1, "size_h": "12 GB"}   # P3.5: a season pack goes as a whole
rl = next((i for i in s["items"] if i.get("fixable") and i.get("fix_kind") == "relink"), None)
if not rl: raise SystemExit("live world: the base fixtures have no identical copy to relink")
write("live", e)
# busy: a relink is comparing two big files right now (P3.3): its row shows the progress instead of a button
e = copy.deepcopy(e); e["state"]["fixing"] = {"path": rl["path"], "since": 1, "done": rl["size"] // 4, "total": rl["size"], "last": None}
write("busy", e)
# skipped (#38): a folder outside Plex's folders with three rows (one Skip button above the table for all three), two folders already skipped
# (one of them outside the scanned folders, which the page says), and a download tied to a skipped folder
e = copy.deepcopy(base); s = e["state"]
src = next(i for i in s["items"] if i.get("skip_dir") and i["code"] == "NOT_IN_PLEX_FOLDER"); kids = src["skip_dir"]
for n, name in enumerate(("Second Film (2021)", "Third Film (2022)")):
    i = copy.deepcopy(src); i["path"] = f"{kids}/{name}/{name}.mkv"; i["title"] = name; i["size"] += n + 1; s["items"].append(i)
link = copy.deepcopy(next(i for i in s["items"] if i["kind"] == "download")); link.update(path="/data/torrents/movies/Home.Clip.2019.mkv", title="Home Clip 2019", code="SKIPPED_LINK", label="Tied to a skipped folder", wasted=0, wasted_h="0 B", needs_you=False, fixable=False, fix_kind="", bulk=False, removable=False, wait="", pack=None, skip_dir="", twin=None, twin_title=None,
                                                                                         plain="This download has another name the scan does not see, most likely in a folder you skipped, so removing it would free no space. It is not counted as waste and nothing is offered for it. Take the folder off the skip list and the next scan judges it again.")
s["items"].append(link); s["labels"]["SKIPPED_LINK"] = "Tied to a skipped folder"; s["counts"] = {}
for i in s["items"]: s["counts"][i["code"]] = s["counts"].get(i["code"], 0) + 1
out = "This folder is not inside any folder Dedupearr scans, so the scan never looks there anyway."
sk = {"folders": [{"path": "/data/media/home-videos", "note": "", "rows": 12}, {"path": "/elsewhere/clips", "note": out, "rows": 0}], "locked": False, "source": "page", "left_out": []}
s["skip"] = copy.deepcopy(sk); e["setup"]["skip"] = copy.deepcopy(sk)
next(i for i in e["settings"]["items"] if i["name"] == "SKIP_DIRS").update(value="/data/media/home-videos,/elsewhere/clips", source="page", notes=[f"/elsewhere/clips: {out}"])
e["about"]["health"].append({"level": "warn", "text": f"The scan skips 2 folders, and nothing in them is judged or fixed: /data/media/home-videos (12 rows left the list); /elsewhere/clips (0 rows left the list): {out}."})
hid = {"path": "/data/media/.cache", "files": 2, "bytes": 3 * 10**9, "size_h": "3 GB"}   # #29: a hidden folder the scan judged as library, with its Skip button on About
e["about"]["hidden_library"] = {"folders": [hid], "locked": False, "text": "This hidden folder was treated as part of your library: /data/media/.cache (2 files, 3 GB). It is often another app's bin or cache. If it should not count, skip it."}
write("skipped", e)
# skiplocked: the same, with the list set on the container: no Skip button anywhere, Setup says where to change it, a bad entry is named
e = copy.deepcopy(e); sk = dict(sk, locked=True, source="container", left_out=["data/media/clips: Write each folder as a full path that starts with /, for example /data/media/home-videos."])
e["state"]["skip"] = copy.deepcopy(sk); e["setup"]["skip"] = copy.deepcopy(sk); next(i for i in e["settings"]["items"] if i["name"] == "SKIP_DIRS").update(source="container", locked=True)
e["about"]["hidden_library"].update(locked=True, text=e["about"]["hidden_library"]["text"].replace("skip it.", "add it to the folders to skip on the container."))
write("skiplocked", e)
print("edge fixtures written: tidy, empty, huge, down, errors, live, busy, skipped, skiplocked")
