"""Safety gate for the fixes: what must never happen to a person's files, whatever their folders are called and whatever changes between
the scan and the press. On the fake disk with the fake clients; nothing here touches a real file.
Run: python tests/safety.py   Exit 1 on failure."""
import os, sys, time, tempfile, socket, atexit, shutil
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
OUT = os.path.join(TMP, "outside"); os.makedirs(OUT)   # a folder the scan never sees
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

srv.shutdown(); srv.server_close(); c.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
