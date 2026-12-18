"""P1.12 (#12): names only the arr can map. A download whose path and name match nothing in the library is tied to its library file by the arr's
own import history (the download id it wrote down), and the row says the match came from the arr. The arr only explains: whether the file can go
is still the clients' answer. No history, a record whose library file is gone, or two candidates leave the verdict as it was.
Run: python tests/arr_match.py   Exit 1 on failure."""
import os, sys, time, tempfile, socket, atexit, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
TMP = tempfile.mkdtemp(prefix="dedupearr-arrmatch-"); DATA = os.path.join(TMP, "data")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
import fake_disk, mock_clients  # noqa: E402
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close(); M = f"http://127.0.0.1:{port}"
now = time.time(); P = fake_disk.build(DATA, now); P.update(mock_clients.extra_files(DATA, fake_disk.blob)); world = mock_clients.world_for(P, DATA); blob = fake_disk.blob
AN = f"{DATA}/torrents/anime"; LIB = f"{DATA}/media/anime/Example Show In English/Season 01"; OLD = "/old-downloads/anime"   # where the client had the files when the arr imported them
H = {k: (k.encode().hex() * 8)[:40] for k in ("ren", "same", "gone", "two", "pack", "wait", "none")}   # torrent hashes; the arr writes them in capitals
def torrent(k, files, done=True): return {"id": H[k], "name": files[0].split("/")[0], "save_path": AN, "files": files, "state": "Seeding", "ratio": 3.0 if done else 0.1, "seeding_time": (40 if done else 1) * 86400, "label": "anime"}
def imported(k, dropped, lib, app="sonarr"): world["arr"][app].append({"eventType": "downloadFolderImported", "date": "2026-10-30T03:00:00Z", "sourceTitle": os.path.basename(dropped), "downloadId": H[k].upper(), "data": {"droppedPath": dropped, "importedPath": lib}})
# sizes nothing else on the fake disk has
# 1. one-file torrent, renamed and moved in the client after the import; the library file was rewritten since (other content, an English name)
P["ren_dl"] = blob(f"{AN}/[Grp] Ekuzanpuru Sho - 01 [1080p].mkv", 31, "ren-dl"); P["ren_lib"] = blob(f"{LIB}/Example Show In English - S01E01.mkv", 30, "ren-lib")
world["deluge"].append(torrent("ren", ["[Grp] Ekuzanpuru Sho - 01 [1080p].mkv"])); imported("ren", f"{OLD}/Ekuzanpuru.Sho.01.mkv", P["ren_lib"])
# 2. the same, but the torrent is not past the seeding rule
P["wait_dl"] = blob(f"{AN}/[Grp] Ekuzanpuru Sho - 02 [1080p].mkv", 33, "wait-dl"); P["wait_lib"] = blob(f"{LIB}/Example Show In English - S01E02.mkv", 32, "wait-lib")
world["deluge"].append(torrent("wait", ["[Grp] Ekuzanpuru Sho - 02 [1080p].mkv"], done=False)); imported("wait", f"{OLD}/Ekuzanpuru.Sho.02.mkv", P["wait_lib"])
# 3. no history for the torrent
P["none_dl"] = blob(f"{AN}/[Grp] Betsu no Sho - 01 [1080p].mkv", 34, "none-dl"); world["deluge"].append(torrent("none", ["[Grp] Betsu no Sho - 01 [1080p].mkv"]))
# 4. history that points at a library file that no longer exists
P["gone_dl"] = blob(f"{AN}/[Grp] Kieta Sho - 01 [1080p].mkv", 35, "gone-dl"); world["deluge"].append(torrent("gone", ["[Grp] Kieta Sho - 01 [1080p].mkv"]))
imported("gone", f"{OLD}/Kieta.Sho.01.mkv", f"{DATA}/media/anime/Vanished Show/Season 01/Vanished Show - S01E01.mkv")
# 5. one renamed file, two imports under its download id: nothing says which
P["two_dl"] = blob(f"{AN}/[Grp] Futatsu - 01-02 [1080p].mkv", 36, "two-dl"); world["deluge"].append(torrent("two", ["[Grp] Futatsu - 01-02 [1080p].mkv"]))
P["two_a"] = blob(f"{DATA}/media/anime/Pair Show/Season 01/Pair Show - S01E01.mkv", 37, "two-a"); P["two_b"] = blob(f"{DATA}/media/anime/Pair Show/Season 01/Pair Show - S01E02.mkv", 38, "two-b")
imported("two", f"{OLD}/Futatsu.01.mkv", P["two_a"]); imported("two", f"{OLD}/Futatsu.02.mkv", P["two_b"])
# 6. a pack moved to another folder: the episode keeps its file name and is matched by it; the other file in the pack was never imported and is not guessed
P["pack_ep"] = blob(f"{AN}/Pakku [BD]/Pakku - 01.mkv", 39, "pack-ep"); P["pack_x"] = blob(f"{AN}/Pakku [BD]/Pakku - Tokubetsu.mkv", 40, "pack-x")
P["pack_lib"] = blob(f"{DATA}/media/anime/Pack Show/Season 01/Pack Show - S01E01.mkv", 41, "pack-lib")
world["deluge"].append(torrent("pack", ["Pakku [BD]/Pakku - 01.mkv", "Pakku [BD]/Pakku - Tokubetsu.mkv"])); imported("pack", f"{OLD}/Pakku/Pakku - 01.mkv", P["pack_lib"])
srv = mock_clients.start(world, port)
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, MIN_SIZE_MB="1", HASH_BUDGET_MB="400", CLIENT_TIMEOUT="5", SKIP_DIRS="", **mock_clients.env_for(M))
os.environ.pop("PLEX_PATH_MAP", None)
import dedupearr as d  # noqa: E402
fake_disk.planted_times(d)
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
d.scan(now=now); c = d.db(); by = {i["path"]: i for i in d.state(c)["items"]}; v = lambda k: by.get(P[k], {})
raw = lambda k: dict(c.execute("SELECT * FROM verdict WHERE path=?", (P[k],)).fetchone())
check("a renamed release is tied to its library file through the arr's history: a leftover, pointing at that file", v("ren_dl").get("code") == "LEFTOVER" and v("ren_dl").get("twin") == P["ren_lib"], v("ren_dl"))
check("the evidence says the match came from the arr, and how", "matched through Sonarr's import history (the same download id), not by name or path" in v("ren_dl").get("evidence", ""), v("ren_dl").get("evidence"))
check("its torrent is past the seeding rule, so it can go, as any leftover could", raw("ren_dl")["removable"] == 1 and v("ren_dl").get("fixable"), raw("ren_dl"))
check("the arr's match alone never frees a file: the same match on a torrent still short of the rule is a leftover that cannot go yet", v("wait_dl").get("code") == "LEFTOVER" and raw("wait_dl")["removable"] == 0 and d.plan_fix(raw("wait_dl") | {"removable": False, "client": v("wait_dl").get("client")})[0] is None, raw("wait_dl"))
check("no history for the torrent: the verdict is what it was (Seeding only)", v("none_dl").get("code") == "SEEDING_ONLY" and "matched through" not in v("none_dl").get("evidence", ""), v("none_dl"))
check("history that points at a library file that is gone is ignored", v("gone_dl").get("code") == "SEEDING_ONLY" and "matched through" not in v("gone_dl").get("evidence", "") and not v("gone_dl").get("twin"), v("gone_dl"))
check("two imports under one download id and nothing to tell them apart: no guess", v("two_dl").get("code") == "SEEDING_ONLY" and "matched through" not in v("two_dl").get("evidence", "") and not v("two_dl").get("twin"), v("two_dl"))
check("a file of a moved pack is matched by its file name", v("pack_ep").get("code") == "LEFTOVER" and v("pack_ep").get("twin") == P["pack_lib"] and "the same download id and file name" in v("pack_ep").get("evidence", ""), v("pack_ep"))
check("the pack's other file, which the arr never imported, is not taken for the episode", v("pack_x").get("code") == "SEEDING_ONLY" and not v("pack_x").get("twin"), v("pack_x"))
check("the library files keep their own verdict", all(v(k).get("code") in ("LIBRARY_ONLY", "NOT_IN_PLEX_FOLDER", "NOT_IN_PLEX") for k in ("ren_lib", "wait_lib", "two_a", "two_b", "pack_lib")), [v(k).get("code") for k in ("ren_lib", "wait_lib", "two_a", "two_b", "pack_lib")])
check("the rows planted by the fake stack are judged as before (an import by path is still a leftover without the arr-match words)", v("unmatched").get("code") == "LEFTOVER" and "matched through" not in v("unmatched").get("evidence", ""), v("unmatched"))
check("only read-only calls reached the arrs and the clients", "_writes" not in world and "_removed" not in world, (world.get("_writes"), world.get("_removed")))
check("no error was logged on the way", not d.ERRORS, d.ERRORS[-3:])
c.close(); srv.shutdown()
print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed"); sys.exit(0 if all(results) else 1)
