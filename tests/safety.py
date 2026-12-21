"""Safety gate for the fixes: what must never happen to a person's files, whatever their folders are called and whatever changes between
the scan and the press. On the fake disk with the fake clients; nothing here touches a real file.
Run: python tests/safety.py   Exit 1 on failure."""
import os, sys, json, time, tempfile, socket, atexit, shutil, threading, urllib.request, urllib.error
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
TMP = tempfile.mkdtemp(prefix="dedupearr-safe-"); DATA = os.path.join(TMP, "data")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # the fake disk goes when the test ends, pass or fail (#36)
import fake_disk, mock_clients  # noqa: E402
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close(); M = f"http://127.0.0.1:{port}"
now = time.time(); old = now - 90 * 86400
P = fake_disk.build(DATA, now); P.update(mock_clients.extra_files(DATA, fake_disk.blob)); world = mock_clients.world_for(P, DATA)
# library folders whose names are also words for "downloads" or "recycle bin": each is a made-up show or film, 90 days old
P["show_trash"] = fake_disk.blob(f"{DATA}/media/tv/Trash/Season 01/Trash.S01E01.1080p.WEB.mkv", 3, "show-trash", mtime=old)   # inside Sonarr's root folder
P["show_complete"] = fake_disk.blob(f"{DATA}/media/tv/Complete/Season 01/Complete.S01E01.1080p.WEB.mkv", 5, "show-complete", mtime=old)
P["arr_only"] = fake_disk.blob(f"{DATA}/shelf/Downloads/Season 01/Downloads.S01E01.1080p.WEB.mkv", 3, "arr-only", mtime=old)   # only Sonarr says this is library
P["plex_only"] = fake_disk.blob(f"{DATA}/cabinet/Recycle/Recycle.2019.1080p.WEB.mkv", 3, "plex-only", mtime=old)   # only Plex says this is library
P["name_only"] = fake_disk.blob(f"{DATA}/media/shows/Seeding/Season 01/Seeding.S01E01.1080p.WEB.mkv", 5, "name-only", mtime=old)   # only the folder names say so
# files for the checks on links, on two presses at once and on a library file that changed; made-up titles, nothing a client holds
P["s_orphan"] = fake_disk.blob(f"{DATA}/torrents/misc-a/Lantern.Hollow.2021.1080p.WEB.mkv", 7, "lantern-hollow", mtime=old)
for n in (1, 2, 3, 4): P[f"s_bin{n}"] = fake_disk.blob(f"{DATA}/media/.trash/set-{n}/Paper.Harbour.S01E0{n}.720p.mkv", 2, f"paper-harbour-{n}", mtime=old)
P["s_dup_lib"] = fake_disk.blob(f"{DATA}/media/movies/Copper Kettle (2020)/Copper.Kettle.2020.1080p.WEB.mkv", 8, "copper-kettle", mtime=old)
P["s_dup_dl"] = fake_disk.blob(f"{DATA}/torrents/misc-b/Copper.Kettle.2020.1080p.WEB.mkv", 8, "copper-kettle", mtime=old)
PK = os.path.join(DATA, "torrents", "tv", "Glass.Orchard.S01.1080p.WEB-GRP"); PL = os.path.join(DATA, "media", "tv", "Glass Orchard", "Season 01")   # a two-file season pack, both files also in the library
for n in (1, 2): P[f"s_pack{n}"] = fake_disk.blob(f"{PK}/Glass.Orchard.S01E0{n}.1080p.WEB-GRP.mkv", 11 + n, f"glass-orchard-{n}", mtime=old); P[f"s_pack_lib{n}"] = fake_disk.blob(f"{PL}/Glass Orchard - S01E0{n}.mkv", 11 + n, f"glass-orchard-{n}", mtime=old)
with open(P["s_pack_lib1"], "r+b") as fh: fh.seek(100); fh.write(b"a-tag-edited-in-the-library-copy")   # E01: the library copy had its header edited, so the row's fix is "remove", which takes the whole torrent
fake_disk.age(P["s_pack_lib1"], old)
world["deluge"].append({"id": "glasspack", "name": "Glass.Orchard.S01.1080p.WEB-GRP", "save_path": os.path.join(DATA, "torrents", "tv"), "files": [os.path.relpath(P[f"s_pack{n}"], os.path.join(DATA, "torrents", "tv")) for n in (1, 2)],
                        "state": "Seeding", "ratio": 2.5, "seeding_time": 30 * 86400, "label": "tv"})
OUT = os.path.join(TMP, "outside"); os.makedirs(OUT)   # a folder the scan never sees
# files for the small findings of QA round 4 (LOW-1 to LOW-7); made-up titles
for n in (1, 2, 3, 4): P[f"r_bin{n}"] = fake_disk.blob(f"{DATA}/media/.trash/round-{n}/Amber.Ferry.S01E0{n}.720p.mkv", 2, f"amber-ferry-{n}", mtime=old)
for n in (1, 2, 3, 4, 5, 6): P[f"l_bin{n}"] = fake_disk.blob(f"{DATA}/media/.trash/lost-{n}/Moss.Signal.S01E0{n}.720p.mkv", 2, f"moss-signal-{n}", mtime=old)   # LOW-2: one per way a move cut short can be found again
for n in (1, 2, 3, 4): P[f"q_bin{n}"] = fake_disk.blob(f"{DATA}/media/.trash/qa6-{n}/Cedar.Lamp.S01E0{n}.720p.mkv", 2, f"cedar-lamp-{n}", mtime=old)   # QA round 6: Delete all now and a move finished late
P["q_deep"] = fake_disk.blob(f"{DATA}/media/.trash/qa6-deep/inner/Cedar.Lamp.S01E05.720p.mkv", 2, "cedar-lamp-5", mtime=old)   # LOW-2: one folder deeper, so a folder on its way in the bin can become a link
for n in (6, 7): P[f"q_pair{n}"] = fake_disk.blob(f"{DATA}/media/.trash/qa6-pair/Cedar.Lamp.S01E0{n}.720p.mkv", 2, f"cedar-lamp-{n}", mtime=old)   # LOW-3: two files in one folder, so one place in the bin
for n in range(1, 8): P[f"m_bin{n}"] = fake_disk.blob(f"{DATA}/media/.trash/qa7-{n}/Birch.Wharf.S01E0{n}.720p.mkv", 2, f"birch-wharf-{n}", mtime=old)   # QA round 7: a held file whose file number changes while it waits
for n in (1, 2): P[f"m_lib{n}"] = fake_disk.blob(f"{DATA}/media/movies/Willow Kiln {n} (2018)/Willow.Kiln.{n}.2018.1080p.WEB.mkv", 4, f"willow-kiln-{n}", mtime=old); P[f"m_dl{n}"] = fake_disk.blob(f"{DATA}/torrents/misc-k{n}/Willow.Kiln.{n}.2018.1080p.WEB.mkv", 4, f"willow-kiln-{n}", mtime=old)   # and two pairs stored twice, for a relink
for n in range(1, 5): P[f"p_bin{n}"] = fake_disk.blob(f"{DATA}/media/.trash/qa7p-{n}/Hazel.Quay.S01E0{n}.720p.mkv", 2, f"hazel-quay-{n}", mtime=old)   # QA round 7: Delete all now from a page loaded earlier, and a move beside a slow tidy
for n in range(1, 13): P[f"e_bin{n}"] = fake_disk.blob(f"{DATA}/media/.trash/qa8-{n}/Fern.Gate.S01E{n:02d}.720p.mkv", 2, f"fern-gate-{n}", mtime=old)   # QA round 8: the purge and Put back in the bin's own folders, one purge at a time
P["e_lib"] = fake_disk.blob(f"{DATA}/media/movies/Slate Mill (2016)/Slate.Mill.2016.1080p.WEB.mkv", 4, "slate-mill", mtime=old); P["e_dl"] = fake_disk.blob(f"{DATA}/torrents/misc-e8/Slate.Mill.2016.1080p.WEB.mkv", 4, "slate-mill", mtime=old)   # QA round 8, LOW-3: a pair stored twice, both with one date
for n in (1, 2, 3): P[f"n_bin{n}"] = fake_disk.blob(f"{DATA}/media/.trash/nex1184-{n}/Reed.Bay.S01E0{n}.720p.mkv", 2, f"reed-bay-{n}", mtime=old)   # NEX-1184: the conditions on matching a held file by its size and date
P["r_other_lib"] = fake_disk.blob(f"{DATA}/media/movies/Tin Bell (2021)/Tin.Bell.2021.1080p.WEB-ONE.mkv", 3, "tin-bell-one", mtime=old)   # another release of a library film, held by one torrent
P["r_other_dl"] = fake_disk.blob(f"{DATA}/torrents/misc-c/Tin.Bell.2021.1080p.BluRay.x264-TWO.mkv", 6, "tin-bell-two", mtime=old)
P["r_two_lib"] = fake_disk.blob(f"{DATA}/media/movies/Quiet Lathe (2019)/Quiet.Lathe.2019.1080p.WEB.mkv", 9, "quiet-lathe", mtime=old)   # one film stored twice, nothing a client holds
P["r_two_dl"] = fake_disk.blob(f"{DATA}/torrents/misc-d/Quiet.Lathe.2019.1080p.WEB.mkv", 9, "quiet-lathe", mtime=old)
RK = os.path.join(DATA, "torrents", "tv", "Salt.Meadow.S01.1080p.WEB-GRP"); RL = os.path.join(DATA, "media", "tv", "Salt Meadow", "Season 01")   # a second two-file season pack
for n in (1, 2): P[f"r_pack{n}"] = fake_disk.blob(f"{RK}/Salt.Meadow.S01E0{n}.1080p.WEB-GRP.mkv", 13 + n, f"salt-meadow-{n}", mtime=old); P[f"r_pack_lib{n}"] = fake_disk.blob(f"{RL}/Salt Meadow - S01E0{n}.mkv", 13 + n, f"salt-meadow-{n}", mtime=old)
with open(P["r_pack_lib1"], "r+b") as fh: fh.seek(100); fh.write(b"a-tag-edited-in-the-library-copy")
fake_disk.age(P["r_pack_lib1"], old)
world["deluge"] += [{"id": "saltpack", "name": "Salt.Meadow.S01.1080p.WEB-GRP", "save_path": os.path.join(DATA, "torrents", "tv"), "files": [os.path.relpath(P[f"r_pack{n}"], os.path.join(DATA, "torrents", "tv")) for n in (1, 2)],
                     "state": "Seeding", "ratio": 2.5, "seeding_time": 30 * 86400, "label": "tv"},
                    {"id": "tinbell", "name": "Tin.Bell.2021.1080p.BluRay.x264-TWO", "save_path": os.path.join(DATA, "torrents", "misc-c"), "files": [os.path.basename(P["r_other_dl"])], "state": "Seeding", "ratio": 2.5, "seeding_time": 30 * 86400, "label": "movies"}]
world["plex"]["sections"][0]["items"] += [{"title": "Tin Bell (2021)", "media": [[P["r_other_lib"]]]}, {"title": "Quiet Lathe (2019)", "media": [[P["r_two_lib"]]]}]
world["plex"]["sections"][0]["items"] += [{"title": f"Willow Kiln {n} (2018)", "media": [[P[f"m_lib{n}"]]]} for n in (1, 2)]
world["plex"]["sections"][0]["items"].append({"title": "Slate Mill (2016)", "media": [[P["e_lib"]]]})
world["roots"]["sonarr"].append(f"{DATA}/shelf")
world["series"] += [{"id": 801, "title": "Trash", "seriesType": "standard", "path": f"{DATA}/media/tv/Trash"}, {"id": 802, "title": "Complete", "seriesType": "standard", "path": f"{DATA}/media/tv/Complete"},
                    {"id": 803, "title": "Downloads", "seriesType": "standard", "path": f"{DATA}/shelf/Downloads"}]
world["plex"]["sections"][0]["locations"].append(f"{DATA}/cabinet"); world["plex"]["sections"][0]["items"].append({"title": "Recycle", "media": [[P["plex_only"]]]})
world["plex"]["sections"][1]["items"] += [{"title": "Trash", "media": [[P["show_trash"]]]}, {"title": "Complete", "media": [[P["show_complete"]]]}]
srv = mock_clients.start(world, port)
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, MIN_SIZE_MB="1", HASH_BUDGET_MB="100", CLIENT_TIMEOUT="5", FIX_MODE="on", **mock_clients.env_for(M))
import dedupearr as d  # noqa: E402
fake_disk.planted_times(d)   # #48: files planted with an old date arrived on that date
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
def items(c): return {i["path"]: i for i in d.state(c)["items"]}
c = d.db()
def rescan(): d.scan(now=time.time()); return items(c)
def tree(root): return sorted(os.path.join(dp, n)[len(root):] for dp, dn, fn in os.walk(root) for n in dn + fn)
def swap(folder, target):
    """Put a link to `target` where `folder` is; the folder itself waits beside it. -> undo()"""
    os.rename(folder, folder + ".real"); os.symlink(target, folder)
    def undo(): os.remove(folder); os.rename(folder + ".real", folder)
    return undo

# ---------------------------------------------------------------- a library folder named like a hint word (QA round 4, HIGH-1)
NAMED = ("show_trash", "show_complete", "arr_only", "plex_only", "name_only")
cl = d.classify
check("names: the usual layouts keep their kind", [cl("/data/torrents/tv/x.mkv"), cl("/data/media/tv/x.mkv"), cl("/data/media/.recycle/tv/x.mkv"), cl("/data/downloads/complete/movies/x.mkv"), cl("/data/usenet/complete/tv/x.mkv"),
                                                  cl("/data/trash/tv/x.mkv"), cl("/data/torrents/.trash/x.mkv"), cl("/mnt/user/downloads/x.mkv"), cl("/data/stuff/x.mkv")]
      == ["download", "library", "recycle", "download", "download", "recycle", "recycle", "download", "other"])
check("names: read from the top down, a show called Trash, Complete or Downloads in a library folder is library",
      [cl("/data/media/tv/Trash/Season 01/x.mkv"), cl("/data/tv/Complete/Season 01/x.mkv"), cl("/data/media/shows/Downloads/x.mkv"), cl("/data/anime/Seeding/x.mkv")] == ["library"] * 4)
check("names: and a folder called tv inside the downloads is still downloads", cl("/data/torrents/complete/tv/Trash/x.mkv") == "download")
d.scan(now=now); it = items(c); got = {k: (it[P[k]]["kind"], it[P[k]]["code"], it[P[k]]["fixable"]) for k in NAMED}
check("names: every library file in a folder named like a hint word is judged as library", all(v[0] == "library" for v in got.values()), got)
check("names: none of them is offered a fix", not any(v[2] for v in got.values()) and not any(v[1] in d.FIXABLE for v in got.values()), got)
code, obj = d.ui_fix_all(c, [P[k] for k in NAMED])
check("names: Move all shown moves none of them", code == 200 and obj["done"] == 0 and all(os.path.exists(P[k]) for k in NAMED), obj)
d.purge_holding(c, now=now + 400 * 86400)
check("names: and long after the holding bin's days ran out every one is still in the library", all(os.path.exists(P[k]) for k in NAMED))
check("names: the fake disk's own bin and downloads are still a bin and downloads", it[P["bin_old"]]["kind"] == "recycle" and it[P["bin_old"]]["code"] == "BIN_OLD" and it[P["dup_dl"]]["kind"] == "download", (it[P["bin_old"]]["kind"], it[P["dup_dl"]]["kind"]))
world["_down"] = {"sonarr", "plex"}; d.scan(now=now + 60); it = items(c); world.pop("_down")
check("names: on a night Sonarr and Plex do not answer, the folders they named before are still library", all(it[P[k]]["kind"] == "library" and not it[P[k]]["fixable"] for k in NAMED), {k: it[P[k]]["kind"] for k in NAMED})
keep = (list(d.RECYCLE_DIRS), list(d.DOWNLOAD_DIRS), list(d.LIBRARY_DIRS))
d.RECYCLE_DIRS[:] = [f"{DATA}/media/tv/bin"]; d.DOWNLOAD_DIRS[:] = [DATA]
check("names: of the folders somebody named the deepest wins: a bin you named inside an arr's root folder is a bin, the root folder stays library under a wider downloads folder",
      cl(f"{DATA}/media/tv/bin/x.mkv") == "recycle" and cl(P["show_trash"]) == "library" and cl(f"{DATA}/elsewhere/x.mkv") == "download")
d.RECYCLE_DIRS[:] = [f"{DATA}/media/tv"]; d.DOWNLOAD_DIRS[:] = [f"{DATA}/media/tv"]
check("names: a folder named as library and as something else is library", cl(P["show_trash"]) == "library")
d.RECYCLE_DIRS[:], d.DOWNLOAD_DIRS[:], d.LIBRARY_DIRS[:] = keep
known = dict(d.KNOWN_LIBRARY); d.KNOWN_LIBRARY.update(arr=[], plex=[])
check("names: without an arr or Plex to say so, a top folder called Downloads or Recycle is still what its name says", cl(P["arr_only"]) == "download" and cl(P["plex_only"]) == "recycle")
d.KNOWN_LIBRARY.update(known)

# ---------------------------------------------------------------- a folder swapped for a link after the scan (QA round 4, HIGH-2)
it = rescan(); p = P["s_orphan"]; par = os.path.dirname(p)
check("links: the planted files are an orphan, old bin files and a pair stored twice", it[p]["code"] == "ORPHAN" and all(it[P[f"s_bin{n}"]]["code"] == "BIN_OLD" for n in (1, 2, 3, 4)) and it[P["s_dup_dl"]]["code"] == "DUPLICATE_COPY",
      (it[p]["code"], it[P["s_bin1"]]["code"], it[P["s_dup_dl"]]["code"]))
check("links: a plain path is its own name; one below a linked folder, outside the scanned folders, or a link itself is not", d.plain_way(p) and not d.plain_way(OUT + "/x.mkv") and not d.plain_way(DATA))
os.makedirs(OUT + "/taken"); os.rename(p, OUT + "/taken/" + os.path.basename(p)); os.rmdir(par); os.symlink(OUT + "/taken", par)   # the same file, now outside, behind a link with the folder's name
code, obj = d.ui_fix(c, p)
check("links: a fix whose folder is now a link out of the scanned folders is refused in plain words", code == 409 and "link" in obj.get("error", "") and "nothing was moved" in obj["error"], (code, obj))
check("links: the file behind the link was not taken and nothing went into the holding bin", os.path.exists(OUT + "/taken/" + os.path.basename(p)) and not os.path.lexists(d.hold_target(p, time.time())) and not d.holding(c)["items"], tree(OUT))
os.remove(par); os.mkdir(par); os.rename(OUT + "/taken/" + os.path.basename(p), p)
code, obj = d.ui_fix(c, p); hid = obj.get("held_id")
check("links: with the real folder back the same fix goes through", code == 200 and hid and not os.path.exists(p), (code, obj))
os.makedirs(OUT + "/elsewhere"); undo = swap(par, OUT + "/elsewhere"); code2, obj2 = d.restore_held(c, hid)
check("links: Put back into a folder that is now a link is refused, and nothing lands outside", code2 == 409 and "link" in obj2.get("error", "") and os.listdir(OUT + "/elsewhere") == [] and os.path.exists(obj["dest"]), (code2, obj2, tree(OUT)))
undo()
day = os.path.join(d.HOLDING_DIR, time.strftime("%Y-%m-%d", time.localtime()))
os.makedirs(OUT + "/bin-a"); os.rename(day, day + ".real"); os.symlink(day + ".real", day)   # the bin's day folder reached through a link (to the very same files)
code2, obj2 = d.restore_held(c, hid); gone = d.purge_holding(c, now=time.time() + 400 * 86400)
check("links: Put back out of a holding-bin folder that is now a link is refused", code2 == 409 and "link" in obj2.get("error", ""), (code2, obj2))
check("links: and the purge deletes nothing through that link; the row says why", gone == (0, 0) and os.path.exists(os.path.join(day + ".real", os.path.normpath(p).lstrip("/"))) and "link" in d.holding(c)["items"][0]["note"], (gone, d.holding(c)["items"]))
os.remove(day); os.rename(day + ".real", day)
code2, obj2 = d.restore_held(c, hid)
check("links: with the real folders back, Put back works", code2 == 200 and os.path.exists(p), (code2, obj2))
shutil.rmtree(day, ignore_errors=True); os.makedirs(d.HOLDING_DIR, exist_ok=True); os.symlink(OUT + "/bin-a", day)   # the bin's day folder is a link out before anything is held
before = tree(OUT); code, obj = d.ui_fix(c, P["s_bin1"])
check("links: a fix is refused when the holding bin's folder is a link out, and not even a folder is made behind it", code == 409 and "link" in obj.get("error", "") and tree(OUT) == before and os.path.exists(P["s_bin1"]), (code, obj, tree(OUT)))
os.remove(day)
libdir = os.path.dirname(P["s_dup_lib"]); os.makedirs(OUT + "/lib"); shutil.copy2(P["s_dup_lib"], OUT + "/lib/"); undo = swap(libdir, OUT + "/lib")
code, obj = d.ui_fix(c, P["s_dup_dl"])
check("links: two copies are not made one file when the library file's folder is now a link", code == 409 and os.lstat(P["s_dup_dl"]).st_nlink == 1 and os.lstat(OUT + "/lib/" + os.path.basename(P["s_dup_lib"])).st_nlink == 1, (code, obj))
undo()
code, obj = d.ui_fix(c, P["s_bin2"]); row = dict(c.execute("SELECT * FROM held WHERE id=?", (obj["held_id"],)).fetchone()); c.execute("UPDATE held SET state='moving' WHERE id=?", (row["id"],)); c.commit()
bdir = os.path.dirname(P["s_bin2"]); os.makedirs(OUT + "/cut"); undo = swap(bdir, OUT + "/cut"); res = d._settle(c, row, finish=False)
check("links: a move cut short is not put back through a folder that is now a link", res == "lost" and os.path.exists(obj["dest"]) and os.listdir(OUT + "/cut") == [], (res, tree(OUT + "/cut")))
undo(); res = d._settle(c, row, finish=False)
check("links: and with the real folder back it is put back", res == "undone" and os.path.exists(P["s_bin2"]), res)

# ---------------------------------------------------------------- two presses on one file at the same moment (QA round 4, MEDIUM-1)
it = rescan(); p = P["s_bin3"]; got = {}
def other_thread(fn):
    t = threading.Thread(target=lambda: got.__setitem__("x", fn())); t.start(); t.join(20); return got.pop("x", "no answer")
def busy(fn):
    try: fn(); return ""
    except d.FileBusy as e: return str(e)
tok = d.lock_take(p, "a test"); again = d.lock_take(p, "the same test")
check("two presses: the lock on a file is one thread's; the same thread may take it twice, another thread is told the file is already being moved",
      tok and again == tok and "already being moved" in other_thread(lambda: busy(lambda: d.lock_drop(d.lock_take(p, "a second press")))), (tok, again))
d.lock_drop(again); d.lock_drop(tok); took = other_thread(lambda: busy(lambda: d.lock_drop(d.lock_take(p, "afterwards"))))
check("two presses: once the lock is dropped another thread gets it, and no marker is left", took == "" and not d._LOCKS and os.listdir(d.LOCK_DIR) == [], (took, d._LOCKS))
lock_dir = d.LOCK_DIR; d.LOCK_DIR = os.path.join(TMP, "no", "such", "folder")   # no lock folder at all: the app must still take one press at a time
real_rename = os.rename; inside = threading.Event(); gate = threading.Event(); ans = {}
def slow_rename(a, b):
    if a == p and threading.current_thread().name == "first press": inside.set(); gate.wait(20)   # the first press stops right before its file moves
    return real_rename(a, b)
def press(name):
    cx = d.db()
    try: ans[name] = d.ui_fix(cx, p)
    finally: cx.close()
os.rename = slow_rename; first = threading.Thread(target=press, args=("first",), name="first press"); first.start(); inside.wait(20)
press("second"); gate.set(); first.join(20); os.rename = real_rename; d.LOCK_DIR = lock_dir
rows = c.execute("SELECT * FROM held WHERE orig=? AND restored IS NULL AND purged IS NULL", (p,)).fetchall()
check("two presses: the second press on a file whose move is under way is refused in plain words", ans.get("second", (0, {}))[0] == 409 and "already being moved" in ans["second"][1].get("error", ""), ans.get("second"))
check("two presses: the first press finishes: the file is in the holding bin, once, and Put back returns it", ans.get("first", (0, {}))[0] == 200 and len(rows) == 1 and rows[0]["state"] is None
      and os.path.exists(rows[0]["held"]) and not os.path.exists(p) and d.restore_held(c, rows[0]["id"])[0] == 200 and os.path.exists(p), (ans.get("first"), [dict(r) for r in rows]))
check("two presses: nothing is left claimed afterwards", not d.IN_FLIGHT and not d._LOCKS, (d.IN_FLIGHT, d._LOCKS))
# a move that failed half-way undoes only its own steps: the name in the bin here was made by another press
it = rescan(); p = P["s_bin4"]; st = os.lstat(p); dest = d.hold_target(p, time.time()); os.makedirs(os.path.dirname(dest), exist_ok=True); os.link(p, dest)
rid = c.execute("INSERT INTO held(orig,held,size,dev,ino,at,kind,why,state) VALUES(?,?,?,?,?,?,'empty','a second press','moving')", (p, dest, st.st_size, st.st_dev, st.st_ino, time.time())).lastrowid; c.commit()
row = {"id": rid, "orig": p, "held": dest, "dev": st.st_dev, "ino": st.st_ino, "link_ino": None, "kind": "empty", "made": set()}
res = d._settle(c, row, finish=False)
check("two presses: a press that made no name in the bin removes none when it gives up", res == "undone" and os.path.exists(dest) and os.path.exists(p) and not c.execute("SELECT 1 FROM held WHERE id=?", (rid,)).fetchone(), (res, os.path.exists(dest)))
os.remove(p)   # as if the other press had finished its move: the file is in the bin under that press's record
a = c.execute("INSERT INTO held(orig,held,size,dev,ino,at,kind,why) VALUES(?,?,?,?,?,?,'empty','the first press')", (p, dest, st.st_size, st.st_dev, st.st_ino, time.time())).lastrowid
b = c.execute("INSERT INTO held(orig,held,size,dev,ino,at,kind,why,state) VALUES(?,?,?,?,?,?,'empty','a second press','moving')", (p, dest, st.st_size, st.st_dev, st.st_ino, time.time())).lastrowid; c.commit()
out = d.reconcile_holding(c); live = [r["id"] for r in c.execute("SELECT id FROM held WHERE orig=? AND restored IS NULL AND purged IS NULL", (p,))]
check("two presses: after a restart a second record for a file another record holds is dropped: one file in the bin, one record, still in the bin", out == {"undone": 1} and live == [a] and os.path.exists(dest) and not os.path.exists(p), (out, live))
check("two presses: and that record puts the file back", d.restore_held(c, a)[0] == 200 and os.path.exists(p))
# the long fix (two big files compared beside the page): looked at and started in one step
it = rescan(); p = P["s_dup_dl"]; meet = threading.Barrier(2, timeout=5); real_plan, real_job = d.plan_fix, d.relink_job; started = []; release = threading.Event(); ans = {}
def plan_together(v):
    try: meet.wait()   # both presses are past the first look at FIXING before either starts the fix
    except threading.BrokenBarrierError: pass
    return real_plan(v)
def job(v, steps): started.append(v["path"]); release.wait(20); d.FIXING.update(path=None)
def press_long(name):
    cx = d.db()
    try: ans[name] = d.ui_fix(cx, p, background=True)
    finally: cx.close()
d.plan_fix, d.relink_job = plan_together, job
ts = [threading.Thread(target=press_long, args=(n,)) for n in ("one", "two")]; [t.start() for t in ts]; [t.join(20) for t in ts]; time.sleep(0.2)
codes = sorted(a[0] for a in ans.values()); n_started = len(started); release.set(); d.plan_fix, d.relink_job = real_plan, real_job
for _ in range(100):
    if not d.FIXING["path"]: break
    time.sleep(0.05)
check("two presses: two presses at the same moment start one long fix, and the other is told to wait", codes == [202, 409] and n_started == 1, (codes, n_started, ans))

# ---------------------------------------------------------------- the library file a removal was judged against (QA round 4, MEDIUM-2)
it = rescan(); p, tw = P["other_dl"], P["other_lib"]; world.setdefault("_removed", []); n_rm = len(world["_removed"]); st0 = os.lstat(tw)
def refused(code, obj, *files): return code == 409 and "the library file changed since the last scan" in obj.get("error", "").lower() and all(os.path.exists(f) for f in files) and len(world["_removed"]) == n_rm and not d.holding(c)["items"]
check("library file: the planted rows are another release of a library film, removable, and a pack of two copies (one with an edited header)", it[p]["code"] == "DOWNLOAD_OTHER_RELEASE" and it[p]["twin"] == tw and it[p]["fixable"] and it[p]["fix_kind"] == "remove"
      and it[P["s_pack1"]]["code"] == "DUPLICATE_HEADER" and it[P["s_pack2"]]["code"] == "DUPLICATE_COPY" and it[P["s_pack1"]]["fix_kind"] == "remove", (it[p]["code"], it[p]["fixable"], it[P["s_pack1"]]["code"], it[P["s_pack2"]]["code"], it[P["s_pack1"]].get("fix_kind")))
os.rename(tw, tw + ".gone"); code, obj = d.ui_fix(c, p)
check("library file: gone since the scan: the download is not removed, the client is told nothing, and the sentence says why", refused(code, obj, p), (code, obj, world["_removed"][n_rm:]))
os.rename(tw + ".gone", tw); os.utime(tw, ns=(st0.st_atime_ns, st0.st_mtime_ns + 5_000_000_000)); code, obj = d.ui_fix(c, p)
check("library file: written to since the scan (same size, a later date): refused the same way", refused(code, obj, p), (code, obj))
os.utime(tw, ns=(st0.st_atime_ns, st0.st_mtime_ns)); shutil.copy2(tw, tw + ".new"); os.rename(tw, tw + ".old"); os.rename(tw + ".new", tw); code, obj = d.ui_fix(c, p)
check("library file: replaced by another file of the same size and date: refused the same way", refused(code, obj, p), (code, obj))
os.remove(tw); os.rename(tw + ".old", tw)
hv = dict(c.execute("SELECT * FROM verdict WHERE path=?", (P["hdr_dl"],)).fetchone()); h0 = os.lstat(P["hdr_lib"]); os.utime(P["hdr_lib"], ns=(h0.st_atime_ns, h0.st_mtime_ns + 5_000_000_000)); said = d.twin_changed(c, hv)
os.utime(P["hdr_lib"], ns=(h0.st_atime_ns, h0.st_mtime_ns))
check("library file: a copy whose header differs is checked against its library file the same way", hv["code"] == "DUPLICATE_HEADER" and "the library file changed since the last scan" in said and d.twin_changed(c, hv) == "", (hv["code"], said))
check("library file: a leftover whose library file was already gone when it was judged is compared with nothing", d.twin_changed(c, {"code": "LEFTOVER", "twin": f"{DATA}/media/tv/Gone/gone.mkv"}) == ""
      and d.twin_changed(c, {"code": "DOWNLOAD_OTHER_RELEASE", "twin": f"{DATA}/media/tv/Gone/gone.mkv"}) != "")
l2 = P["s_pack_lib2"]; os.rename(l2, l2 + ".gone"); n_held = c.execute("SELECT COUNT(*) FROM held").fetchone()[0]; code, obj = d.ui_fix(c, P["s_pack1"])
check("library file: a pack is not removed when the library file of one of its files is gone, and none of its files moves even for a moment",
      refused(code, obj, P["s_pack1"], P["s_pack2"]) and c.execute("SELECT COUNT(*) FROM held").fetchone()[0] == n_held, (code, obj))
os.rename(l2 + ".gone", l2); code, obj = d.ui_fix(c, P["s_pack1"])
check("library file: with every library file as the scan saw it, the pack goes", code == 200 and obj.get("files") == 2 and world["_removed"][n_rm:] == [("glasspack", False)] and all(os.path.exists(P[f"s_pack_lib{n}"]) for n in (1, 2)), (code, obj, world["_removed"][n_rm:]))
code, obj = d.ui_fix(c, p)
check("library file: and so does the single download, its library file untouched", code == 200 and not os.path.exists(p) and os.lstat(tw).st_ino == st0.st_ino and len(world["_removed"]) == n_rm + 2, (code, obj))

# ---------------------------------------------------------------- the small findings of QA round 4 (LOW-1, LOW-3 to LOW-7)
it = rescan(); bin_tree = lambda: tree(d.HOLDING_DIR); held_now = lambda q: [h for h in d.holding(c)["items"] if h["orig"] == q]
check("small: the planted rows are four old bin files, another release of a library film, a film stored twice and a pack of two", all(it[P[f"r_bin{n}"]]["code"] == "BIN_OLD" and it[P[f"r_bin{n}"]]["fixable"] for n in (1, 2, 3, 4))
      and it[P["r_other_dl"]]["code"] == "DOWNLOAD_OTHER_RELEASE" and it[P["r_other_dl"]]["fix_kind"] == "remove" and it[P["r_two_dl"]]["code"] == "DUPLICATE_COPY" and it[P["r_two_dl"]]["fix_kind"] == "relink"
      and it[P["r_pack1"]]["fix_kind"] == "remove" and it[P["r_pack2"]]["code"] == "DUPLICATE_COPY", {k: (it[P[k]]["code"], it[P[k]]["fix_kind"]) for k in ("r_bin1", "r_other_dl", "r_two_dl", "r_pack1", "r_pack2")})
# LOW-1: the same file number and size, other bytes
p = P["r_bin1"]; s0 = os.lstat(p)
with open(p, "r+b") as fh: fh.write(b"written over in place after the scan")
s1 = os.lstat(p); code, obj = d.ui_fix(c, p)
check("small: a file written over in place since the scan (same file number, same size) is not moved, and the sentence says why", (s1.st_ino, s1.st_size) == (s0.st_ino, s0.st_size) and code == 409 and "written to since the last scan" in obj.get("error", "")
      and os.path.exists(p) and not held_now(p), (code, obj))
fake_disk.age(p, old); it = rescan(); code, obj = d.ui_fix(c, p)   # (its old date again, so the bin's own rule still calls it old)
check("small: after the next scan the same press goes through, and Put back returns the file", code == 200 and d.restore_held(c, obj["held_id"])[0] == 200 and os.path.exists(p), (code, obj))
# LOW-4: states of the disk with a plain cause are refused in plain words, never answered as an error with the system's own words
it = rescan(); p = P["r_bin2"]; code, obj = d.ui_fix(c, p); hid = obj.get("held_id"); par = os.path.dirname(p)
shutil.rmtree(par); open(par, "w").close(); code2, obj2 = d.restore_held(c, hid)   # where the file's folder was there is a file now
check("small: Put back when the old folder is a file now is refused in plain words, and the file stays in the holding bin", code == 200 and code2 == 409 and "a file now sits where the folder of its old place was" in obj2.get("error", "")
      and "File exists" not in obj2["error"] and "Not a directory" not in obj2["error"] and os.path.exists(obj["dest"]), (code2, obj2))
os.remove(par); code2, obj2 = d.restore_held(c, hid)
check("small: with that file out of the way Put back works", code2 == 200 and os.path.exists(p), (code2, obj2))
it = rescan(); p = P["r_bin3"]; real_rename = os.rename; before = bin_tree()
def rename_two_mounts(a, b):
    if a == p: raise OSError(18, "Invalid cross-device link")   # what the system answers between two mounts of one disk (the same device number on both)
    return real_rename(a, b)
os.rename = rename_two_mounts; code, obj = d.ui_fix(c, p); os.rename = real_rename
check("small: a holding bin on another mount of the same disk is refused in plain words, not as an error; nothing moved, nothing left in the bin, the row still on the page",
      code == 409 and "given to Dedupearr separately" in obj.get("error", "") and "cross-device" not in obj["error"] and os.path.exists(p) and bin_tree() == before and not held_now(p) and P["r_bin3"] in items(c), (code, obj))
p, tw = P["r_two_dl"], P["r_two_lib"]; inos = (os.lstat(p).st_ino, os.lstat(tw).st_ino); real_link = os.link; before = bin_tree()
def link_read_only(a, b):
    if os.path.basename(b).startswith(".dedupearr-relink-"): raise OSError(13, "Permission denied")   # the download folder cannot be written to
    return real_link(a, b)
os.link = link_read_only; code, obj = d.ui_fix(c, p); os.link = real_link
check("small: making two copies one file in a download folder that cannot be written to is refused with the read-only sentence; both files as they were, nothing left in the bin",
      code == 409 and obj.get("error") == d.READ_ONLY_NOTE and (os.lstat(p).st_ino, os.lstat(tw).st_ino) == inos and os.lstat(tw).st_nlink == 1 and bin_tree() == before and not held_now(p), (code, obj))
# LOW-7: a move that is refused leaves no folders in the holding bin
p = P["r_bin4"]; real_stat = os.stat; real_mk = os.makedirs; made = []; before = bin_tree(); spot = os.path.dirname(d.hold_target(p, time.time()))
class OtherDisk:   # the same answer, on another disk
    def __init__(self, st): self._st = st
    st_dev = property(lambda self: self._st.st_dev + 1)
    def __getattr__(self, k): return getattr(self._st, k)
def mk(path, *a, **k):
    if str(path).startswith(d.HOLDING_DIR): made.append(path)
    return real_mk(path, *a, **k)
def stat_whole_bin(path, *a, **k): st = real_stat(path, *a, **k); return OtherDisk(st) if str(path).startswith(d.HOLDING_DIR) else st
def stat_new_folder(path, *a, **k): st = real_stat(path, *a, **k); return OtherDisk(st) if str(path) == spot else st
os.makedirs = mk; os.stat = stat_whole_bin; code, obj = d.ui_fix(c, p); os.stat = real_stat
check("small: a file on another disk than the holding bin is refused before any folder is made in the bin", code == 409 and "on another disk" in obj.get("error", "") and made == [] and bin_tree() == before and os.path.exists(p), (code, obj, made))
os.stat = stat_new_folder; code, obj = d.ui_fix(c, p); os.stat = real_stat; os.makedirs = real_mk
check("small: and when that only shows once the folders are made, they are taken away again", code == 409 and "on another disk" in obj.get("error", "") and made != [] and bin_tree() == before and os.path.exists(p), (code, obj, bin_tree()))
code, obj = d.ui_fix(c, p)
check("small: on one disk the same press goes through, and Put back returns the file", code == 200 and d.restore_held(c, obj["held_id"])[0] == 200 and os.path.exists(p), (code, obj))
# LOW-5: a fix that was rolled back keeps its row on the page
it = rescan(); p = P["r_other_dl"]; row0 = it[p]; n_rm = len(world["_removed"]); world["_remove_fails"] = True; code, obj = d.ui_fix(c, p); now_ = items(c)
check("small: the client refuses the removal: the file is back in its place", code == 502 and "back in its place" in obj.get("error", "") and os.path.exists(p) and not held_now(p) and len(world["_removed"]) == n_rm, (code, obj))
check("small: and its row is still on the page as it was, with its button, without a new scan", p in now_ and (now_[p]["code"], now_[p]["fixable"], now_[p]["fix_kind"], now_[p]["twin"]) == (row0["code"], True, "remove", row0["twin"]), now_.get(p))
code, obj = d.ui_fix(c, P["r_pack1"]); now_ = items(c)
check("small: the same for a pack: every file back in its place and every row still on the page", code == 502 and "Every file is back in its place" in obj.get("error", "") and all(os.path.exists(P[f"r_pack{n}"]) and P[f"r_pack{n}"] in now_ and now_[P[f"r_pack{n}"]]["fixable"] for n in (1, 2)),
      (code, obj, [P[f"r_pack{n}"] in now_ for n in (1, 2)]))
world.pop("_remove_fails"); code, obj = d.ui_fix(c, p); code2, obj2 = d.ui_fix(c, P["r_pack1"])
check("small: a second press, once the client answers, goes through for both (every check ran again)", code == 200 and not os.path.exists(p) and code2 == 200 and obj2.get("files") == 2 and world["_removed"][n_rm:] == [("tinbell", False), ("saltpack", False)], (code, obj, code2, obj2, world["_removed"][n_rm:]))
p, tw = P["r_two_dl"], P["r_two_lib"]; real_hold, real_lstat = d.hold_file, os.lstat; armed = []
def hold_then_arm(*a, **k): r = real_hold(*a, **k); armed.append(1); return r
def lstat_once(path, *a, **k):
    if armed and str(path).startswith(d.HOLDING_DIR): armed.clear(); raise OSError(5, "Input/output error")   # the look that confirms both names are one file fails, once
    return real_lstat(path, *a, **k)
d.hold_file = hold_then_arm; os.lstat = lstat_once; code, obj = d.ui_fix(c, p); os.lstat = real_lstat; d.hold_file = real_hold; now_ = items(c)
check("small: two copies that could not be confirmed as one file: the copy is back in its place, two files again, and the row is still on the page",
      code == 500 and "back in its place" in obj.get("error", "") and (os.lstat(p).st_ino, os.lstat(tw).st_ino) == inos and not held_now(p) and p in now_ and now_[p]["fix_kind"] == "relink", (code, obj, p in now_))
# LOW-6: an identical pair on two different disks is not offered "Make them one file"
real_walk = d.walk
def walk_two_disks(roots):
    for path, st in real_walk(roots): yield (path, OtherDisk(st) if path == tw else st)
d.walk = walk_two_disks; it = rescan(); d.walk = real_walk; r = it[p]; code, obj = d.ui_fix(c, p)
check("small: a pair stored twice on two different disks is offered no fix; the row says why", r["code"] == "DUPLICATE_COPY" and not r["fixable"] and r["fix_kind"] == "" and not r["bulk"] and r["wait"] == "On two disks"
      and "two different disks" in d.sentence(dict(c.execute("SELECT * FROM verdict WHERE path=?", (p,)).fetchone())), (r["code"], r["fixable"], r["fix_kind"], r["wait"]))
check("small: and a press on it all the same is refused with that sentence; both files stay two files", code == 400 and "two different disks" in obj.get("error", "") and (os.lstat(p).st_ino, os.lstat(tw).st_ino) == inos, (code, obj))
it = rescan(); code, obj = d.ui_fix(c, p)
check("small: on one disk the pair is offered the fix again, and it works", it[p]["fix_kind"] == "relink" and code == 200 and os.lstat(p).st_ino == os.lstat(tw).st_ino, (it[p]["fix_kind"], code, obj))
it = rescan(); p = P["r_bin3"]; was = d.scan_rows(c, p); code, obj = d.ui_fix(c, p); os.utime(obj["dest"], (now, now)); code2, obj2 = d.put_back_now(c, obj["held_id"], was)   # written to while it was in the bin
check("small: a file that was written to while it was away comes back without its old row; the next scan judges it", code == 200 and code2 == 200 and os.path.exists(p) and p not in items(c) and p in rescan(), (code, code2, obj2))
# LOW-2: a move cut short, found after a restart on a disk whose number changed. The row was 'lost' for good: not in the holding bin's list, no Put back, never looked at again
it = rescan(); moss = lambda: sorted(x for x in tree(TMP) if "Moss.Signal" in x and x.endswith(".mkv")); n_moss = len(moss())
def cut_short(k, dev=1, ino=7):
    """Hold one file, then leave its record as a restart finds it: still 'moving', and the disk's number (and with it the file's) is no longer the recorded one."""
    code, obj = d.ui_fix(c, P[k]); c.execute("UPDATE held SET state='moving', dev=dev+?, ino=ino+? WHERE id=?", (dev, ino, obj["held_id"])); c.commit(); return obj["held_id"], obj["dest"]
def row(i): r = c.execute("SELECT * FROM held WHERE id=?", (i,)).fetchone(); return dict(r) if r else None
def said(q): return [h["text"] for h in d.about(c)["health"] if h["level"] == "warn" and "Its old place" in h["text"] and q in h["text"]]
p = P["l_bin1"]; hid, dest = cut_short("l_bin1"); at0 = time.time() - 400 * 86400; c.execute("UPDATE held SET at=? WHERE id=?", (at0, hid)); c.commit(); out = d.reconcile_holding(c); r = row(hid)
check("lost: after a restart on a disk whose number changed, the file in the bin with the recorded size and date is the held file again", out == {"done": 1} and r["state"] is None and r["at"] >= time.time() - 60 and r["at"] > at0 and r["ino"] == os.lstat(dest).st_ino
      and r["dev"] == os.lstat(dest).st_dev and len(held_now(p)) == 1 and not said(p), (out, r, said(p)))
gone_ = d.purge_holding(c)
check("lost: a file found again after 400 days is not deleted at once; its days in the bin count from the day it is back on the page", os.path.isfile(dest) and row(hid)["purged"] is None, (gone_, dict(row(hid))))
check("lost: and Put back returns it to its old place", d.restore_held(c, hid)[0] == 200 and os.path.exists(p) and not os.path.exists(dest), row(hid))
p = P["l_bin2"]; hid, dest = cut_short("l_bin2"); os.utime(dest, (now, now)); out = d.reconcile_holding(c); r = row(hid); txt = said(p)   # the file in the bin has another date than the record
check("lost: a file in the bin with another date than the record is not taken as the held file; the row stays, and nothing is moved", out == {"lost": 1} and r["state"] == "lost" and os.path.exists(dest) and not os.path.exists(p) and not held_now(p), (out, r))
check("lost: it is listed on the About tab with both places and what a person can do", len(txt) == 1 and dest in txt[0] and "by hand" in txt[0] and "never deletes it" in txt[0] and txt[0].endswith("."), txt)
code, obj = d.restore_held(c, hid); gone = d.purge_holding(c, everything=True)
check("lost: Put back says where to look instead of 'the next scan', and emptying the holding bin leaves the file alone", code == 409 and "About tab" in obj.get("error", "") and os.path.exists(dest) and row(hid)["state"] == "lost" and row(hid)["purged"] is None, (code, obj, gone))
os.utime(dest, (old, old)); rescan(); r = row(hid)   # the recorded date again: the next scan looks at the row once more
check("lost: a lost row is looked at again on every scan, and found once the file matches its record", r["state"] is None and len(held_now(p)) == 1 and not said(p) and d.restore_held(c, hid)[0] == 200 and os.path.exists(p), r)
it = rescan(); p = P["l_bin3"]; hid, dest = cut_short("l_bin3")
with open(dest, "ab") as fh: fh.write(b"longer than the record")
os.utime(dest, (old, old)); out = d.reconcile_holding(c); r = row(hid)   # the recorded date, another size
check("lost: a file in the bin with another size than the record stays lost and is listed", out == {"lost": 1} and r["state"] == "lost" and os.path.exists(dest) and len(said(p)) == 1 and not held_now(p), (out, r))
p = P["l_bin4"]; hid, dest = cut_short("l_bin4"); os.rename(dest, p); out = d.reconcile_holding(c)   # the file is at its old place, not in the bin
check("lost: a file found at its old place never moved: the record is closed and the file stays where it is", out == {"undone": 1} and row(hid) is None and os.path.exists(p) and not os.path.exists(dest) and not said(p), (out, row(hid)))
p = P["l_bin5"]; hid, dest = cut_short("l_bin5", ino=0); c.execute("UPDATE held SET mtime=NULL WHERE id=?", (hid,)); c.commit(); out = d.reconcile_holding(c); r = row(hid); rescan()   # the file number still fits, as on a disk that kept them
check("lost: a record from before the size and date were written down is never taken back by itself; it stays lost and is listed", out == {"lost": 1} and r["state"] == "lost" and row(hid)["state"] == "lost" and os.path.exists(dest) and len(said(p)) == 1 and "from before" in said(p)[0], (out, r, said(p)))
gone = d.purge_holding(c, now=time.time() + 400 * 86400); gone2 = d.purge_holding(c, everything=True)
check("lost: its file is never deleted, not when its days would have run out and not by 'Delete all now'", os.path.exists(dest) and row(hid)["purged"] is None and row(hid)["state"] == "lost", (gone, gone2, row(hid)))
it = rescan(); p = P["l_bin6"]; hid, dest = cut_short("l_bin6", dev=0); out = d.reconcile_holding(c); r = row(hid)   # the disk's number is the recorded one, the file number is not
check("lost: on the recorded disk the file number must match too: the same size and date alone are not enough", out == {"lost": 1} and r["state"] == "lost" and os.path.exists(dest) and len(said(p)) == 1, (out, r))
check("lost: nothing was deleted: every file of these checks is still on the disk, once", len(moss()) == n_moss and len(set(os.path.basename(x) for x in moss())) == n_moss, moss())
# LOW-3: input the page never sends is refused as such, never answered as an error of the app
s = socket.socket(); s.bind(("127.0.0.1", 0)); port2 = s.getsockname()[1]; s.close(); web = d.serve(port2, block=False)
def send(path, raw):
    try: r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port2}{path}", data=raw, headers={"Content-Type": "application/json"}, method="POST"), timeout=10); return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")
got = {n: send("/api/restore", raw) for n, raw in (("infinity", b'{"id": 1e999}'), ("a number far too large", b'{"id": 1180591620717411303424}'), ("minus one", b'{"id": -1}'), ("a word", b'{"id": "x"}'))}
check("small: Put back with a number no record can have is answered 'which file?', not as an error", all(a[0] == 400 and "which file" in a[1].get("error", "") for a in got.values()), got)
got = {path: send(path, raw) for path, raw in (("/api/fix", b'{"path": "\\ud800"}'), ("/api/fix_all", b'{"paths": ["\\ud800"]}'), ("/api/ignore", b'{"path": "/x/\\udfff.mkv"}'), ("/api/unignore", b'{"path": "\\ud800"}'))}
check("small: a path holding half a character is refused as a request Dedupearr could not read, on every address that takes a path", all(a[0] == 400 and "could not read that request" in a[1].get("error", "") for a in got.values()), got)
check("small: and a plain request still gets its plain answer", send("/api/restore", b'{"id": 999999}')[0] == 404 and send("/api/unignore", b'{"path": "/data/x.mkv"}')[0] == 200)
web.shutdown(); web.server_close()

# ---------------------------------------------------------------- QA round 6: Delete all now, a move finished late, and the holding bin's own folders
it = rescan(); Q = ("q_bin1", "q_bin2", "q_bin3", "q_bin4", "q_deep", "q_pair6", "q_pair7")
check("round 6: the planted rows are old recycle-bin files, each offered its fix", all(it[P[k]]["code"] == "BIN_OLD" and it[P[k]]["fixable"] for k in Q), {k: it[P[k]]["code"] for k in Q})
# LOW-2: a move refused because a folder inside the bin became a link (between the first look and the move) tidies nothing outside the bin
p = P["q_deep"]; spot = os.path.dirname(d.hold_target(p, time.time())); mid = os.path.dirname(spot); away = os.path.join(OUT, "round6"); os.makedirs(os.path.join(away, "inner"))   # an empty folder outside the bin
real_mk = os.makedirs
def swap_then_make(path, *a, **k):
    if path == spot: real_mk(os.path.dirname(mid), exist_ok=True); os.symlink(away, mid)   # right before the move makes its folder, the folder above it in the bin becomes a link out
    return real_mk(path, *a, **k)
os.makedirs = swap_then_make
try: code, obj = d.ui_fix(c, p)
finally: os.makedirs = real_mk
check("round 6: a move refused because a folder inside the holding bin became a link removes no folder outside the bin on its way out", code == 409 and "link" in obj.get("error", "") and os.path.isdir(os.path.join(away, "inner")) and os.path.exists(p), (code, obj, tree(away)))
os.remove(mid); code, obj = d.ui_fix(c, p)
check("round 6: with the link gone the same press goes through, and Put back returns the file", code == 200 and d.restore_held(c, obj["held_id"])[0] == 200 and os.path.exists(p), (code, obj))
# LOW-3: two presses on two files of one folder put them in one folder of the bin; a press that is refused does not remove that folder under the other
pa, pb = P["q_pair6"], P["q_pair7"]; spot = os.path.dirname(d.hold_target(pb, time.time())); real_rename = os.rename; inside = threading.Event(); gate = threading.Event(); ans = {}
def rename_slowly(a, b):
    if a == pb: inside.set(); gate.wait(20)   # press B has made its folder in the bin and stops right before its file moves
    return real_rename(a, b)
def press_b():
    cx = d.db()
    try: ans["b"] = d.ui_fix(cx, pb)
    finally: cx.close()
class Busy:   # press A's connection: the database is busy when A writes its record, so A is refused after it found its folder in the bin
    def __init__(s, c): s.c = c
    def execute(s, sql, *a):
        if sql.startswith("INSERT INTO held"): raise d.sqlite3.OperationalError("database is locked")
        return s.c.execute(sql, *a)
    def __getattr__(s, k): return getattr(s.c, k)
os.rename = rename_slowly; tb = threading.Thread(target=press_b); tb.start(); inside.wait(20)
try: ans["a"] = d.ui_fix(Busy(c), pa); kept = os.path.isdir(spot)
finally: gate.set(); tb.join(20); os.rename = real_rename
check("round 6: a press refused beside another press does not remove the folder in the holding bin the other is about to use", ans["a"][0] == 503 and kept and os.path.exists(pa), (ans.get("a"), kept))
check("round 6: and the other press goes through, never a 500: its file is in the holding bin and Put back returns it", ans.get("b", (0,))[0] == 200 and not os.path.exists(pb) and d.restore_held(c, ans["b"][1]["held_id"])[0] == 200 and os.path.exists(pb), ans.get("b"))
check("round 6: nothing is left claimed afterwards", not getattr(d, "BIN_SPOTS", []) and not d.IN_FLIGHT and not d._LOCKS, (getattr(d, "BIN_SPOTS", None), d.IN_FLIGHT, d._LOCKS))
# a move cut short that stayed 'moving' for a long time (a link on the way, a disk or database that did not answer at each look) and is finished now
it = rescan(); p = P["q_bin3"]; code, obj = d.ui_fix(c, p); hid, dest = obj["held_id"], obj["dest"]
c.execute("UPDATE held SET state='moving', at=? WHERE id=?", (time.time() - 400 * 86400, hid)); c.commit(); gone = d.purge_holding(c); r = row(hid); h = held_now(p)
check("round 6: a move cut short that is finished 400 days after it began is not deleted the day it first shows in the holding bin; its days count from then",
      code == 200 and os.path.isfile(dest) and r["purged"] is None and r["state"] is None and r["at"] >= time.time() - 60 and len(h) == 1 and h[0]["days_left"] >= d.HOLD_DAYS - 0.1, (gone, r, h))
# MEDIUM-1: Delete all now deletes what the bin listed when it was pressed, nothing that comes into that list during the press
p = P["q_bin1"]; hid, dest = cut_short("q_bin1"); os.utime(dest, (now, now)); out = d.reconcile_holding(c)   # its file cannot be matched just now (another date than the record): lost
check("round 6: the planted move cut short is lost for now, so it is not in the holding bin's list", out == {"lost": 1} and row(hid)["state"] == "lost" and not held_now(p), (out, row(hid)))
os.utime(dest, (old, old))   # what made it unmatchable clears: the next look finds it
code4, obj4 = d.ui_fix(c, P["q_bin4"]); c.execute("UPDATE held SET state='moving' WHERE id=?", (obj4["held_id"],)); c.commit()   # and a move whose record a restart left 'moving'
code2, obj2 = d.ui_fix(c, P["q_bin2"]); shown = {i["id"] for i in d.holding(c)["items"]}
check("round 6: the list the press is made on has a normal held file, not the lost row and not the one still 'moving'", code2 == 200 and code4 == 200 and obj2["held_id"] in shown and hid not in shown and obj4["held_id"] not in shown, (code2, code4, shown))
code, obj = d.ui_purge(c, True, sorted(shown)); r, r4 = row(hid), row(obj4["held_id"])
check("round 6: Delete all now deletes the files it listed", code == 200 and not os.path.exists(obj2["dest"]) and row(obj2["held_id"])["purged"], (code, obj))
check("round 6: a lost row found again during that press is not deleted by it: back in the holding bin's list with all its days", os.path.isfile(dest) and r["purged"] is None and r["state"] is None and len(held_now(p)) == 1
      and held_now(p)[0]["days_left"] >= d.HOLD_DAYS - 0.1, (r, held_now(p)))
check("round 6: nor is a move cut short that the press itself finished", os.path.isfile(obj4["dest"]) and r4["purged"] is None and r4["state"] is None and len(held_now(P["q_bin4"])) == 1, r4)
check("round 6: and the answer says two files came in while the bin was emptied and wait their days", obj["left"] == 0 and "2 more files came into the holding bin while it was emptied" in obj["note"] and "not deleted" in obj["note"], obj)

# ---------------------------------------------------------------- QA round 7: a held file whose file number changed while it waited (the mover taking the bin between cache and array, or a remount)
it = rescan(); MK = [f"m_bin{n}" for n in range(1, 8)]; birch = lambda: sorted(x for x in tree(TMP) if "Birch.Wharf" in x and x.endswith(".mkv"))
check("round 7: the planted rows are old recycle-bin files and pairs stored twice, each offered its fix", all(it[P[k]]["code"] == "BIN_OLD" and it[P[k]]["fixable"] for k in MK) and all(it[P[f"m_dl{n}"]]["fix_kind"] == "relink" for n in (1, 2)),
      ({k: it[P[k]]["code"] for k in MK}, [it[P[f"m_dl{n}"]]["fix_kind"] for n in (1, 2)]))
def renumber(dest):
    """The file in the bin gets a new file number with its size and dates kept, as the mover or a remount can do: a copy takes its name. -> its new lstat"""
    shutil.copy2(dest, dest + ".mover"); os.rename(dest + ".mover", dest); return os.lstat(dest)
def hold(k): code, obj = d.ui_fix(c, P[k]); return obj["held_id"], obj["dest"]
def past_days(hid): c.execute("UPDATE held SET at=? WHERE id=?", (time.time() - 400 * 86400, hid)); c.commit()
def unsure(q): return [h["text"] for h in d.about(c)["health"] if h["level"] == "warn" and "needs a look" in h["text"] and q in h["text"]]
UNSURE = "cannot tell for sure"; OTHER = "left alone: not the file that went in"
p = P["m_bin1"]; hid, dest = hold("m_bin1"); ino0 = os.lstat(dest).st_ino; st = renumber(dest); code, obj = d.restore_held(c, hid)
check("round 7: a held file whose file number changed while it waited, with its recorded size and date, is put back", st.st_ino != ino0 and code == 200 and os.path.isfile(p) and not os.path.exists(dest) and os.lstat(p).st_ino == st.st_ino
      and "its place in the holding bin only" not in obj.get("note", ""), (code, obj))
p = P["m_bin2"]; hid, dest = hold("m_bin2"); renumber(dest); past_days(hid); gone = d.purge_holding(c); r = row(hid)
check("round 7: and once its days are over the purge deletes it instead of leaving it in the bin for ever", not os.path.exists(dest) and not os.path.exists(p) and r["purged"] is not None, (gone, r))
p = P["m_bin3"]; hid, dest = hold("m_bin3"); st = renumber(dest); c.execute("UPDATE held SET dev=dev+1 WHERE id=?", (hid,)); c.commit()   # a remount: another disk number too
os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").close(); code, obj = d.restore_held(c, hid); r = row(hid)   # something new at its old place
check("round 7: a file matched by its size and date gives its row the new disk and file number, so the next look is by number again", code == 409 and "something new" in obj.get("error", "") and (r["dev"], r["ino"]) == (st.st_dev, st.st_ino) and os.path.isfile(dest), (code, obj, r))
os.remove(p); code, obj = d.restore_held(c, hid)
check("round 7: with its old place free again, Put back returns it", code == 200 and os.path.isfile(p) and os.lstat(p).st_ino == st.st_ino, (code, obj))
p = P["m_bin4"]; hid, dest = hold("m_bin4"); mt = os.lstat(dest).st_mtime_ns; renumber(dest); os.utime(dest, (now, now)); past_days(hid); code, obj = d.restore_held(c, hid); d.purge_holding(c); r = row(hid)
check("round 7: a new file number and another date is not the held file: Put back refuses it and the purge leaves it", code == 409 and "not the one that went in" in obj.get("error", "") and os.path.isfile(dest) and r["purged"] is None and r["note"] == OTHER and not os.path.exists(p), (code, obj, r))
with open(dest, "ab") as fh: fh.write(b"longer than the record")
os.utime(dest, ns=(mt, mt)); code, obj = d.restore_held(c, hid); d.purge_holding(c); r = row(hid)   # the recorded date again, another size
check("round 7: nor is a new file number with the recorded date and another size", code == 409 and "not the one that went in" in obj.get("error", "") and os.path.isfile(dest) and r["purged"] is None and r["note"] == OTHER and not os.path.exists(p), (code, obj, r))
p = P["m_bin5"]; hid, dest = hold("m_bin5"); c.execute("UPDATE held SET mtime=NULL WHERE id=?", (hid,)); c.commit(); st = renumber(dest); past_days(hid)   # a record from before the date was written down
gone = d.purge_holding(c); gone2 = d.purge_holding(c, everything=True, only={hid}); r = row(hid); txt = unsure(p)
check("round 7: on a record from before the date was written down, a new file number is never deleted on the size alone: not when its days are over, not by Delete all now",
      os.path.isfile(dest) and r["purged"] is None and UNSURE in (r["note"] or "") and r["ino"] != st.st_ino and any(h["id"] == hid and UNSURE in h["note"] for h in d.holding(c)["items"]), (gone, gone2, r))
check("round 7: it is listed on the About tab as needing a look, with both places and what a person can do", len(txt) == 1 and dest in txt[0] and "Its old place: " + p in txt[0] and "Put back" in txt[0] and "by hand" in txt[0] and txt[0].endswith("."), txt)
code, obj = d.restore_held(c, hid)
check("round 7: Put back still returns it, says it was known by its size and its place in the holding bin only, and the About line goes", code == 200 and os.path.isfile(p) and not os.path.exists(dest) and os.lstat(p).st_ino == st.st_ino
      and "known by its size and its place in the holding bin only" in obj.get("note", "") and obj["note"].endswith(".") and not unsure(p), (code, obj, unsure(p)))
p = P["m_bin6"]; hid, dest = hold("m_bin6"); c.execute("UPDATE held SET mtime=NULL WHERE id=?", (hid,)); c.commit(); renumber(dest); past_days(hid)
with open(dest, "ab") as fh: fh.write(b"longer than the record")
code, obj = d.restore_held(c, hid); d.purge_holding(c); r = row(hid)
check("round 7: on such a record a new file number with another size is refused by Put back and left by the purge as not the file that went in", code == 409 and "not the one that went in" in obj.get("error", "") and os.path.isfile(dest) and r["purged"] is None and r["note"] == OTHER and not unsure(p), (code, obj, r))
p = P["m_bin7"]; hid, dest = hold("m_bin7"); c.execute("UPDATE held SET mtime=NULL WHERE id=?", (hid,)); c.commit(); past_days(hid); gone = d.purge_holding(c); r = row(hid)
check("round 7: a record from before the date whose file kept its number is deleted when its days are over, as before", not os.path.exists(dest) and r["purged"] is not None, (gone, r))
# a relink: the copy waits in the bin and the library file has a second name at the old place
p, lib = P["m_dl1"], P["m_lib1"]; code, obj = d.ui_fix(c, p); hid, dest = obj["held_id"], obj["dest"]; st = renumber(dest); code2, obj2 = d.restore_held(c, hid)   # the mover: the same disk number, a new file number
check("round 7: after a relink, a copy whose file number changed on the same disk is swapped back in by Put back, and the library file is a single name again",
      code == 200 and code2 == 200 and os.lstat(p).st_ino == st.st_ino and os.lstat(lib).st_nlink == 1 and not os.path.exists(dest), (code, obj, code2, obj2))
p, lib = P["m_dl2"], P["m_lib2"]; code, obj = d.ui_fix(c, p); hid, dest = obj["held_id"], obj["dest"]; renumber(dest); c.execute("UPDATE held SET dev=dev+1 WHERE id=?", (hid,)); c.commit()   # a remount
code2, obj2 = d.restore_held(c, hid); r = row(hid)
check("round 7: on another disk number the library file's recorded number means nothing any more: Put back does not replace its second name, and says to move it away first",
      code == 200 and code2 == 409 and "something new" in obj2.get("error", "") and r["link_ino"] is None and os.lstat(p).st_ino == os.lstat(lib).st_ino and os.path.isfile(dest), (code, obj, code2, obj2, r))
check("round 7: nothing else was deleted: the held files that were not the file, or could not be told for sure, are still on the disk", os.path.isfile(row(hid)["held"]) and len([x for x in birch() if "qa7-4" in x or "qa7-6" in x]) == 2, birch())

# MEDIUM-1: Delete all now deletes only what the page showed; the page's list can be hours old (it reloads only after an action, or while a scan or fix runs)
it = rescan(); s = socket.socket(); s.bind(("127.0.0.1", 0)); port3 = s.getsockname()[1]; s.close(); web = d.serve(port3, block=False)
def purge(body):
    try: r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port3}/api/purge", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"), timeout=60); return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")
ha, da = hold("p_bin1"); hb, db_ = hold("p_bin2"); page = [i["id"] for i in d.holding(c)["items"]]   # the page loads and shows the holding bin
hc, dc = hold("p_bin3"); before = {i["id"] for i in d.holding(c)["items"]}   # then another tab, or the nightly scan, brings one more file into the bin; this page never showed it
got = {n: purge(b) for n, b in (("no list", {"sure": True}), ("a word", {"sure": True, "ids": "all"}), ("true for an id", {"sure": True, "ids": [True]}), ("half a number", {"sure": True, "ids": [ha + 0.5]}))}
check("round 7: Delete all now without the list the page showed (a page from before, a script) deletes nothing and asks to reload the page", all(v[0] == 400 and "reload the page" in v[1].get("error", "") for v in got.values())
      and {i["id"] for i in d.holding(c)["items"]} == before and all(os.path.isfile(x) for x in (da, db_, dc)), got)
code, obj = purge({"sure": True, "ids": page})
check("round 7: with the list it showed, Delete all now deletes those files and not the one that came into the bin after the page loaded", code == 200 and not os.path.exists(da) and not os.path.exists(db_) and os.path.isfile(dc)
      and row(hc)["purged"] is None and len(held_now(P["p_bin3"])) == 1, (code, obj))
check("round 7: and the answer says the page had not shown that file, that it was not deleted and waits its days, and to reload the page", len(before - set(page)) == 1
      and "1 file in the holding bin was not on your page" in obj.get("note", "") and "not deleted and waits its" in obj["note"] and "Reload the page" in obj["note"], obj)
web.shutdown(); web.server_close()
# LOW-1: the guard for a folder in the bin that another press is about to use also works when HOLDING_DIR is not written in its plain form
real_bin = d.HOLDING_DIR; d.HOLDING_DIR = os.path.dirname(real_bin) + "//" + os.path.basename(real_bin)   # /data//.dedupearr-holding: moves work there, plain_way accepts it
spot_raw = os.path.dirname(d.hold_target(f"{DATA}/media/.trash/qa7-low1/Hazel.Quay.S01E09.720p.mkv", time.time())); spot = os.path.normpath(spot_raw); os.makedirs(spot)
took, done_ = threading.Event(), threading.Event()
def other_press(): sp = d.bin_spot_take(spot_raw); took.set(); done_.wait(20); d.bin_spot_drop(sp)
t = threading.Thread(target=other_press); t.start(); took.wait(20)
try: d.tidy_holding(spot); kept = os.path.isdir(spot)
finally: done_.set(); t.join(20); d.HOLDING_DIR = real_bin
check("round 7: with HOLDING_DIR written as .../data//.dedupearr-holding, a tidy still leaves the folder another press is about to use (LOW-1)", kept and not d.BIN_SPOTS, (kept, d.BIN_SPOTS))
d.tidy_holding(spot); check("round 7: and once that press is done, the tidy removes it", not os.path.exists(spot) and os.path.isdir(real_bin), spot)
# LOW-2: a slow tidy holding the bin's list of folders in use does not keep a finished move's lock for Auditarr or its claim on the file
p = P["p_bin4"]; real_rename = os.rename; moved = threading.Event(); gate = threading.Event(); ans = {}
def rename_then_wait(a, b):
    r = real_rename(a, b)
    if a == p: moved.set(); gate.wait(20)   # the file is in the bin; the press goes on to let go of what it holds once the gate opens
    return r
def press_p():
    cx = d.db()
    try: ans["p"] = d.ui_fix(cx, p)
    finally: cx.close()
os.rename = rename_then_wait; tp = threading.Thread(target=press_p); tp.start(); moved.wait(20); freed = False
d.BIN_SPOTS_LOCK.acquire()   # a slow tidy elsewhere (Delete all now over many files on disks spinning up) holds the list from here on
try:
    gate.set(); t0 = time.time()
    while time.time() - t0 < 5 and not freed: freed = p not in d.IN_FLIGHT and not d._LOCKS; time.sleep(0.02)
finally: d.BIN_SPOTS_LOCK.release(); os.rename = real_rename; tp.join(20)
check("round 7: a finished move lets go of the lock Auditarr reads and of its claim on the file while a slow tidy still holds the bin's list (LOW-2)", freed, (freed, d.IN_FLIGHT, d._LOCKS))
check("round 7: and the move itself went through, with nothing left claimed afterwards", ans.get("p", (0,))[0] == 200 and not os.path.exists(p) and not d.BIN_SPOTS and not d.IN_FLIGHT and not d._LOCKS, (ans.get("p"), d.BIN_SPOTS))

# ---------------------------------------------------------------- QA round 8: the purge and Put back through the bin's own folders, a Put back that never replaces a file, one purge at a time
it = rescan(); EK = [f"e_bin{n}" for n in range(1, 13)]; real_here = d.held_here
check("round 8: the planted rows are old recycle-bin files and a pair stored twice with one date, each offered its fix", all(it[P[k]]["code"] == "BIN_OLD" and it[P[k]]["fixable"] for k in EK)
      and it[P["e_dl"]]["fix_kind"] == "relink" and os.lstat(P["e_dl"]).st_mtime_ns == os.lstat(P["e_lib"]).st_mtime_ns, ({k: it[P[k]]["code"] for k in EK}, it[P["e_dl"]].get("fix_kind")))
# LOW-1: a folder in the bin swapped for a link between the purge's look at the file and its delete
hid, dest = hold("e_bin1"); fold = os.path.dirname(dest); decoy = os.path.join(OUT, "r8-decoy"); keep = fake_disk.blob(os.path.join(decoy, os.path.basename(dest)), 2, "a-library-file-elsewhere")
def swap_after_look(cx, r, st):
    m = real_here(cx, r, st)
    if r["id"] == hid: os.rename(fold, fold + ".real"); os.symlink(decoy, fold)   # someone with a hand in the bin, right then
    return m
d.held_here = swap_after_look
try: gone = d.purge_holding(c, everything=True, only={hid})
finally: d.held_here = real_here
check("round 8: a folder in the bin swapped for a link after the purge looked at the file: the delete stays in the bin and never reaches the file behind the link (LOW-1)",
      os.path.isfile(keep) and not os.path.exists(os.path.join(fold + ".real", os.path.basename(dest))) and row(hid)["purged"] is not None, (gone, os.path.exists(keep), row(hid)))
os.remove(fold); shutil.rmtree(fold + ".real")
# LOW-2: Put back never replaces a file that came to the old place after it looked
p = P["e_bin2"]; hid, dest = hold("e_bin2"); real_mkd = os.makedirs
def import_meanwhile(path, *a, **k):
    real_mkd(path, *a, **k)
    if path == os.path.dirname(p) and not os.path.exists(p): open(p, "wb").write(b"a new import under the same name")   # an arr imports a new file to that name right then
os.makedirs = import_meanwhile
try: code, obj = d.restore_held(c, hid)
finally: os.makedirs = real_mkd
check("round 8: a file that comes to the old place after Put back looked is never replaced: refused in words, the new file kept, the held file still in the bin (LOW-2)",
      code == 409 and "something new" in obj.get("error", "") and open(p, "rb").read() == b"a new import under the same name" and os.path.isfile(dest) and row(hid)["restored"] is None, (code, obj))
os.remove(p); code, obj = d.restore_held(c, hid)
check("round 8: with the old place free, Put back links the file there and its name in the bin goes", code == 200 and os.path.isfile(p) and not os.path.exists(dest) and os.lstat(p).st_nlink == 1 and row(hid)["restored"], (code, obj))
real_link = os.link
for k, eno, nm in (("e_bin3", 18, "EXDEV"), ("e_bin4", 38, "ENOSYS")):   # a share that makes no hard links (an Unraid share can be set so)
    p = P[k]; hid, dest = hold(k)
    def no_links(*a, _e=eno, **kw): raise OSError(_e, os.strerror(_e))
    os.link = no_links
    try: code, obj = d.restore_held(c, hid)
    finally: os.link = real_link
    check(f"round 8: on a share without hard links ({nm}) Put back moves the file back as before", code == 200 and os.path.isfile(p) and not os.path.exists(dest) and row(hid)["restored"], (code, obj))
# LOW-3: after a relink the copy in the bin became a second name of the library file (a tool that hardlinks duplicates), with the recorded size and date
p, lib = P["e_dl"], P["e_lib"]; code, obj = d.ui_fix(c, p); hid, dest = obj["held_id"], obj["dest"]
os.remove(dest); os.link(lib, dest); code2, obj2 = d.restore_held(c, hid); r = row(hid)
check("round 8: Put back of a file that is one and the same as the file at its old place is not called put back: refused in words, its row stays (LOW-3)",
      code == 200 and code2 == 409 and "one and the same file" in obj2.get("error", "") and r["restored"] is None and os.path.lexists(dest) and os.lstat(p).st_ino == os.lstat(lib).st_ino, (code, obj, code2, obj2, r))
past_days(hid); gone = d.purge_holding(c)
check("round 8: and when its days are over the purge takes only that name away: the library file and its name at the old place stay", not os.path.lexists(dest) and os.path.isfile(lib) and os.path.isfile(p) and os.lstat(lib).st_ino == os.lstat(p).st_ino, (gone, row(hid)))
p = P["e_bin12"]; hid, dest = hold("e_bin12"); os.link(dest, p); code, obj = d.restore_held(c, hid)   # someone put it back by hand as a second name
check("round 8: a file put back by hand as a second name is said to be one and the same file, not something new, and its row stays (LOW-3)", code == 409 and "one and the same file" in obj.get("error", "")
      and row(hid)["restored"] is None and os.lstat(p).st_ino == os.lstat(dest).st_ino, (code, obj))
# LOW-4: the About tab says an unsure file is kept on Delete all now too, not that its days ran out
p = P["e_bin5"]; hid, dest = hold("e_bin5"); c.execute("UPDATE held SET mtime=NULL WHERE id=?", (hid,)); c.commit(); renumber(dest)
gone = d.purge_holding(c, everything=True, only={hid}); txt = unsure(p)
check("round 8: a file Delete all now left because it could not be told for sure is said on the About tab as kept on Delete all now too, not as days that ran out (LOW-4)",
      os.path.isfile(dest) and len(txt) == 1 and "Delete all now" in txt[0] and "ran out" not in txt[0], (gone, txt))
# LOW-5: one purge at a time
h6, d6 = hold("e_bin6"); h7, d7 = hold("e_bin7"); entered, let_go = threading.Event(), threading.Event(); first = {}
def slow_look(cx, r, st):
    m = real_here(cx, r, st)
    if r["id"] == h6: entered.set(); let_go.wait(20)   # the first purge is busy with this file (disks spinning up)
    return m
def first_purge():
    cx = d.db()
    try: first["got"] = d.purge_holding(cx, everything=True, only={h6})
    finally: cx.close()
d.held_here = slow_look; t = threading.Thread(target=first_purge); t.start(); entered.wait(20)
try:
    try: second = d.ui_purge(c, True, [h7])
    except Exception as e: second = (0, {"error": repr(e)})
finally: let_go.set(); t.join(20); d.held_here = real_here
check("round 8: a second Delete all now while a purge runs is refused in plain words and deletes nothing (LOW-5)", second[0] == 409 and "already being emptied" in second[1].get("error", "") and os.path.isfile(d7) and row(h7)["purged"] is None, second)
check("round 8: and the purge that was running finished its own work", first.get("got", (0,))[0] == 1 and not os.path.exists(d6), first)
h8, d8 = hold("e_bin8"); past_days(h8); lock = getattr(d, "PURGE_LOCK", None) or threading.RLock(); have, free = threading.Event(), threading.Event(); wait0 = getattr(d, "PURGE_WAIT", 600)
def other_purge():
    with lock: have.set(); free.wait(20)
t = threading.Thread(target=other_purge); t.start(); have.wait(20); d.PURGE_WAIT = 0.3
try: rescan(); kept8 = os.path.isfile(d8) and row(h8)["purged"] is None
finally: d.PURGE_WAIT = wait0
check("round 8: the nightly scan's purge does not run beside a Delete all now still running; after its wait it deletes nothing this time (LOW-5)", kept8, row(h8))
d.PURGE_WAIT = 20; threading.Timer(0.5, free.set).start()
try: rescan()
finally: d.PURGE_WAIT = wait0; free.set(); t.join(20)
check("round 8: and when that Delete all now is done within its wait, it goes on and deletes the file whose days are over", not os.path.exists(d8) and row(h8)["purged"] is not None, row(h8))
h9, d9 = hold("e_bin9"); r9 = row(h9); claimed, done9 = threading.Event(), threading.Event()
def put_back_under_way(): mine = d.flight_take([r9["orig"]]); claimed.set(); done9.wait(20); d.flight_drop(mine)
t = threading.Thread(target=put_back_under_way); t.start(); claimed.wait(20)
try: gone = d.purge_holding(c, everything=True, only={h9})
finally: done9.set(); t.join(20)
check("round 8: the purge never deletes a file a Put back (or a fix) in another press is working on; the row says why (LOW-5)", gone == (0, 0) and os.path.isfile(d9) and row(h9)["purged"] is None and "working on this file" in (row(h9)["note"] or ""), (gone, row(h9)))
gone = d.purge_holding(c, everything=True, only={h9}); check("round 8: once that press is done, the next purge deletes it", gone[0] == 1 and not os.path.exists(d9), gone)
h10, d10 = hold("e_bin10"); r10 = row(h10); real_take = d.flight_take; did = []
def put_back_and_hold_again(paths):
    if paths == [r10["orig"]] and not did:   # right before the purge acts on the row it read: the file was put back and held again, the same day, at the same place
        did.append(0); os.rename(d10, r10["orig"]); c2 = d.db(); c2.execute("UPDATE held SET restored=? WHERE id=?", (time.time(), h10)); os.rename(r10["orig"], d10)
        did.append(c2.execute("INSERT INTO held(orig,held,size,dev,ino,at,kind,why,link_ino,mtime) VALUES(?,?,?,?,?,?,?,?,?,?)", (r10["orig"], d10, r10["size"], r10["dev"], r10["ino"], time.time(), r10["kind"], r10["why"], r10["link_ino"], r10["mtime"])).lastrowid); c2.commit(); c2.close()
    return real_take(paths)
d.flight_take = put_back_and_hold_again
try: gone = d.purge_holding(c, everything=True, only={h10})
finally: d.flight_take = real_take
check("round 8: a row put back after the purge read its list is not deleted by that purge, even when the same file was held again at the same place (LOW-5)",
      gone == (0, 0) and os.path.isfile(d10) and len(did) == 2 and row(did[1])["purged"] is None, (gone, did, os.path.exists(d10)))
# a press that waits behind a slow tidy does not hold the lock Auditarr reads meanwhile
p = P["e_bin11"]; ans = {}
def press_e():
    cx = d.db()
    try: ans["e"] = d.ui_fix(cx, p)
    finally: cx.close()
d.BIN_SPOTS_LOCK.acquire(); tp = threading.Thread(target=press_e)   # a slow tidy elsewhere holds the bin's list
try: tp.start(); time.sleep(0.4); waiting_free = tp.is_alive() and not d._LOCKS
finally: d.BIN_SPOTS_LOCK.release(); tp.join(20)
check("round 8: a press waiting behind a slow tidy does not hold the lock Auditarr reads while it waits", waiting_free, (tp.is_alive(), d._LOCKS))
check("round 8: and its move goes through once the tidy is done, with nothing left claimed", ans.get("e", (0,))[0] == 200 and not os.path.exists(p) and not d.BIN_SPOTS and not d.IN_FLIGHT and not d._LOCKS, ans.get("e"))
# ---------------------------------------------------------------- NEX-1184 (A, with conditions): matching a held file by its size and date
it = rescan(); check("NEX-1184: the planted rows are old recycle-bin files, each offered its fix", all(it[P[f"n_bin{n}"]]["code"] == "BIN_OLD" and it[P[f"n_bin{n}"]]["fixable"] for n in (1, 2, 3)), [it[P[f"n_bin{n}"]]["code"] for n in (1, 2, 3)])
KEY = getattr(d, "REMATCHED_KEY", "held_rematched")
def def_count(cx): return int(d.kv_get(cx, KEY) or 0)
def rematch_line(): return [h["text"] for h in d.about(c)["health"] if "known again by" in h["text"]]
# condition 3: every re-match is written in the log with the path and the old and new numbers, and the About tab says how many there were (kept over a restart)
said_log = []; real_log = d.log; n0 = def_count(c)
p = P["n_bin1"]; hid, dest = hold("n_bin1"); old_dev, old_ino = os.lstat(dest).st_dev, os.lstat(dest).st_ino; st = renumber(dest)
d.log = lambda msg, *a, **k: (said_log.append(msg), real_log(msg, *a, **k))[1]
try: code, obj = d.restore_held(c, hid); code2, obj2 = d.restore_held(c, hid)
finally: d.log = real_log
mine = [m for m in said_log if dest in m]
check("NEX-1184, condition 3: a held file matched again by its size and date is written in the log once, with its path and its old and new disk and file number",
      code == 200 and len(mine) == 1 and f"{old_dev}/{old_ino}" in mine[0] and f"{st.st_dev}/{st.st_ino}" in mine[0] and "matched again by its size and date" in mine[0], (code, obj, said_log))
cx = d.db(); n1 = def_count(cx); cx.close()   # a new connection, as after a restart: the count is in the database
txt = rematch_line()
check("NEX-1184, condition 3: the About tab says how many held files were matched again this way, and the count is kept in the database over a restart",
      n1 == n0 + 1 and len(txt) == 1 and txt[0].startswith(f"{n1} file") and "known again by" in txt[0] and txt[0].endswith("."), (n0, n1, txt))
c.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?, '0')", (KEY,)); c.commit(); none_said = rematch_line()
c.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?, ?)", (KEY, str(n1))); c.commit()
check("NEX-1184, condition 3: with none matched again, the About tab says nothing about it", none_said == [], none_said)
p = P["n_bin2"]; hid, dest = hold("n_bin2"); renumber(dest); past_days(hid); d.purge_holding(c); d.purge_holding(c)
check("NEX-1184, condition 3: a file matched again by the purge is counted too, once", not os.path.exists(dest) and def_count(c) == n1 + 1, (def_count(c), n1, row(hid)))
# condition 5 (a): a file with the recorded size and date at another place in the bin is not the held file
p = P["n_bin3"]; hid, dest = hold("n_bin3"); other = os.path.join(os.path.dirname(dest), "Reed.Bay.S01E03.720p.copy.mkv"); shutil.copy2(dest, other); os.remove(dest)
o_st = os.lstat(other); r0 = row(hid); code, obj = d.restore_held(c, hid)
check("NEX-1184, condition 5a: a file with the recorded size and date at another place in the bin is not taken by Put back", (o_st.st_size, o_st.st_mtime) == (r0["size"], r0["mtime"])
      and code == 409 and "no longer in the holding bin" in obj.get("error", "") and os.path.isfile(other) and not os.path.exists(p) and row(hid)["restored"] is None, (code, obj))
past_days(hid); gone = d.purge_holding(c)
check("NEX-1184, condition 5a: nor deleted by the purge; that file stays in the bin", os.path.isfile(other) and row(hid)["note"] == "already gone from the bin", (gone, row(hid)))
os.remove(other)
# condition 5 (b) is the round 7 check above: "a new file number and another date is not the held file: Put back refuses it and the purge leaves it"

srv.shutdown(); srv.server_close(); c.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
