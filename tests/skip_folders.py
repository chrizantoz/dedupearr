"""#38: folders the scan skips (SKIP_DIRS), such as a folder kept out of Plex on purpose. "Skip this folder" on a row puts the folder on the list:
its rows close at once, the scan never walks it again, nothing in it is fixed, and taking it off the list brings back exactly those rows. Skipping
never makes a file elsewhere look free: a download linked into the folder, imported into it, or sharing a torrent with it is never waste and never
fixed. A folder outside every scanned folder is said to skip nothing. Run: python tests/skip_folders.py   Exit 1 on failure."""
import os, re, sys, json, time, tempfile, socket, urllib.request, urllib.error, atexit, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
TMP = tempfile.mkdtemp(prefix="dedupearr-skip-"); DATA = os.path.join(TMP, "data")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # the fake disk goes when the test ends, pass or fail (#36)
import fake_disk, mock_clients  # noqa: E402
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close(); M = f"http://127.0.0.1:{port}"
now = time.time(); P = fake_disk.build(DATA, now); P.update(mock_clients.extra_files(DATA, fake_disk.blob)); world = mock_clients.world_for(P, DATA); blob = fake_disk.blob
# the planted situations: a folder kept out of Plex (kids) with a library file linked into the downloads, one an arr imported as a copy, and a
# torrent whose pack also holds a folder of home clips; sizes nothing else on the fake disk has
KIDS = f"{DATA}/media/kids"; TIE = f"{DATA}/torrents/movies/Tie.Pack.2020"; CLIPS = f"{TIE}/Home Clips"
P["kid2"] = blob(f"{KIDS}/Other Kid (2021)/Other Kid (2021).mkv", 21, "kid-two", now - 9 * 86400)
P["link_lib"] = blob(f"{KIDS}/Linked Kid (2019)/Linked Kid (2019).mkv", 22, "kid-linked", now - 9 * 86400)
P["link_dl"] = f"{DATA}/torrents/movies/Linked.Kid.2019.1080p.WEB.mkv"; os.link(P["link_lib"], P["link_dl"])
P["copy_lib"] = blob(f"{KIDS}/Copy Kid (2018)/Copy Kid (2018).mkv", 23, "kid-copy", now - 9 * 86400)
P["copy_dl"] = blob(f"{DATA}/torrents/movies/Copy.Kid.2018.1080p.WEB.mkv", 23, "kid-copy")
P["tie_film"] = blob(f"{TIE}/Tie.Film.2020.1080p.mkv", 24, "tie-film"); P["tie_clip"] = blob(f"{CLIPS}/Tie.Clip.2020.mkv", 25, "tie-clip")
P["lone"] = blob(f"{DATA}/torrents/movies/Lone.File.2017.1080p.mkv", 26, "lone-file")
world["arr"]["radarr"] += [{"eventType": "downloadFolderImported", "date": "2026-10-26T03:00:00Z", "sourceTitle": "Copy.Kid.2018.1080p.WEB", "data": {"droppedPath": P["copy_dl"], "importedPath": P["copy_lib"]}},
                           {"eventType": "downloadFolderImported", "date": "2026-10-27T03:00:00Z", "sourceTitle": "Tie.Film.2020.1080p", "data": {"droppedPath": P["tie_film"], "importedPath": f"{DATA}/media/movies/Tie Film (2020)/Tie Film (2020).mkv"}}]
world["deluge"].append({"id": "tie", "name": "Tie.Pack.2020", "save_path": f"{DATA}/torrents/movies", "files": ["Tie.Pack.2020/Tie.Film.2020.1080p.mkv", "Tie.Pack.2020/Home Clips/Tie.Clip.2020.mkv"],
                        "state": "Seeding", "ratio": 3.0, "seeding_time": 40 * 86400, "label": "movies"})
srv = mock_clients.start(world, port)
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, MIN_SIZE_MB="1", HASH_BUDGET_MB="200", CLIENT_TIMEOUT="5", SKIP_DIRS="", **mock_clients.env_for(M))
os.environ.pop("PLEX_PATH_MAP", None)
import dedupearr as d  # noqa: E402
fake_disk.planted_times(d)   # #48: files planted with an old date arrived on that date
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
c = d.db(); tick = [0]
def rows(): return {i["path"]: i for i in d.state(c)["items"]}
def rescan():
    tick[0] += 5; d.scan(now=now + tick[0]); return rows()
under = lambda p, f: p == f or p.startswith(f + "/")
LISTED = []
real_scandir = os.scandir
def spy(path="."): LISTED.append(os.path.normpath(os.fspath(path))); return real_scandir(path)
LOCKS = []; real_lock = d.lock_take
def lock_spy(p, why): LOCKS.append(p); return real_lock(p, why)
d.lock_take = lock_spy

# ---- before any skip: which rows offer "Skip this folder", and what they skip
by = rescan(); before = {p: (i["code"], i["wasted"], i["fixable"]) for p, i in by.items()}
check("the planted world reads as expected: kids is outside Plex's folders, the linked and the copied downloads are a seeding name and a second copy, the lone file is an orphan",
      by[P["px_outside"]]["code"] == by[P["kid2"]]["code"] == by[P["copy_lib"]]["code"] == "NOT_IN_PLEX_FOLDER" and by[P["link_lib"]]["code"] == "REAL_COPY" and by[P["link_dl"]]["code"] == "LINKED_SEED"
      and by[P["copy_dl"]]["code"] == "DUPLICATE_COPY" and by[P["copy_dl"]]["twin"] == P["copy_lib"] and by[P["lone"]]["code"] == "ORPHAN", {k: by[P[k]]["code"] for k in ("px_outside", "kid2", "link_lib", "link_dl", "copy_dl", "lone")})
check("a row outside Plex's folders offers Skip this folder for the highest folder that holds only library files and none of Plex's folders",
      all(by[P[k]]["skip_dir"] == KIDS for k in ("px_outside", "kid2", "copy_lib")), {k: by[P[k]]["skip_dir"] for k in ("px_outside", "kid2", "copy_lib")})
check("an unsorted folder's row offers its folder too, and its sentence names the button", by[P["other"]]["skip_dir"] == f"{DATA}/stuff" and by[P["other"]]["plain"].endswith("Or press Skip this folder to leave it alone."), (by[P["other"]]["skip_dir"], by[P["other"]]["plain"]))
check("no other row offers a folder (a download, a bin, a file Plex shows, one Plex has not indexed)", not [p for p, i in by.items() if i["skip_dir"] and i["code"] not in d.SKIP_OFFER], [p for p, i in by.items() if i["skip_dir"] and i["code"] not in d.SKIP_OFFER])
check("the sentence of a row with a folder to skip names the button", "press Skip this folder if it is meant to stay out of Plex." in by[P["px_outside"]]["plain"], by[P["px_outside"]]["plain"])
V = lambda code, kind: (code, kind, 1, 0, None, "")
check("a file straight in a scanned folder is offered no folder: that would skip the whole scanned folder", d.skip_offer({f"{DATA}/Loose.Film.mkv": V("OTHER", "other")}) == {})
check("a folder that also holds a download or a recycle bin is never offered; the folder below it is",
      d.skip_offer({f"{DATA}/mix/a/A.mkv": V("OTHER", "other"), f"{DATA}/mix/torrents/B.mkv": V("ORPHAN", "download")}) == {f"{DATA}/mix/a/A.mkv": f"{DATA}/mix/a"})
check("a folder that holds one of Plex's folders, the holding bin or the lock folder is never offered",
      d.skip_offer({f"{DATA}/lib/x/A.mkv": V("NOT_IN_PLEX_FOLDER", "library")}, {"folders": [(f"{DATA}/lib/films", "Films")], "unread": []}) == {f"{DATA}/lib/x/A.mkv": f"{DATA}/lib/x"}
      and d.skip_offer({f"{DATA}/.dedupearr-holding/A.mkv": V("OTHER", "other")}) == {} and d.skip_offer({f"{d.LOCK_DIR}/A.mkv": V("OTHER", "other")}) == {})
check("a folder whose name only starts like a Plex folder is not inside it (#34)", d.skip_offer({f"{DATA}/films2/x/A.mkv": V("NOT_IN_PLEX_FOLDER", "library")}, {"folders": [(f"{DATA}/films", "Films")], "unread": []}) == {f"{DATA}/films2/x/A.mkv": f"{DATA}/films2"})

# ---- Skip this folder: the rows close at once, before any scan
kids_rows = sorted(p for p in by if under(p, KIDS)); reclaim0 = d.state(c)["reclaim_bytes"]
code, j = d.ui_skip(c, {"folder": KIDS + "/"}, "tester")
check("skipping a folder answers in words: which folder and how many rows left the list", code == 200 and j["changed"] and j["folder"] == KIDS and j["closed"] == len(kids_rows) == 4
      and j["note"] == d.SAY_SKIP_ADDED.format(folder=KIDS, rows="4 rows") and not j["warning"], (code, j))
now_rows = rows()
check("its rows close at once, without a scan", not [p for p in now_rows if under(p, KIDS)], [p for p in now_rows if under(p, KIDS)])
check("every other row is still there", set(now_rows) == set(by) - set(kids_rows), set(by) ^ set(now_rows))
check("the skip list is saved like a setting and says which folder and how many rows", d.SKIP_DIRS == [KIDS] and d.setting("SKIP_DIRS") == (KIDS, "page")
      and d.state(c)["skip"]["folders"] == [{"path": KIDS, "note": "", "rows": 4}], (d.SKIP_DIRS, d.state(c)["skip"]))
check("About lists the skipped folder, so a skip is never invisible, in a sentence that fits one folder", any(h["text"] == f"The scan skips 1 folder, and nothing in it is judged or fixed: {KIDS} (4 rows left the list)." for h in d.about(c)["health"]) and d.about(c)["settings"]["SKIP_DIRS"] == [KIDS], [h["text"] for h in d.about(c)["health"]][-6:])
check("Setup and the Settings tab list it too", d.setup_view(c)["skip"]["folders"][0]["path"] == KIDS and next(i for i in d.settings_view()["items"] if i["name"] == "SKIP_DIRS")["value"] == KIDS)
check("the Actions tab says who skipped what", any(a["kind"] == "skip" and a["path"] == KIDS and "tester" in a["detail"] and "4 rows left the list" in a["result"] for a in d.actions(c)), d.actions(c)[:2])
cp = now_rows[P["copy_dl"]]
check("until the next scan, a second copy of a file in the skipped folder keeps its verdict but offers no fix, and says why", cp["code"] == "DUPLICATE_COPY" and not cp["fixable"] and cp["wait"] == "Tied to a folder you skipped", (cp["code"], cp["fixable"], cp["wait"]))
code, j = d.ui_fix(c, P["copy_dl"])
check("... and pressing its fix is refused by name, in words, before any lock or plan", code == 409 and j["error"] == d.SAY_SKIP_FIX_TWIN and not LOCKS, (code, j, LOCKS))
check("the plan says the same", d.plan_fix(dict(c.execute("SELECT * FROM verdict WHERE path=?", (P["copy_dl"],)).fetchone()))[1] == [d.SAY_SKIP_FIX_TWIN])
code, j = d.ui_skip(c, {"folder": KIDS}); check("skipping it again changes nothing and says so", code == 200 and not j["changed"] and j["note"] == d.SAY_SKIP_ALREADY.format(folder=KIDS), j)
code, j = d.ui_skip(c, {"folder": KIDS + "/Small Film (2020)"}); check("a folder inside a skipped folder is already skipped, and the answer names the folder that does it", code == 200 and not j["changed"] and j["note"] == d.SAY_SKIP_INSIDE.format(folder=KIDS + "/Small Film (2020)", parent=KIDS) and d.SKIP_DIRS == [KIDS], j)

# ---- the next scan never walks it, and nothing elsewhere looks free because of it
LISTED.clear(); os.scandir = spy
try: by2 = rescan()
finally: os.scandir = real_scandir
check("the scan never lists the skipped folder or anything inside it", LISTED and not [p for p in LISTED if under(p, KIDS)], [p for p in LISTED if under(p, KIDS)])
check("the folders beside it are still scanned", f"{DATA}/media" in LISTED and f"{DATA}/media/movies" in LISTED and f"{DATA}/media/movies/Dune Part Two (2024)" in LISTED)
check("after the scan its rows are still closed", not [p for p in by2 if under(p, KIDS)])
ln = by2[P["link_dl"]]
check("a download linked into the skipped folder is Tied to a skipped folder: never waste, never fixed, not a decision", ln["code"] == "SKIPPED_LINK" and ln["wasted"] == 0 and not ln["fixable"] and not ln["needs_you"] and not ln["removable"], (ln["code"], ln["wasted"], ln["fixable"]))
check("its sentence says why, in words", "another name the scan does not see" in ln["plain"] and "would free no space" in ln["plain"] and ln["plain"].endswith("."), ln["plain"])
cp = by2[P["copy_dl"]]
check("a download an arr imported into the skipped folder is Tied to a skipped folder too, never a leftover", cp["code"] == "SKIPPED_LINK" and cp["twin"] == P["copy_lib"] and cp["wasted"] == 0 and not cp["fixable"], (cp["code"], cp["wasted"], cp["evidence"]))
check("its evidence names the import and the skipped folder", "imported it on" in cp["evidence"] and KIDS in cp["evidence"], cp["evidence"])
moved = {p: (before[p], (i["code"], i["wasted"], i["fixable"])) for p, i in by2.items() if p not in (P["link_dl"], P["copy_dl"]) and before.get(p) != (i["code"], i["wasted"], i["fixable"])}
check("every other row keeps its verdict, its waste and its button", not moved and set(by2) == set(by) - set(kids_rows), moved)
check("nothing more counts as space to get back than before the skip", d.state(c)["reclaim_bytes"] <= reclaim0 - by[P["copy_dl"]]["wasted"], (d.state(c)["reclaim_bytes"], reclaim0))

# ---- no fix ever touches the skipped folder, and a fix acts on what is true now
LOCKS.clear()
code, j = d.hold_file(c, P["px_outside"], "bin", "test"); check("moving a file in a skipped folder to the holding bin is refused by name, before the lock looks at the disk", code == 409 and j["error"] == d.SAY_SKIP_FIX and not LOCKS and os.path.exists(P["px_outside"]), (code, j, LOCKS))
code, j = d.hold_file(c, P["copy_dl"], "relink", "test", link_to=P["copy_lib"]); check("linking a download to a file in a skipped folder is refused the same way", code == 409 and j["error"] == d.SAY_SKIP_FIX_TWIN and not LOCKS, (code, j))
code, j = d.relink_fix(c, {"path": P["copy_dl"], "twin": P["copy_lib"], "code": "DUPLICATE_COPY"}, ["test"]); check("a relink to a file in a skipped folder is refused before either file is locked", code == 409 and j["error"] == d.SAY_SKIP_FIX_TWIN and not LOCKS, (code, j, LOCKS))
hidden = f"{KIDS}/Hidden/Lone.File.2017.mkv"; os.makedirs(os.path.dirname(hidden)); os.link(P["lone"], hidden)
code, j = d.hold_file(c, P["lone"], "bin", "test")
check("an orphan that got a second name inside the skipped folder after the scan is not moved: it would free nothing", code == 409 and j["error"] == d.SAY_SKIP_HIDDEN and os.path.exists(P["lone"]), (code, j))
os.remove(hidden); os.rmdir(os.path.dirname(hidden))

# ---- Undo: taking the folder off the list brings back exactly those rows
kept = c.execute("SELECT verdict FROM skipped_row WHERE path=?", (P["px_outside"],)).fetchone()[0]   # a row kept aside by a build with a column this one lacks
c.execute("UPDATE skipped_row SET verdict=? WHERE path=?", (json.dumps(dict(json.loads(kept), column_of_another_build=1)), P["px_outside"])); c.commit()
code, j = d.ui_skip(c, {"folder": KIDS, "remove": True}, "tester")
back = rows()
check("a row kept aside by another build (a column this one lacks) still comes back", P["px_outside"] in back and back[P["px_outside"]]["code"] == "NOT_IN_PLEX_FOLDER", sorted(back)[:3])
check("taking the folder off the list answers in words: how many rows came back", code == 200 and j["changed"] and j["back"] == 4 and j["note"] == d.SAY_SKIP_REMOVED.format(folder=KIDS, rows="4 rows"), (code, j))
check("exactly those rows are back at once, with the verdicts they had", sorted(p for p in back if under(p, KIDS)) == kids_rows and all(back[p]["code"] == by[p]["code"] for p in kids_rows), sorted(p for p in back if under(p, KIDS)))
check("the list is empty again and About no longer mentions it", d.SKIP_DIRS == [] and d.state(c)["skip"]["folders"] == [] and not any(KIDS in h["text"] for h in d.about(c)["health"]))
by3 = rescan()
check("the next scan judges the folder and its ties as before", {p: (i["code"], i["wasted"], i["fixable"]) for p, i in by3.items()} == before, {p: (before.get(p), i["code"]) for p, i in by3.items() if before.get(p) != (i["code"], i["wasted"], i["fixable"])})
# a file that changed while it was skipped, and one that arrived then, wait for the next scan
d.ui_skip(c, {"folder": KIDS}); blob(P["kid2"], 27, "kid-two-new"); newkid = blob(f"{KIDS}/New Kid (2022)/New Kid (2022).mkv", 28, "kid-new")
code, j = d.ui_skip(c, {"folder": KIDS, "remove": True}); back = rows()
check("a file that changed while its folder was skipped does not come back with its old verdict; one that arrived then is not shown yet", j["back"] == 3 and P["kid2"] not in back and newkid not in back and P["px_outside"] in back, (j, sorted(p for p in back if under(p, KIDS))))
by4 = rescan(); check("the next scan judges both", P["kid2"] in by4 and newkid in by4 and by4[newkid]["code"] == "NOT_IN_PLEX_FOLDER", sorted(p for p in by4 if under(p, KIDS)))

# ---- a torrent that also holds files in a skipped folder is never removed
tf = by4[P["tie_film"]]
code, j = d.ui_skip(c, {"folder": CLIPS}); tf2 = rescan()[P["tie_film"]]
check("before the skip, the pack's leftover waits for its other file; after it, the leftover is still not offered and says why",
      tf["code"] == "LEFTOVER" and not tf["fixable"] and tf2["code"] == "LEFTOVER" and not tf2["fixable"] and tf2["wait"] == "Tied to a folder you skipped" and tf2["skipped"] == {"how": "torrent", "client": "Deluge"}, (tf["fixable"], tf2["fixable"], tf2["wait"], tf2["skipped"]))
check("its plan says the torrent is left alone, in words", d.plan_fix(dict(c.execute("SELECT * FROM verdict WHERE path=?", (P["tie_film"],)).fetchone()))[1] == [d.SAY_SKIP_TORRENT_ROW])
row = dict(c.execute("SELECT * FROM verdict WHERE path=?", (P["tie_film"],)).fetchone()); row["skipped"] = None   # as if judged before the folder was skipped
code, j = d.remove_fix(c, row, ["test"])
check("a removal asks the client now: a torrent that holds files in a skipped folder is refused, its files stay", code == 409 and j["error"] == d.SAY_SKIP_TORRENT and os.path.exists(P["tie_film"]) and any(t["id"] == "tie" for t in world["deluge"]), (code, j))
d.ui_skip(c, {"folder": CLIPS, "remove": True})

# ---- folders that skip nothing, the whole scanned folder, and the busy guard
check("a folder outside every scanned folder is said to be one the scan never looks at anyway", d.skip_note("/elsewhere/home-videos") == d.SAY_SKIP_OUTSIDE)
check("a folder that holds the whole scanned folder says so", d.skip_note(TMP) == d.SAY_SKIP_WHOLE_ROOT.format(root=DATA) and d.skip_note(DATA) == d.SAY_SKIP_WHOLE_ROOT.format(root=DATA))
check("a folder that is not there says so (capitals count)", d.skip_note(f"{DATA}/Media/Kids") == d.SAY_SKIP_MISSING and d.skip_note(KIDS) == "")
code, j = d.ui_skip(c, {"folder": "/elsewhere/home-videos"})
check("skipping a folder outside every scanned folder is taken, and the answer says it skips nothing", code == 200 and j["changed"] and j["closed"] == 0 and j["warning"] == d.SAY_SKIP_OUTSIDE and d.SAY_SKIP_OUTSIDE in j["note"], j)
check("... and the page, Setup and About carry that note", d.state(c)["skip"]["folders"] == [{"path": "/elsewhere/home-videos", "note": d.SAY_SKIP_OUTSIDE, "rows": 0}]
      and any("/elsewhere/home-videos" in h["text"] and h["level"] == "warn" for h in d.about(c)["health"]) and d.SAY_SKIP_OUTSIDE in " ".join(next(i for i in d.settings_view()["items"] if i["name"] == "SKIP_DIRS")["notes"]))
check("a folder outside the scanned folders changes no verdict", {p: i["code"] for p, i in rescan().items()} == {p: i["code"] for p, i in by4.items()})
d.ui_skip(c, {"folder": "/elsewhere/home-videos", "remove": True})
d.SKIP_DIRS = [DATA]; LISTED.clear(); os.scandir = spy
try: walked = list(d.walk([DATA]))
finally: os.scandir = real_scandir; d.SKIP_DIRS = []
check("a scanned folder inside a skipped folder is not listed at all", walked == [] and LISTED == [], (len(walked), LISTED[:3]))
d.SCANNING["on"] = True
code, j = d.ui_skip(c, {"folder": KIDS}); code2, j2 = d.save_settings(c, {"set": {"SKIP_DIRS": KIDS}}, "tester")
d.SCANNING["on"] = False
check("while a scan runs the list does not change, in words", code == code2 == 409 and j["error"] == j2["error"] == d.SAY_SKIP_BUSY and d.SKIP_DIRS == [], (j, j2))

# ---- the setting itself
def refused(v):
    try: d.validate_setting("SKIP_DIRS", v); return ""
    except ValueError as e: return str(e)
check("a folder must be a full path", d.SAY_SKIP_FULL_PATH in refused("media/kids"))
check("a folder may not climb up with ..", d.SAY_SKIP_NO_UP in refused(f"{DATA}/media/../stuff"))
check("skipping / is refused", d.SAY_SKIP_NOT_ALL in refused("/") and d.SAY_SKIP_NOT_ALL in refused("//"))
check("a comma inside a folder name stays; doubled slashes, dots and trailing slashes are tidied; each folder once",
      d.validate_setting("SKIP_DIRS", "/data/tv/Love, Death & Robots/, /data//kids/./, /data/kids") == "/data/tv/Love, Death & Robots,/data/kids", d.validate_setting("SKIP_DIRS", "/data/tv/Love, Death & Robots/, /data//kids/./, /data/kids"))
check("an empty list is allowed (nothing is skipped)", d.validate_setting("SKIP_DIRS", " ") == "")
code, j = d.ui_skip(c, {"folder": "media/kids"}); check("Skip this folder with a path that is not a full path is refused in words", code == 400 and j["error"] == d.SAY_SKIP_FULL_PATH, j)
code, j = d.ui_skip(c, {"folder": ["/x"]}); check("... and so is a folder that is not text", code == 400, j)
code, j = d.ui_skip(c, {"folder": KIDS, "remove": True}); check("taking off a folder that is not on the list changes nothing and says so", code == 200 and not j["changed"] and j["note"] == d.SAY_SKIP_NOT_LISTED.format(folder=KIDS), j)
os.environ["SKIP_DIRS"] = f"/elsewhere/clips,{DATA}/../bad"; d.refresh_globals()
by5 = rows()
check("set on the container: the usable folders count, an entry that is not one is left out and named", d.SKIP_DIRS == ["/elsewhere/clips"] and d.state(c)["skip"]["left_out"] == [f"{DATA}/../bad: {d.SAY_SKIP_NO_UP}"]
      and d.state(c)["skip"]["locked"] and any(f"Left out of the folders to skip on the container: {DATA}/../bad" in h["text"] for h in d.about(c)["health"]), d.state(c)["skip"])
code, j = d.ui_skip(c, {"folder": KIDS}); code2, j2 = d.save_settings(c, {"set": {"SKIP_DIRS": KIDS}}, "tester")
check("set on the container: Skip this folder and the Settings tab are refused, in words", code == code2 == 409 and j["error"] == d.SAY_SKIP_LOCKED and d.SKIP_DIRS == ["/elsewhere/clips"], (j, j2))
check("set on the container: the row sentence says where to add the folder instead of naming a button", "add it to the folders to skip on the container." in by5[P["px_outside"]]["plain"], by5[P["px_outside"]]["plain"])
os.environ["SKIP_DIRS"] = "media/kids"; d.refresh_globals()
check("set on the container with no usable folder: About still names the entry it left out, as a sentence", d.SKIP_DIRS == [] and any(h["text"] == f"Left out of the folders to skip on the container: media/kids: {d.SAY_SKIP_FULL_PATH}" for h in d.about(c)["health"]), [h["text"] for h in d.about(c)["health"]][-3:])
os.environ["SKIP_DIRS"] = KIDS; d.refresh_globals(); by6 = rescan()
n_kids = len([p for p in by4 if under(p, KIDS)])
check("a list changed on the container closes the folder's rows when the next scan starts, and keeps them for later", not [p for p in by6 if under(p, KIDS)] and c.execute("SELECT COUNT(*) FROM skipped_row WHERE folder=?", (KIDS,)).fetchone()[0] == n_kids == 5)
os.environ["SKIP_DIRS"] = ""; d.refresh_globals(); by7 = rescan()
check("... and taken off there, they are back after the next scan", sorted(p for p in by7 if under(p, KIDS)) == sorted(p for p in by4 if under(p, KIDS)) and not c.execute("SELECT 1 FROM skipped_row").fetchone())

# ---- over HTTP: the same write gate as every change, and the answer the page reads
hp = socket.socket(); hp.bind(("127.0.0.1", 0)); hport = hp.getsockname()[1]; hp.close(); web = d.serve(hport, block=False); base = f"http://127.0.0.1:{hport}"
def post(p, body, headers=None):
    req = urllib.request.Request(base + p, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "Origin": base, **(headers or {})}, method="POST")
    try: r = urllib.request.urlopen(req, timeout=10); return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")
st, j = post("/api/skip", {"folder": KIDS}, {"X-Forwarded-For": "203.0.113.4"})
check("through a reverse proxy without a sign-in, skipping is refused like every change, in words", st == 403 and j["error"].startswith("Folders can only be skipped") and d.SKIP_DIRS == [], (st, j))
st, j = post("/api/skip", {"folder": KIDS}, {"Origin": "https://evil.example"}); check("a page on another site cannot skip a folder", st == 403 and d.SKIP_DIRS == [], (st, j))
st, j = post("/api/skip", {"folder": KIDS})
check("from the page at home it works, and the answer carries what the page shows", st == 200 and j["ok"] and j["changed"] and j["closed"] == n_kids and j["skip"]["folders"][0]["path"] == KIDS and j["note"].endswith("."), (st, j))
st, j = post("/api/skip", {"folder": KIDS, "remove": True}); check("Undo over HTTP brings the rows back", st == 200 and j["back"] == n_kids and d.SKIP_DIRS == [], (st, j))
st, j = post("/api/skip", {"folder": "kids"}); check("a folder that is not a full path is refused in words over HTTP too", st == 400 and j["error"] == d.SAY_SKIP_FULL_PATH, (st, j))
web.shutdown()

# ---- plain words
CODE = re.compile(r"\b[A-Z]{3,}_[A-Z_]{3,}\b")
for name in [n for n in dir(d) if n.startswith("SAY_SKIP_")]:
    t = getattr(d, name).format(folder="/data/media/kids", parent="/data/media", rows="2 rows", root="/data")
    check(f"{name}: a full sentence, no code or setting name", t[0].isupper() and t.endswith(".") and not CODE.search(t), t)
for v in ({"code": "SKIPPED_LINK", "size": 1, "twin": None}, {"code": "SKIPPED_LINK", "size": 1, "twin": "/data/media/kids/Film (2020)/Film (2020).mkv"}):
    t = d.sentence(v); check(f"Tied to a skipped folder ({'imported' if v['twin'] else 'linked'}): plain, no path, says what brings it back", not CODE.search(t) and "/data/" not in t and ".mkv" not in t and "skip list" in t and t.endswith("."), t)
check("Tied to a skipped folder is never waste, never a decision, never fixed", "SKIPPED_LINK" not in d.NEEDS_YOU and "SKIPPED_LINK" not in d.FIXABLE and "SKIPPED_LINK" not in d.RECLAIM)
check("no error was logged on the way", not d.ERRORS, d.ERRORS[-3:])
c.close(); srv.shutdown()
print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed"); sys.exit(0 if all(results) else 1)
