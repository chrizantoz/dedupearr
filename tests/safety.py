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

srv.shutdown(); srv.server_close(); c.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
