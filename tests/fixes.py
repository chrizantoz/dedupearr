"""Phase 3 gate: a 'fix' in dry run must leave the disk and the clients exactly as they were, every fixable row must have a plan in plain words,
a fix never runs during a scan, and every attempt is written to the actions log. Run: python tests/fixes.py   Exit 1 on failure."""
import os, sys, json, time, tempfile, socket, hashlib, atexit, shutil, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
TMP = tempfile.mkdtemp(prefix="dedupearr-fix-"); DATA = os.path.join(TMP, "data")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # the fake disk goes when the test ends, pass or fail (#36)
import fake_disk, mock_clients  # noqa: E402
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close(); M = f"http://127.0.0.1:{port}"
now = time.time(); P = fake_disk.build(DATA, now); P.update(mock_clients.extra_files(DATA, fake_disk.blob)); world = mock_clients.world_for(P, DATA); srv = mock_clients.start(world, port)
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, MIN_SIZE_MB="1", HASH_BUDGET_MB="100", CLIENT_TIMEOUT="5", FIX_MODE="dryrun", **mock_clients.env_for(M))
import dedupearr as d  # noqa: E402
fake_disk.planted_times(d)   # #48: files planted with an old date arrived on that date
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:240]}]"))
def snapshot(root):
    out = {}
    for dp, dn, fn in os.walk(root):
        for f in fn:
            p = os.path.join(dp, f); st = os.lstat(p); out[p] = (st.st_ino, st.st_size, st.st_nlink, hashlib.blake2b(open(p, "rb").read(), digest_size=8).hexdigest() if os.path.isfile(p) else "")
    return out
d.scan(now=now); c = d.db(); S = d.state(c); by = {i["path"]: i for i in S["items"]}
fixable = [i for i in S["items"] if i["fixable"]]
check("fixable rows exist and all of them need a decision", fixable and all(i["needs_you"] for i in fixable), len(fixable))
check("a row still seeding is not fixable, an orphan is", not by[P["hdr_dl"]]["fixable"] and by[P["look_dl"]]["fixable"] and by[P["look_dl"]]["code"] == "ORPHAN")
before = snapshot(DATA); client_before = json.dumps(world.get("deluge")) + json.dumps(world.get("nzbget"))
plain = True
for i in fixable:
    code, obj = d.ui_fix(c, i["path"])
    ok = code == 200 and obj.get("dry_run") is True and obj["steps"] and all(st.endswith(".") and "/data/" not in st.replace(DATA, "/data") or "holding bin" in st for st in obj["steps"])
    if not ok: plain = False; print("   ", code, obj)
check("every fixable row gets a dry-run plan in full sentences", plain)
check("the dry run changed nothing on disk (same inodes, sizes, link counts, contents)", snapshot(DATA) == before)
check("the dry run told no client to remove anything", "_removed" not in world and "_nz_edits" not in world and json.dumps(world.get("deluge")) + json.dumps(world.get("nzbget")) == client_before)
check("every attempt is in the actions log as a dry run", len(d.actions(c)) == len(fixable) and all(a["mode"] == "dryrun" for a in d.actions(c)), len(d.actions(c)))
code, obj = d.ui_fix(c, P["hdr_dl"]); check("a still-seeding copy is refused with the seeding sentence, not a code", code == 400 and "still seeding" in obj["error"], obj)
code, obj = d.ui_fix(c, P["real_lib"]); check("a fine file is refused in plain words", code == 400 and "Nothing to fix" in obj["error"], obj)
code, obj = d.ui_fix(c, "/nowhere/x.mkv"); check("an unknown file is refused", code == 404)
d.SCANNING["on"] = True; code, obj = d.ui_fix(c, fixable[0]["path"]); d.SCANNING["on"] = False
check("a fix during a scan is refused (never race the scan)", code == 409 and "scan is running" in obj["error"], obj)
rel = next((i for i in fixable if i["code"] == "DUPLICATE_COPY"), None)
if rel: code, obj = d.ui_fix(c, rel["path"]); check("the relink plan keeps the client seeding and ends with the undo window", obj["kind"] == "relink" and any("hardlink" in st for st in obj["steps"]) and "Undo" in obj["steps"][-1], obj.get("steps"))
lo = next((i for i in fixable if i["code"] == "LEFTOVER" and i["client"]), None)
if lo: code, obj = d.ui_fix(c, lo["path"]); check("a leftover's plan names the client and the holding bin", obj["kind"] == "remove" and any(lo["client"]["client"] in st for st in obj["steps"]) and any("holding bin" in st for st in obj["steps"]), obj.get("steps"))
a = d.about(c); check("About says fixes are a dry run", any("dry run" in h["text"] for h in a["health"]))
check("the page state carries the fix mode and the holding bin path", S["fix_mode"] == "dryrun" and S["holding_dir"].startswith(DATA))
# ---- P3.1: the holding bin. FIX_MODE=on moves an orphan into the bin (nothing deleted), Put back undoes it, the purge waits HOLD_DAYS
d.FIX_MODE = "on"; d.scan(now=now); c = d.db(); orphan = P["look_dl"]; st0 = os.lstat(orphan)
code, obj = d.ui_fix(c, orphan); held = d.holding(c)["items"]
check("on: an orphan moves into the holding bin, same inode, nothing deleted", code == 200 and not obj["dry_run"] and not os.path.exists(orphan) and os.lstat(obj["dest"]).st_ino == st0.st_ino and obj["dest"].startswith(d.HOLDING_DIR + os.sep), obj)
check("on: the bin lists it with the days left, the row leaves the page", len(held) == 1 and held[0]["orig"] == orphan and held[0]["days_left"] > d.HOLD_DAYS - 0.1 and orphan not in {i["path"] for i in d.state(c)["items"]}, held)
check("on: the move is in the actions log as done, with its undo", any(a["mode"] == "on" and a["path"] == orphan and a["undo"] for a in d.actions(c)))
d.scan(now=now); check("the next scan does not list the holding bin as library or downloads", not any(i["path"].startswith(d.HOLDING_DIR) for i in d.state(c)["items"]))
rel = next((i for i in d.state(c)["items"] if i["fixable"] and i["fix_kind"] == "relink"), None)
d.LIVE_KINDS.discard("relink")
if rel: code, obj = d.ui_fix(c, rel["path"]); d.LIVE_KINDS.add("relink"); check("on: a fix kind not switched on yet still only runs as a dry run", code == 200 and obj["dry_run"] and os.path.exists(rel["path"]) and "not switched on yet" in obj["note"], obj)
open(orphan, "wb").write(b"new file at the old place")
code, obj = d.restore_held(c, held[0]["id"]); check("Put back refuses when something new sits at the old place", code == 409 and "old place" in obj["error"] and os.path.exists(obj.get("dest") or d.hold_target(orphan, now)) is not None, obj)
os.remove(orphan); code, obj = d.restore_held(c, held[0]["id"])
check("Put back returns the same file to its old place and empties the bin", code == 200 and os.lstat(orphan).st_ino == st0.st_ino and d.holding(c)["items"] == [] and not os.path.exists(os.path.join(d.HOLDING_DIR, time.strftime("%Y-%m-%d", time.localtime(now)))), obj)
check("Put back twice is refused", d.restore_held(c, held[0]["id"])[0] == 409)
d.scan(now=now); code, obj = d.ui_fix(c, orphan); hid = obj.get("held_id")
open(orphan + ".tmp", "wb").close(); os.remove(orphan + ".tmp")
n, b = d.purge_holding(c, now + (d.HOLD_DAYS - 1) * 86400); check("the purge keeps a file whose days have not run out", n == 0 and os.path.exists(obj["dest"]))
n, b = d.purge_holding(c, now + (d.HOLD_DAYS + 1) * 86400); check("after its days the purge deletes it and logs it", n == 1 and not os.path.exists(obj["dest"]) and any(a["kind"] == "purge" for a in d.actions(c)), (n, b))
check("a purged file cannot be put back", d.restore_held(c, hid)[0] == 409)
# ---- 'Delete all now' (owner ask 2026-11-24): the holding bin emptied by hand, before the days run out
for k in ("purge1", "purge2", "purge3"): fake_disk.blob(os.path.join(DATA, "torrents", "tv", f"Nobody.Knows.{k}.mkv"), 2, "unique-" + k)
d.scan(now=now); PG = [os.path.join(DATA, "torrents", "tv", f"Nobody.Knows.{k}.mkv") for k in ("purge1", "purge2", "purge3")]
dests = [d.ui_fix(c, p)[1]["dest"] for p in PG]; check("delete all now: three files wait in the holding bin", len(d.holding(c)["items"]) == 3 and all(os.path.exists(x) for x in dests))
IDS = lambda: [h["id"] for h in d.holding(c)["items"]]   # QA round 7, MEDIUM-1: the page sends the list it showed
code, obj = d.ui_purge(c, None, IDS()); check("delete all now: refused without sure=true, nothing is deleted", code == 400 and "for good" in obj["error"] and all(os.path.exists(x) for x in dests), (code, obj))
code, obj = d.ui_purge(c, "yes", IDS()); check("delete all now: only a real true counts", code == 400 and all(os.path.exists(x) for x in dests), (code, obj))
d.SCANNING["on"] = True; code, obj = d.ui_purge(c, True, IDS()); d.SCANNING["on"] = False; check("delete all now: refused during a scan", code == 409 and all(os.path.exists(x) for x in dests), (code, obj))
open(dests[2], "ab").write(b"x"); keep_hid = next(h["id"] for h in d.holding(c)["items"] if h["orig"] == PG[2])
n_before = d.purge_holding(c, now)[0]; check("the nightly purge still leaves fresh files alone", n_before == 0 and all(os.path.exists(x) for x in dests))
code, obj = d.ui_purge(c, True, IDS()); left = d.holding(c)["items"]
check("delete all now: every file that is still the one that went in is deleted, days left or not", code == 200 and obj["done"] == 2 and not os.path.exists(dests[0]) and not os.path.exists(dests[1]) and "for good" in obj["note"], (code, obj))
check("delete all now: a file that changed inside the bin is left alone and says why", os.path.exists(dests[2]) and obj["left"] == 1 and len(left) == 1 and left[0]["id"] == keep_hid and "not the file that went in" in left[0]["note"] and "left alone" in obj["note"], (obj, left))
check("delete all now: each deletion is written on the Actions tab as yours", sum(1 for a in d.actions(c) if a["kind"] == "purge" and "you emptied" in a["detail"]) == 2, [a for a in d.actions(c)][:3])
check("delete all now: a deleted file cannot be put back", d.restore_held(c, next(r["id"] for r in c.execute("SELECT id FROM held WHERE orig=?", (PG[0],))))[0] == 409)
os.remove(dests[2]); code, obj = d.ui_purge(c, True, IDS()); check("delete all now: a file already gone from the bin is cleared from the list", code == 200 and d.holding(c)["items"] == [], (code, obj))
code, obj = d.ui_purge(c, True, IDS()); check("delete all now: an empty bin says so", code == 200 and obj["done"] == 0 and "already empty" in obj["note"], (code, obj))
for k in ("stray1", "stray2"): fake_disk.blob(os.path.join(DATA, "torrents", "tv", f"Nobody.Knows.{k}.mkv"), 2, "unique-" + k)
d.scan(now=now); bins = [i for i in d.state(c)["items"] if i["fixable"] and i["fix_kind"] == "bin"]
check("the test world has orphans left to move", len(bins) >= 2, [i["path"] for i in bins])
chg = bins[0]
with open(chg["path"], "ab") as fh: fh.write(b"grown since the scan")
code, obj = d.ui_fix(c, chg["path"]); check("a file that changed since the scan is not moved", code == 409 and os.path.exists(chg["path"]) and "changed since" in obj["error"], obj)
ro = os.path.join(TMP, "ro-hold"); os.makedirs(ro); os.chmod(ro, 0o500); old = d.HOLDING_DIR; d.HOLDING_DIR = os.path.join(ro, "bin"); d.scan(now=now)
tgt = next((i for i in d.state(c)["items"] if i["fixable"] and i["fix_kind"] == "bin"), None)
check("a read-only test target exists", tgt is not None)
if tgt and os.geteuid() != 0:
    code, obj = d.ui_fix(c, tgt["path"]); check("a read-only place says so in plain words and moves nothing", code == 409 and "read-only" in obj["error"] and os.path.exists(tgt["path"]), obj)
os.chmod(ro, 0o700); d.HOLDING_DIR = old; d.FIX_MODE = "dryrun"
# CodeQL #3-#8 (2026-11-12): the holding bin acts only on a file the last scan recorded, before it touches the disk
stray = os.path.join(DATA, "not-scanned.mkv"); open(stray, "wb").write(b"x" * 2048); d.FIX_MODE = "on"
code_, obj_ = d.hold_file(c, stray, "test", "test"); check("a file inside the folders that the scan never recorded is refused and stays put", code_ == 409 and os.path.exists(stray) and "no record" in obj_["error"], (code_, obj_))
os.remove(stray); d.FIX_MODE = "dryrun"
# ---- P3.2 (2026-11-14): remove a leftover or second copy through the client. The file goes to the holding bin, the client forgets the torrent and keeps its files
d.FIX_MODE = "on"; d.scan(now=now); scary = P["other_dl"]; T = next(t for t in world["deluge"] if t["id"] == "scary"); T0 = dict(T); ino = os.lstat(scary).st_ino
row = lambda p: next((i for i in d.state(c)["items"] if i["path"] == p), None)
check("the test world has a download whose seeding is done and whose torrent is still in the client", row(scary) and row(scary)["fix_kind"] == "remove" and row(scary)["client"]["id"] == "scary", row(scary))
T.update(ratio=0.1, seeding_time=86400, private=True); code, obj = d.ui_fix(c, scary)
check("remove: the client is asked again first; a torrent no longer past the rule is left alone", code == 409 and "seeding rule" in obj["error"] and os.path.exists(scary) and "_removed" not in world, (code, obj))
T.update(T0); T.pop("private", None); big = fake_disk.blob(os.path.join(os.path.dirname(scary), "Scary.Movie.2026.Extras.mkv"), 2, "scary-extras"); T["files"] = T0["files"] + [os.path.basename(big)]; code, obj = d.ui_fix(c, scary)
check("remove: a torrent that holds another large file the scan never judged is left alone", code == 409 and "no verdict" in obj["error"] and os.path.exists(scary) and "_removed" not in world, (code, obj))
os.remove(big); open(big[:-4] + ".nfo", "w").write("release notes"); T["files"] = T0["files"] + [os.path.basename(big)[:-4] + ".nfo"]
world["_remove_fails"] = True; code, obj = d.ui_fix(c, scary)
check("remove: when the client refuses, the file goes straight back and nothing is left in the bin", code == 502 and "back in its place" in obj["error"] and os.lstat(scary).st_ino == ino and d.holding(c)["items"] == [] and any(t["id"] == "scary" for t in world["deluge"]), (code, obj))
world.pop("_remove_fails"); d.scan(now=now); world["_down"] = {"deluge"}; code, obj = d.ui_fix(c, scary); world.pop("_down")
check("remove: a client that does not answer means nothing is changed", code == 502 and "did not answer" in obj["error"] and os.path.exists(scary) and d.holding(c)["items"] == [], (code, obj))
code, obj = d.ui_fix(c, scary); held = d.holding(c)["items"]
check("remove: the file moves to the holding bin (same file, nothing deleted) and the client forgets the torrent but keeps its files", code == 200 and not obj["dry_run"] and not os.path.exists(scary) and os.lstat(obj["dest"]).st_ino == ino and world.get("_removed") == [("scary", False)] and not any(t["id"] == "scary" for t in world["deluge"]), (code, obj, world.get("_removed")))
check("remove: the bin says the torrent is gone and the note says what Put back returns", len(held) == 1 and "torrent" in held[0]["note"] and "not the torrent" in obj["note"], (held, obj.get("note")))
check("remove: both steps are in the actions log", sum(1 for a in d.actions(c) if a["mode"] == "on" and a["path"] == scary and a["kind"] == "remove" and "refused" not in a["result"] and "would not" not in a["result"]) >= 2)
code, obj = d.restore_held(c, held[0]["id"]); check("remove: Put back returns the same file to its old place", code == 200 and os.lstat(scary).st_ino == ino, obj)
world["deluge"].append(dict(T0)); d.scan(now=now); world["deluge"] = [t for t in world["deluge"] if t["id"] != "scary"]; n_rm = len(world["_removed"]); code, obj = d.ui_fix(c, scary)
check("remove: a torrent already gone from the client needs no client call; the file still goes to the bin", code == 200 and not os.path.exists(scary) and len(world["_removed"]) == n_rm, (code, obj))
for key, who in (("unmatched", "no client"), ("usenet", "NZBGet")):
    rw = row(P[key]); code, obj = d.ui_fix(c, P[key]) if rw and rw["fix_kind"] == "remove" else (0, rw)
    check(f"remove: a leftover with {who} goes to the holding bin and no client is told anything", code == 200 and not os.path.exists(P[key]) and len(world["_removed"]) == n_rm and "_nz_edits" not in world, (code, obj))
# P2.3 (2026-11-18): rTorrent is read, but Dedupearr cannot remove torrents from it yet, so its leftover keeps its file where rTorrent expects it
rl = row(P["rt_left"]); vrl = dict(c.execute("SELECT * FROM verdict WHERE path=?", (P["rt_left"],)).fetchone())
code, obj = d.ui_fix(c, P["rt_left"]); code2, obj2 = d.remove_fix(c, vrl, ["x"])
check("remove: an rTorrent leftover past the rule has no button, the fix is refused in words and the file stays where rTorrent expects it",
      rl and rl["code"] == "LEFTOVER" and not rl["fixable"] and code == 400 and code2 == 409 and "cannot remove torrents" in obj2.get("error", "") and os.path.exists(P["rt_left"]) and "_writes" not in world, (rl and rl["fixable"], code, code2, obj2))
RT = next(t for t in world["rtorrent"] if t["id"] == "B1B2C3D4E5F60718293A4B5C6D7E8F9012345678"); world["rtorrent"].remove(RT); code3, obj3 = d.remove_fix(c, vrl, ["x"]); world["rtorrent"].append(RT)
check("remove: an rTorrent row stays refused even when rTorrent no longer lists the torrent at fix time; the next scan judges the file again", code3 == 409 and "cannot remove torrents" in obj3.get("error", "") and os.path.exists(P["rt_left"]), (code3, obj3))
d.client_remove({"client": "qBittorrent", "id": "abc123", "name": "x"}); check("remove: qBittorrent is told to keep the files too", world["_removed"][-1] == ("abc123", "false"), world["_removed"][-1])
# ---- #24: a held file keeps the magnet link of the torrent it came from, so Put back can offer it. Dedupearr never adds a torrent to any client
import urllib.parse as up  # noqa: E402
sent = []; _hj = d.http_json
def _spy(url, data=None, *a, **k): sent.append(url + " " + json.dumps(data)[:120]); return _hj(url, data, *a, **k)
d.http_json = _spy; HX = "0123456789abcdef0123456789abcdef01234567"; TRK = "udp://tracker.example.org:1337/announce"
for h in d.holding(c)["items"]:
    if h["orig"] == scary: d.restore_held(c, h["id"])
world["deluge"] = [t for t in world["deluge"] if t["id"] not in ("scary", HX)] + [dict(T0, id=HX, trackers=[TRK])]; d.scan(now=now)
code, obj = d.ui_fix(c, scary); hm = [h for h in d.holding(c)["items"] if h["orig"] == scary]; m = hm[0]["magnet"] if hm else ""; q = up.parse_qs(m.partition("?")[2])
check("magnet: removing a torrent through its client keeps its magnet link with the held file", code == 200 and len(hm) == 1 and m.startswith("magnet:?"), (code, obj, hm))
check("magnet: the link is a valid magnet URI with the torrent's info-hash, its name and the tracker the client reported", q.get("xt") == ["urn:btih:" + HX] and q.get("dn") == [T0["name"]] and q.get("tr") == [TRK], m)
code, obj = d.restore_held(c, hm[0]["id"]) if hm else (0, {}); check("magnet: Put back still offers the link once the row has left the bin", code == 200 and obj.get("magnet") == m, obj)
world["deluge"].append(dict(T0, id=HX)); d.scan(now=now); world["deluge"] = [t for t in world["deluge"] if t["id"] != HX]; code, obj = d.ui_fix(c, scary)
hm = [h for h in d.holding(c)["items"] if h["orig"] == scary]; q = up.parse_qs((hm[0]["magnet"] if hm else "").partition("?")[2])
check("magnet: a torrent already gone from its client still leaves a link built from the scan's info-hash, with no tracker", code == 200 and q.get("xt") == ["urn:btih:" + HX] and "tr" not in q, (code, hm))
# ---- 'Move all shown' (2026-11-14): many plain moves in one press, each through the same checks; a torrent removal never rides along
hid = next(h["id"] for h in d.holding(c)["items"] if h["orig"] == scary); d.restore_held(c, hid); world["deluge"].append(dict(T0))
B = [os.path.join(DATA, "torrents", "tv", f"Nobody.Knows.bulk{k}.mkv") for k in (1, 2, 3, 4)]
for k, b in enumerate(B): fake_disk.blob(b, 2, f"unique-bulk{k}")
d.scan(now=now); c.execute("INSERT INTO ignored(path, at) VALUES(?, ?)", (B[3], now)); c.commit()
check("move all: plain moves are marked for it, a torrent removal is not", all(row(b)["bulk"] for b in B[:3]) and row(scary)["fixable"] and not row(scary)["bulk"] and not row(B[3])["bulk"], [row(b)["bulk"] for b in B] + [row(scary)["bulk"]])
with open(B[2], "ab") as fh: fh.write(b"grown since the scan")
n_rm = len(world["_removed"]); ask = B + [scary, "/data/never-scanned.mkv", B[0]]
d.FIX_MODE = "dryrun"; code, obj = d.ui_fix_all(c, ask); check("move all: refused while fixes are a dry run, nothing moves", code == 403 and all(os.path.exists(b) for b in B), (code, obj)); d.FIX_MODE = "on"
d.SCANNING["on"] = True; code, obj = d.ui_fix_all(c, ask); d.SCANNING["on"] = False; check("move all: refused during a scan", code == 409 and os.path.exists(B[0]), (code, obj))
code, obj = d.ui_fix_all(c, ["/data/x.mkv"] * 0 + [f"/data/{i}.mkv" for i in range(d.BULK_MAX + 1)]); check("move all: a list that is too long is refused whole", code == 400 and "narrow" in obj["error"], (code, obj))
code, obj = d.ui_fix_all(c, ask); why = {k["path"]: k["error"] for k in obj.get("skipped", [])}
check("move all: the plain moves go to the holding bin and the answer counts them", code == 200 and obj["done"] == 2 and not os.path.exists(B[0]) and not os.path.exists(B[1]) and sum(1 for h in d.holding(c)["items"] if h["orig"] in B) == 2, (code, obj))
check("move all: a file that changed is left alone and named, the rest still went", os.path.exists(B[2]) and "changed since" in why.get(B[2], ""), why)
check("move all: a row that removes a torrent is left alone and no client is told anything", os.path.exists(scary) and "own row" in why.get(scary, "") and len(world["_removed"]) == n_rm, why)
check("move all: an ignored file and a file the scan never saw are left alone", os.path.exists(B[3]) and "ignore" in why.get(B[3], "") and "not in the last scan" in why.get("/data/never-scanned.mkv", ""), why)
check("move all: the note says how many moved and how many were left, in words", "Moved 2 files" in obj["note"] and "4 were left alone" in obj["note"], obj["note"])
# ---- P3.3 (2026-11-14): relink an identical copy. Compare every byte, copy to the holding bin, hardlink in its place; the client keeps seeding and is told nothing
dl, lib = P["dup_dl"], P["dup_lib"]; TD = next(t for t in world["deluge"] if t["id"] == "dup1"); TD.update(ratio=0.01, seeding_time=3600, private=True); d.scan(now=now); n_rm = len(world["_removed"])
r0 = row(dl); ino_dl, ino_lib = os.lstat(dl).st_ino, os.lstat(lib).st_ino
check("relink: an identical copy that still seeds can be relinked now (it keeps seeding), and never rides along with 'Move all'", r0 and r0["fix_kind"] == "relink" and r0["fixable"] and not r0["removable"] and not r0["bulk"] and ino_dl != ino_lib, r0)
vrow = dict(c.execute("SELECT * FROM verdict WHERE path=?", (dl,)).fetchone()); vdl = dict(vrow, client=json.dumps(dict(json.loads(vrow["client"]), finished=False)))
code, obj = d.relink_fix(c, vdl, ["x"]); check("relink: a file the client is still downloading is left alone", code == 409 and "still downloading" in obj["error"] and os.lstat(dl).st_ino == ino_dl, (code, obj))
check("relink: the plan for a file still downloading says so instead of offering steps", d.plan_fix(vdl)[0] is None and "still downloading" in d.plan_fix(vdl)[1][0])
with open(lib, "r+b") as fh: fh.seek(2 * 1024 * 1024 + 7); keep = fh.read(1); fh.seek(-1, 1); fh.write(bytes([keep[0] ^ 1]))
code, obj = d.ui_fix(c, dl); check("relink: one different byte in the middle and nothing is changed (no checksum from the scan is trusted)", code == 409 and "not identical" in obj["error"] and os.lstat(dl).st_ino == ino_dl and os.lstat(lib).st_nlink == 1 and not any(h["orig"] == dl for h in d.holding(c)["items"]), (code, obj))
with open(lib, "r+b") as fh: fh.seek(2 * 1024 * 1024 + 7); fh.write(keep)
_link = os.link
def _nolink(a, b): raise OSError(18, "Invalid cross-device link")
os.link = _nolink; code, obj = d.ui_fix(c, dl); os.link = _link
check("relink: when the hardlink cannot be made, the copy goes straight back and the bin stays empty of it", code == 409 and "back in its place" in obj["error"] and os.lstat(dl).st_ino == ino_dl and not any(h["orig"] == dl for h in d.holding(c)["items"]), (code, obj))
d.scan(now=now); code, obj = d.ui_fix(c, dl); held = [h for h in d.holding(c)["items"] if h["orig"] == dl]
check("relink: both names are one file, the old copy waits in the holding bin, nothing was deleted", code == 200 and os.lstat(dl).st_ino == ino_lib and os.lstat(lib).st_nlink == 2 and len(held) == 1 and os.lstat(obj["dest"]).st_ino == ino_dl, (code, obj))
check("relink: the client is told nothing and the note says it keeps seeding", len(world["_removed"]) == n_rm and "keeps seeding" in obj["note"] and "Put back" in obj["note"], obj.get("note"))
d.scan(now=now); check("relink: the next scan sees a real copy and a linked seed, and leaves the holding bin alone", row(dl)["code"] == "LINKED_SEED" and row(lib)["code"] == "REAL_COPY" and os.path.exists(obj["dest"]), (row(dl)["code"], row(lib)["code"]))
code, obj2 = d.restore_held(c, held[0]["id"]); check("relink: Put back swaps the old copy back in and the library file is a single name again", code == 200 and os.lstat(dl).st_ino == ino_dl and os.lstat(lib).st_nlink == 1 and os.lstat(lib).st_ino == ino_lib, (code, obj2))
d.scan(now=now); code, obj = d.ui_fix(c, dl); hid = next(h["id"] for h in d.holding(c)["items"] if h["orig"] == dl); os.remove(dl); open(dl, "wb").write(b"something new at the old name")
code, obj2 = d.restore_held(c, hid); check("relink: Put back never overwrites something new at the old name", code == 409 and "something new" in obj2["error"] and open(dl, "rb").read() == b"something new at the old name", (code, obj2))
os.remove(dl); os.link(lib, dl); os.remove(lib); code, obj2 = d.restore_held(c, hid)
check("relink: Put back never replaces the last name of the library file", code == 409 and os.lstat(dl).st_ino == ino_lib, (code, obj2))
os.link(dl, lib); code, obj2 = d.restore_held(c, hid); d.scan(now=now)
d.FIXING["path"] = "/busy"; code, obj = d.ui_fix(c, dl); sc = d.scan(now=now); d.FIXING["path"] = None
check("relink: while one long fix runs, another fix and a scan both wait", code == 409 and "another fix" in obj["error"] and sc is None, (code, obj, sc))
code, obj = d.ui_fix(c, dl, background=True); t0 = time.time()
while d.FIXING["path"] and time.time() - t0 < 20: time.sleep(0.05)
last = d.FIXING["last"] or {}
check("relink: from the page it runs beside the page and leaves its result for the row", code == 202 and obj.get("started") and last.get("ok") and last.get("path") == dl and d.FIXING["done"] == d.FIXING["total"] > 0 and os.lstat(dl).st_ino == ino_lib, (d.FIXING, code))
check("relink: the page state carries the progress and the last result", d.state(c)["fixing"]["last"]["path"] == dl and "relink" in d.state(c)["live_kinds"])
# ---- P3.4 (2026-11-14): an old recycle-bin file goes to the holding bin like everything else; no fix deletes directly
d.scan(now=now); bo = row(P["bin_old"]); bn = row(P["bin_new"]); ino_b = os.lstat(P["bin_old"]).st_ino
check("old bin: an old recycle-bin file can be moved and rides along with 'Move all'; a recent one has no fix", bo and bo["fix_kind"] == "empty" and bo["fixable"] and bo["bulk"] and not bn["fixable"], (bo, bn))
code, obj = d.ui_fix(c, P["bin_new"]); check("old bin: a file still inside your recycle rule is refused", code == 400 and os.path.exists(P["bin_new"]), (code, obj))
code, obj = d.ui_fix(c, P["bin_old"]); check("old bin: the file moves to the holding bin, same file, nothing deleted", code == 200 and not obj["dry_run"] and not os.path.exists(P["bin_old"]) and os.lstat(obj["dest"]).st_ino == ino_b and not any("for good" in s_ for s_ in obj["steps"]), (code, obj))
hid = next(h["id"] for h in d.holding(c)["items"] if h["orig"] == P["bin_old"]); code, obj = d.restore_held(c, hid)
check("old bin: Put back returns it to its recycle bin", code == 200 and os.lstat(P["bin_old"]).st_ino == ino_b, (code, obj))
# ---- P3.5 (2026-11-15): a torrent with several files (a season pack) goes as a whole or not at all
pk = os.path.join(DATA, "torrents", "tv", "Pack.Show.S01.1080p.BluRay-GRP"); lb = os.path.join(DATA, "media", "tv", "Pack Show", "Season 01")
E = {k: os.path.join(pk, f"Pack.Show.S01E0{k}.1080p.BluRay-GRP.mkv") for k in (1, 2, 3, 4)}; LB = {k: os.path.join(lb, f"Pack Show - S01E0{k}.mkv") for k in (1, 2, 3)}
for k in (1, 2): fake_disk.blob(E[k], 4 + k, f"pack-e{k}"); fake_disk.blob(LB[k], 4 + k, f"pack-e{k}")
with open(LB[1], "r+b") as fh: fh.seek(100); fh.write(b"tagged-in-place")   # E01: stored twice, header differs; E02: stored twice, identical
fake_disk.blob(LB[3], 3, "pack-e3"); os.link(LB[3], E[3])   # E03: a hardlink, costs nothing
fake_disk.blob(E[4], 7, "pack-e4-only-copy")   # E04: in no library at all
TP = {"id": "pack1", "name": "Pack.Show.S01.1080p.BluRay-GRP", "save_path": os.path.join(DATA, "torrents", "tv"), "files": [os.path.relpath(E[k], os.path.join(DATA, "torrents", "tv")) for k in (1, 2, 3, 4)], "state": "Seeding", "ratio": 2.5, "seeding_time": 30 * 86400, "label": "tv"}
world["deluge"].append(TP); d.scan(now=now); n_rm = len(world["_removed"]); codes = {k: row(E[k])["code"] for k in E}
check("pack: the test torrent holds a header copy, an identical copy, a hardlink and a file in no library", codes[1] == "DUPLICATE_HEADER" and codes[2] == "DUPLICATE_COPY" and codes[3] == "LINKED_SEED" and codes[4] not in d.PACK_HOLD | d.PACK_STAY, codes)
check("pack: while one file is in no library the row has no button and says what to decide first", not row(E[1])["fixable"] and "decide that one first" in row(E[1])["wait"], row(E[1]))
code, obj = d.ui_fix(c, E[1]); check("pack: pressing it anyway changes nothing and tells the client nothing", code == 409 and "decide that one first" in obj["error"] and all(os.path.exists(E[k]) for k in E) and len(world["_removed"]) == n_rm, (code, obj))
os.remove(E[4]); TP["files"] = TP["files"][:3]; d.scan(now=now); r1 = row(E[1])
check("pack: once every file is a spare copy or a hardlink, the row offers the whole torrent and counts its files", r1["fixable"] and r1["fix_kind"] == "remove" and r1["pack"] == {"files": 2, "stay": 1, "size_h": d.human(os.path.getsize(E[1]) + os.path.getsize(E[2]))} and not r1["bulk"], r1.get("pack"))
d.FIX_MODE = "dryrun"; code, obj = d.ui_fix(c, E[1]); d.FIX_MODE = "on"
check("pack: the dry-run plan names both files to move, the one that stays, and the space", code == 200 and obj["dry_run"] and any("all 2 files" in s_ for s_ in obj["steps"]) and any("linked to the library" in s_ for s_ in obj["steps"]) and obj["frees"] == os.path.getsize(E[1]) + os.path.getsize(E[2]) and all(os.path.exists(E[k]) for k in (1, 2, 3)), obj)
inos = {k: os.lstat(E[k]).st_ino for k in (1, 2, 3)}
world["_remove_fails"] = True; code, obj = d.ui_fix(c, E[1]); world.pop("_remove_fails")
check("pack: when the client refuses, every file goes straight back", code == 502 and "Every file is back" in obj["error"] and all(os.lstat(E[k]).st_ino == inos[k] for k in (1, 2, 3)) and not any(h["orig"] in E.values() for h in d.holding(c)["items"]), (code, obj))
d.scan(now=now)
with open(E[2], "ab") as fh: fh.write(b"grown since the scan")
code, obj = d.ui_fix(c, E[1]); check("pack: when a later file cannot be moved, the files already moved go back and the torrent stays in the client", code == 409 and os.lstat(E[1]).st_ino == inos[1] and len(world["_removed"]) == n_rm and not any(h["orig"] in E.values() for h in d.holding(c)["items"]), (code, obj))
with open(E[2], "r+b") as fh: fh.truncate(os.path.getsize(E[2]) - len(b"grown since the scan"))
d.scan(now=now); c.execute("INSERT INTO ignored(path, at) VALUES(?, ?)", (E[2], now)); c.commit(); code, obj = d.ui_fix(c, E[1])
check("pack: a file of the torrent you chose to ignore keeps the whole torrent", code == 409 and "ignore" in obj["error"] and os.path.exists(E[1]) and not row(E[1])["fixable"], (code, obj)); c.execute("DELETE FROM ignored WHERE path=?", (E[2],)); c.commit()
code, obj = d.ui_fix(c, E[2] if False else E[1]); held = [h for h in d.holding(c)["items"] if h["orig"] in E.values()]
check("pack: one press moves both spare copies to the holding bin, leaves the hardlink, and the client forgets the torrent once, files kept", code == 200 and obj["files"] == 2 and not os.path.exists(E[1]) and not os.path.exists(E[2]) and os.lstat(E[3]).st_ino == inos[3] and world["_removed"][n_rm:] == [("pack1", False)] and len(held) == 2, (code, obj, world["_removed"][n_rm:]))
check("pack: each held file says its torrent is gone, and the note counts files and space", all("torrent" in h["note"] for h in held) and "its 2 files" in obj["note"] and "1 that is linked" in obj["note"], obj.get("note"))
code, obj = d.restore_held(c, held[0]["id"]); check("pack: Put back returns one file of the pack on its own", code == 200 and os.path.exists(held[0]["orig"]), (code, obj))
d.FIX_MODE = "dryrun"
# ---- P3.5 (2026-11-15): the lock shared with Auditarr. One marker per file in LOCK_DIR, named after the inode, holding {"app","what","path","since"};
# the same shape is checked in Auditarr's tests/lock.py. While Auditarr holds a file, no fix here touches it
def theirs(path, app="Auditarr", what="rewrapping the file", age=0):
    os.makedirs(d.LOCK_DIR, exist_ok=True); m = os.path.join(d.LOCK_DIR, f"{os.stat(path).st_ino}.lock")
    json.dump(dict(app=app, what=what, path=path, since=time.time() - age), open(m, "w")); os.utime(m, (time.time() - age, time.time() - age)); return m
d.FIX_MODE = "on"; LK = os.path.join(DATA, "torrents", "tv", "Lock.Show.S01E01.1080p.WEB-GRP.mkv"); LL = os.path.join(DATA, "media", "tv", "Lock Show", "Season 01", "Lock Show - S01E01.mkv"); LO = os.path.join(DATA, "torrents", "tv", "Lock.Other.S01E01.1080p.WEB-GRP.mkv")
fake_disk.blob(LK, 3, "lock-e1"); fake_disk.blob(LL, 3, "lock-e1"); fake_disk.blob(LO, 2, "lock-other"); d.scan(now=now); inos = {p: os.lstat(p).st_ino for p in (LK, LL, LO)}
check("lock: the lock folder sits at the top of the first scanned folder, next to the holding bin", d.LOCK_DIR == os.path.join(DATA, ".fix-locks") and os.path.dirname(d.LOCK_DIR) == os.path.dirname(d.HOLDING_DIR), d.LOCK_DIR)
m = theirs(LO); code, obj = d.hold_file(c, LO, "bin", "test")
check("lock: a file Auditarr is rewriting is not moved, and the answer says who has it and what they are doing", code == 409 and obj["error"].startswith("Auditarr is working on this file right now (rewrapping the file)") and "nothing was changed" in obj["error"] and os.lstat(LO).st_ino == inos[LO] and os.path.exists(m), (code, obj))
code, obj = d.ui_fix_all(c, [LO]); check("lock: 'Move all' leaves that file alone and names the reason", code == 200 and obj["done"] == 0 and os.path.exists(LO), (code, obj))
os.remove(m); m = theirs(LL); v = {"path": LK, "twin": LL, "code": "DUPLICATE_COPY", "client": None}; code, obj = d.relink_fix(c, v, ["x"])
check("lock: a relink waits when Auditarr holds the library file, both files untouched and no marker of ours left behind", code == 409 and "Auditarr is working on this file" in obj["error"] and os.lstat(LK).st_ino == inos[LK] and os.lstat(LL).st_nlink == 1 and os.listdir(d.LOCK_DIR) == [os.path.basename(m)] and not d._LOCKS, (code, obj, os.listdir(d.LOCK_DIR)))
os.utime(m, (time.time() - 7 * 3600,) * 2); seen = []; real_same = d.same_bytes
def spying(a, b, tick=None): seen.extend(sorted((json.load(open(os.path.join(d.LOCK_DIR, n)))["app"], json.load(open(os.path.join(d.LOCK_DIR, n)))["path"]) for n in os.listdir(d.LOCK_DIR))); return real_same(a, b, tick)
d.same_bytes = spying; code, obj = d.relink_fix(c, v, ["x"]); d.same_bytes = real_same
check("lock: a marker older than six hours is taken over, and during the comparison both files carry this app's marker", code == 200 and seen == sorted([("Dedupearr", LK), ("Dedupearr", LL)]) and os.lstat(LK).st_ino == inos[LL], (code, obj, seen))
check("lock: when the fix is done every marker is gone", os.listdir(d.LOCK_DIR) == [] and not d._LOCKS, os.listdir(d.LOCK_DIR))
hid = next(h["id"] for h in d.holding(c)["items"] if h["orig"] == LK); m = theirs(LL); code, obj = d.restore_held(c, hid)
check("lock: Put back after a relink waits while Auditarr holds the library file the old name points at", code == 409 and "Auditarr is working on this file" in obj["error"] and os.lstat(LK).st_ino == inos[LL], (code, obj))
os.remove(m); m = theirs(LO, app="Dedupearr"); code, obj = d.hold_file(c, LO, "bin", "test")
check("lock: a marker this app left behind before a restart does not block it", code == 200 and not os.path.exists(LO) and os.listdir(d.LOCK_DIR) == [], (code, obj))
a = theirs(LL, app="Dedupearr"); n = d.lock_sweep(); check("lock: start-up clears this app's old markers", n == 1 and not os.path.exists(a))
real_dir = d.LOCK_DIR; d.LOCK_DIR = os.path.join(TMP, "nowhere", "deeper", ".fix-locks"); code, obj = d.restore_held(c, hid); d.LOCK_DIR = real_dir
check("lock: with no place for the lock folder a fix runs as before and nothing is created", code == 200 and os.lstat(LK).st_ino == inos[LK] and not os.path.exists(os.path.join(TMP, "nowhere")), (code, obj))
d.scan(now=now); check("lock: the scan never lists the lock folder", not any(".fix-locks" in i["path"] for i in d.state(c)["items"]))
# ---- CodeQL #13 (2026-11-16): the lock reads the disk (the file's number), so it must never be handed a path straight from a request.
# hold_file checks the path against the scanned folders and the scan's own record first; only then does the lock look at the file.
looked = []; real_marker = d._lock_marker; d._lock_marker = lambda p: (looked.append(p), real_marker(p))[1]
STRAY = os.path.join(DATA, "movies", "never-scanned.mkv"); fake_disk.blob(STRAY, 2, "never-scanned")
code1, obj1 = d.hold_file(c, "/etc/hostname", "bin", "test"); code2, obj2 = d.hold_file(c, DATA + "/../../etc/hostname", "bin", "test"); code3, obj3 = d.hold_file(c, STRAY, "bin", "test")
d._lock_marker = real_marker
check("lock: a path outside the scanned folders is refused before the lock looks at the disk", code1 == 400 and code2 == 400 and "outside the folders" in obj1["error"], (code1, code2, obj1))
check("lock: a file the scan never recorded is refused before the lock looks at the disk, and stays where it is", code3 == 409 and "no record of that file" in obj3["error"] and os.path.exists(STRAY), (code3, obj3))
check("lock: none of those refused paths ever reached the lock", looked == [], looked)
os.remove(STRAY)
d.FIX_MODE = "dryrun"
# ---- #43 (2026-12-16): right before any move, every client is asked again, live, not only the one named on the row. One that does not answer,
# a torrent the scan did not see, or a client whose folders are not seen here stops the fix and the file stays where it is
d.FIX_MODE = "on"; TV = os.path.join(DATA, "torrents", "tv"); FR = [os.path.join(TV, f"Nobody.Knows.free{k}.mkv") for k in (1, 2)]
for k, b in enumerate(FR): fake_disk.blob(b, 2, f"unique-free{k}")
SOLO = fake_disk.blob(os.path.join(TV, "Solo.Show.S01E01.1080p-GRP.mkv"), 4, "solo-e1"); SOLO_LIB = fake_disk.blob(os.path.join(DATA, "media", "tv", "Solo Show", "Season 01", "Solo Show - S01E01.mkv"), 4, "solo-e1")
with open(SOLO_LIB, "r+b") as fh: fh.seek(100); fh.write(b"tagged-in-place")   # header differs: the download only waits for seeding, then a remove
TS0 = {"id": "solo", "name": "Solo.Show.S01E01.1080p-GRP", "save_path": TV, "files": [os.path.basename(SOLO)], "state": "Seeding", "ratio": 2.5, "seeding_time": 30 * 86400, "label": "tv"}
world["deluge"].append(dict(TS0)); d.scan(now=now); n_rm = len(world["_removed"])
check("remove fix test world: two orphans with a button that ride with 'Move all shown', and a torrent past the rule", all(row(b)["fix_kind"] == "bin" and row(b)["bulk"] for b in FR) and row(SOLO)["fix_kind"] == "remove", [row(b)["fix_kind"] for b in FR] + [row(SOLO)["code"], row(SOLO)["fix_kind"]])
world["_down"] = {"deluge"}; code, obj = d.ui_fix(c, FR[0]); code2, obj2 = d.ui_fix_all(c, FR); world.pop("_down")
check("holding bin: Deluge not answering at fix time stops even an orphan whose row names no client, and the answer names Deluge", code == 502 and "Deluge did not answer just now" in obj["error"] and "Nothing was changed" in obj["error"] and os.path.exists(FR[0]), (code, obj))
check("holding bin: 'Move all shown' moves nothing while a client does not answer, and says why for each file", code2 == 200 and obj2["done"] == 0 and all(os.path.exists(b) for b in FR) and all("Deluge did not answer" in k["error"] for k in obj2["skipped"]), obj2)
LATE = {"id": "late1", "name": "Nobody.Knows.free1", "save_path": TV, "files": [os.path.basename(FR[0])], "state": "Seeding", "ratio": 3.0, "seeding_time": 30 * 86400, "label": "tv"}
world["deluge"].append(LATE); code, obj = d.ui_fix(c, FR[0]); world["deluge"].remove(LATE)
check("holding bin: a torrent added since the scan holds the orphan now (even one past the rule): it stays, and the answer says so", code == 409 and "Deluge now holds this file" in obj["error"] and os.path.exists(FR[0]) and len(world["_removed"]) == n_rm, (code, obj))
UNS = dict(LATE, id="unseen1", save_path="/somewhere/else"); world["deluge"].append(UNS); code, obj = d.ui_fix(c, FR[0]); world["deluge"].remove(UNS)
check("holding bin: Deluge listing a file of the orphan's name in a folder not seen here stops the move", code == 409 and "cannot see" in obj["error"] and os.path.exists(FR[0]), (code, obj))
saved_sp = [(t, t["save_path"]) for t in world["deluge"]]
for t in world["deluge"]: t["save_path"] = t["save_path"].replace(f"{DATA}/torrents", "/downloads")
code, obj = d.ui_fix(c, FR[0]); code2, obj2 = d.ui_fix(c, SOLO)
for t, sp in saved_sp: t["save_path"] = sp
check("remove fix and holding bin: Deluge answering in folders not seen here (path map gone) stops both, and names CLIENT_PATH_MAP",
      code == 502 and code2 == 502 and "none of its folders" in obj["error"] and "CLIENT_PATH_MAP" in obj2["error"] and os.path.exists(FR[0]) and os.path.exists(SOLO) and len(world["_removed"]) == n_rm, (code, obj, code2, obj2))
sab = next(e for e in world["downloadclients"]["sonarr"] if e["implementation"] == "Sabnzbd"); sab0 = json.loads(json.dumps(sab)); sab["enable"] = False; world["_down"] = {"sabnzbd"}
r = row(P["sab_done"]); code, obj = d.ui_fix(c, P["sab_done"]); sab.clear(); sab.update(sab0); world.pop("_down")
check("remove fix: the usenet client that held the file at the scan is switched off in Sonarr and silent now: its job is not taken as gone, nothing moves",
      r["fix_kind"] == "remove" and code == 409 and "SABnzbd held this file at the last scan" in obj["error"] and os.path.exists(P["sab_done"]), (r["fix_kind"], code, obj))
# ---- #44 (2026-12-16): a second torrent on the same file. Removing the one past the rule would leave the other (private, ratio 0.1) without its file
XS = dict(TS0, id="xseed", name=TS0["name"] + " (cross-seed)", ratio=0.1, seeding_time=86400, private=True); world["deluge"].insert(0, XS)
code, obj = d.ui_fix(c, SOLO)
check("remove fix: a cross-seed added since the scan is seen at fix time: nothing moves and no torrent is removed", code == 409 and "Deluge now holds this file" in obj["error"] and os.path.exists(SOLO) and len(world["_removed"]) == n_rm and any(t["id"] == "solo" for t in world["deluge"]), (code, obj))
d.scan(now=now); r = row(SOLO); code, obj = d.ui_fix(c, SOLO)
check("remove fix: scanned with both torrents, the row waits for the private one and pressing anyway changes nothing", not r["fixable"] and r["client"]["id"] == "xseed" and code == 400 and "still seeding" in obj["error"] and os.path.exists(SOLO) and len(world["_removed"]) == n_rm, (r["fixable"], code, obj))
XS.update(ratio=2.5, seeding_time=30 * 86400, private=False); d.scan(now=now); r = row(SOLO); code, obj = d.ui_fix(c, SOLO)
check("remove fix: both past the rule, still one file for two torrents: no button, and a press is refused in words with nothing moved", r["removable"] and not r["fixable"] and code == 400 and "2 torrents share this file" in obj["error"] and os.path.exists(SOLO) and len(world["_removed"]) == n_rm, (r["wait"], code, obj))
world["deluge"].remove(XS)
QP = os.path.join(TV, "Quad.Show.S01.1080p-GRP"); QL = os.path.join(DATA, "media", "tv", "Quad Show", "Season 01"); Q = {k: os.path.join(QP, f"Quad.Show.S01E0{k}.mkv") for k in (1, 2)}
for k in (1, 2):
    fake_disk.blob(Q[k], 3 + k, f"quad-e{k}"); ql = fake_disk.blob(os.path.join(QL, f"Quad Show - S01E0{k}.mkv"), 3 + k, f"quad-e{k}")
    with open(ql, "r+b") as fh: fh.seek(100); fh.write(b"tagged-in-place")   # header differs: a remove, not a relink
TQ = {"id": "quad", "name": "Quad.Show.S01.1080p-GRP", "save_path": TV, "files": [os.path.relpath(Q[k], TV) for k in (1, 2)], "state": "Seeding", "ratio": 2.5, "seeding_time": 30 * 86400, "label": "tv"}
TQX = dict(TQ, id="quad-x", name="Quad.Show.S01E02.1080p-GRP", files=[TQ["files"][1]]); world["deluge"] += [TQ, TQX]; d.scan(now=now); r = row(Q[1]); code, obj = d.ui_fix(c, Q[1])
check("pack: another torrent also holds one file of the season pack: the pack row has no button, says why, and a press moves nothing",
      r["code"] == "DUPLICATE_HEADER" and not r["fixable"] and "cross-seeding" in r["wait"] and code == 409 and "cross-seeding" in obj["error"] and all(os.path.exists(q) for q in Q.values()) and len(world["_removed"]) == n_rm, (r["code"], r["wait"], code, obj))
world["deluge"] = [t for t in world["deluge"] if t["id"] not in ("quad", "quad-x")]
# ---- #46 (2026-12-16): after a restart, a client found only through an arr is still asked at the address the last scan used
url = d.CLIENTS["Deluge"]["url"]; d.CLIENTS["Deluge"]["url"] = ""; d.scan(now=now); r = row(SOLO); plan = d.kv_get(c, "client_plan")
check("restart: Deluge found through Sonarr is read, and the stored plan keeps its address but never a password", r["fixable"] and r["fix_kind"] == "remove" and "/deluge" in plan and "password" not in plan and '"test"' not in plan.replace('"user": "test"', ""), (r["fixable"], plan))
d.ACTIVE.clear(); T = next(t for t in world["deluge"] if t["id"] == "solo"); T.update(ratio=0.05, seeding_time=86400)   # Deluge lost its counters meanwhile
code, obj = d.ui_fix(c, SOLO)
check("restart: the torrent's ratio fell since the scan: Deluge is asked again (not taken as gone) and nothing moves", code == 409 and "seeding rule" in obj["error"] and os.path.exists(SOLO) and len(world["_removed"]) == n_rm, (code, obj))
T.update(ratio=TS0["ratio"], seeding_time=TS0["seeding_time"]); saved_dc = json.loads(json.dumps(world["downloadclients"])); world["downloadclients"]["sonarr"] = [e for e in world["downloadclients"]["sonarr"] if e["implementation"] != "Deluge"]; d.ACTIVE.clear()
code, obj = d.ui_fix(c, SOLO); world["downloadclients"] = saved_dc; d.CLIENTS["Deluge"]["url"] = url
check("restart: with no arr listing Deluge any more, the address the last scan used is asked, and Deluge is told to remove the torrent (files kept)",
      code == 200 and not os.path.exists(SOLO) and world["_removed"][n_rm:] == [("solo", False)], (code, obj, world["_removed"][n_rm:]))
# ---- D5 (2026-12-17): two qBittorrents. The live check before a change asked one client per kind, so a second qBittorrent was never asked; a remove
# went to the client of that kind set here; the holding bin and the memory kept across a restart named a kind, not one client
s_ = socket.socket(); s_.bind(("127.0.0.1", 0)); port2 = s_.getsockname()[1]; s_.close(); w2 = {"qbit": []}; srv2 = mock_clients.start(w2, port2)
L2 = f"qBittorrent (127.0.0.1:{port2})"; CID2 = d.client_id("qBittorrent", f"http://127.0.0.1:{port2}/qbit"); dc0 = json.loads(json.dumps(world["downloadclients"]))
QB2 = mock_clients._dc("QBittorrent", True, 2, "/qbit", port=port2, host="127.0.0.1")
G = fake_disk.blob(os.path.join(TV, "Nobody.Knows.second.mkv"), 2, "unique-second"); d.scan(now=now); r = row(G) or {}
T2 = {"id": "secondq", "name": "Nobody.Knows.second", "save_path": TV, "files": [os.path.basename(G)], "state": "uploading", "ratio": 3.0, "seeding_time": 30 * 86400, "label": "tv"}
w2["qbit"].append(T2); world["downloadclients"]["radarr"].append(QB2); code, obj = d.ui_fix(c, G)
check("D5 holding bin: a second qBittorrent, switched on in Radarr since the scan, holds the orphan now: it is asked before the move, the file stays, and the answer names it",
      r.get("fix_kind") == "bin" and code == 409 and f"{L2} now holds this file".lower() in obj.get("error", "").lower() and os.path.exists(G), (r.get("fix_kind"), code, obj))
H = fake_disk.blob(os.path.join(TV, "Second.Show.S01E01.1080p-GRP.mkv"), 5, "second-e1"); H_LIB = fake_disk.blob(os.path.join(DATA, "media", "tv", "Second Show", "Season 01", "Second Show - S01E01.mkv"), 5, "second-e1")
with open(H_LIB, "r+b") as fh: fh.seek(100); fh.write(b"tagged-in-place")   # header differs: the download goes through its client once seeding is done
TH = {"id": "secondh", "name": "Second.Show.S01E01.1080p-GRP", "save_path": TV, "files": [os.path.basename(H)], "state": "uploading", "ratio": 2.5, "seeding_time": 30 * 86400, "label": "tv"}
w2["qbit"].append(TH); d.scan(now=now); r = row(H) or {}; n1 = len(world.get("_removed", [])); code, obj = d.ui_fix(c, H); held = next((h for h in d.holding(c)["items"] if h["orig"] == H), None)
check("D5 remove fix: a torrent only the second qBittorrent holds is removed from that qBittorrent, never from the one set here",
      r.get("fix_kind") == "remove" and (r.get("client") or {}).get("client") == L2 and code == 200 and w2.get("_removed") == [("secondh", "false")] and len(world.get("_removed", [])) == n1, (r.get("fix_kind"), r.get("client"), code, obj, w2.get("_removed")))
check("... the holding bin keeps which client the torrent was removed from, by name and identity",
      held is not None and L2 in held["note"] and (held.get("torrent") or {}).get("cid") == CID2 and (held.get("torrent") or {}).get("id") == "secondh" and any(L2 in a["detail"] for a in d.actions(c) if a["path"] == H), held)
w2["qbit"] = []; d.scan(now=now); r = row(G) or {}; plan = json.loads(d.kv_get(c, "client_plan"))   # the user removed the torrent in the second qBittorrent: an orphan again
check("D5 restart: the stored plan keeps both qBittorrents, each by its identity", r.get("fix_kind") == "bin" and CID2 in plan and plan[CID2]["kind"] == "qBittorrent" and "password" not in json.dumps(plan), (r.get("fix_kind"), sorted(plan)))
d.ACTIVE.clear(); world["downloadclients"] = json.loads(json.dumps(dc0)); w2["qbit"] = [T2]   # a restart, Radarr no longer lists it, and the torrent is back
code, obj = d.ui_fix(c, G)
check("... after a restart with no arr listing the second qBittorrent, it is still asked at the address the last scan used: it holds the orphan, so nothing moves",
      code == 409 and f"{L2} now holds this file".lower() in obj.get("error", "").lower() and os.path.exists(G), (code, obj))
d.kv_set(c, "client_plan", json.dumps({"Deluge": {"url": d.CLIENTS["Deluge"]["url"], "user": ""}, "qBittorrent": {"url": f"http://127.0.0.1:{port2}/qbit", "user": "test"}})); d.ACTIVE.clear()
code, obj = d.ui_fix(c, G); rem = d.remembered_clients()
check("... a plan stored before this update (one address per kind) still counts: the qBittorrent it names is asked, with the password set here",
      code == 409 and "now holds this file" in obj.get("error", "") and os.path.exists(G) and CID2 in rem and rem[CID2]["password"] == "test", (code, obj, sorted(rem)))
d.scan(now=now); w2["qbit"] = []; world["downloadclients"]["radarr"].append(QB2); d.scan(now=now); srv2.shutdown(); srv2.server_close(); code, obj = d.ui_fix(c, G)
check("D5: the second qBittorrent not answering at fix time stops the move, and the answer names it", code == 502 and f"{L2} did not answer just now".lower() in obj.get("error", "").lower() and os.path.exists(G), (code, obj))
world["downloadclients"] = json.loads(json.dumps(dc0)); d.ACTIVE.clear(); d.kv_set(c, "client_plan", "{}")
for f in (G, H_LIB):
    if os.path.exists(f): os.remove(f)
d.scan(now=now)
# ---- #43 (2026-12-16): a relink keeps the client seeding, but never while a client is still writing the file
TW = fake_disk.blob(os.path.join(TV, "Twin.Show.S01E01.1080p-GRP.mkv"), 3, "twin-e1"); fake_disk.blob(os.path.join(DATA, "media", "tv", "Twin Show", "Season 01", "Twin Show - S01E01.mkv"), 3, "twin-e1")
TT = {"id": "twin", "name": "Twin.Show.S01E01.1080p-GRP", "save_path": TV, "files": [os.path.basename(TW)], "state": "Seeding", "ratio": 0.2, "seeding_time": 86400, "label": "tv"}
world["deluge"].append(TT); d.scan(now=now); r = row(TW); TT["finished"] = False; code, obj = d.ui_fix(c, TW); TT.pop("finished")
check("relink: a client that is downloading the file again right now (the scan said finished) stops the relink, and nothing changes",
      r["fix_kind"] == "relink" and code == 409 and "downloading this file right now" in obj.get("error", "") and os.path.exists(TW) and os.lstat(TW).st_nlink == 1, (r["fix_kind"], code, obj))
d.FIX_MODE = "dryrun"
# ---- #47 (2026-12-16): a move is recorded before it happens. A process that dies, or a database that is busy, between the move and its record
# never leaves a file in the holding bin that nothing records (no Put back, never deleted), and a relink never leaves the download's name missing
import sqlite3  # noqa: E402
class Crash(BaseException): pass   # the process dies here: nothing after this line runs, and what was not committed is lost
class Conn:   # the app's connection, with one chosen statement dying, one commit finding the database busy, or something running right after the first commit
    def __init__(s, c, die_on=None, busy_commit=None, after=None): s.c, s.die_on, s.busy_commit, s.after, s.n = c, die_on, busy_commit, after, 0
    def execute(s, sql, *a):
        if s.die_on and sql.startswith(s.die_on): raise Crash()
        return s.c.execute(sql, *a)
    def commit(s):
        s.n += 1
        if s.n == s.busy_commit: raise sqlite3.OperationalError("database is locked")
        r = s.c.commit()
        if s.after and s.n == 1: s.after()
        return r
    def rollback(s): return s.c.rollback()
def died(fn):
    try: fn()
    except Crash: c.rollback()   # the dead process's open transaction is gone
def pending(p):
    c2 = d.db(); out = [dict(r) for r in c2.execute("SELECT * FROM held WHERE orig=? AND restored IS NULL AND purged IS NULL", (p,))]; c2.close(); return out
def in_bin(name): return [os.path.join(dp, f) for dp, _, fs in os.walk(d.HOLDING_DIR) for f in fs if f == name]
d.FIX_MODE = "on"; CR = [fake_disk.blob(os.path.join(TV, f"Nobody.Knows.crash{k}.mkv"), 2, f"unique-crash{k}") for k in (1, 2, 3)]; d.scan(now=now); inos = [os.lstat(x).st_ino for x in CR]
died(lambda: d.hold_file(Conn(c, die_on="UPDATE held SET state=NULL"), CR[0], "bin", "test")); hr = pending(CR[0])
check("holding bin, process dies right after the move: the file is in the bin and its record was saved first (marked as a move under way)", not os.path.exists(CR[0]) and len(hr) == 1 and hr[0]["state"] == "moving" and os.lstat(hr[0]["held"]).st_ino == inos[0], hr)
check("holding bin: a move under way is not listed for Put back and cannot be put back by hand yet", not any(h["orig"] == CR[0] for h in d.holding(c)["items"]) and d.restore_held(c, hr[0]["id"])[0] == 409)
out = d.reconcile_holding(c); hr = pending(CR[0])
check("holding bin: on the next start the move is finished: listed, and Put back returns the same file", out.get("done") == 1 and hr[0]["state"] is None and any(h["orig"] == CR[0] for h in d.holding(c)["items"]) and d.restore_held(c, hr[0]["id"])[0] == 200 and os.lstat(CR[0]).st_ino == inos[0], (out, hr))
_ren = os.rename
def _die(*a): raise Crash()
os.rename = _die; died(lambda: d.hold_file(c, CR[1], "bin", "test")); os.rename = _ren
check("holding bin, process dies after the record but before the move: the file never left", os.lstat(CR[1]).st_ino == inos[1] and pending(CR[1])[0]["state"] == "moving", pending(CR[1]))
out = d.reconcile_holding(c); check("holding bin: on the next start that record is dropped and the file is untouched", out.get("undone") == 1 and pending(CR[1]) == [] and os.lstat(CR[1]).st_ino == inos[1], out)
code, obj = d.hold_file(Conn(c, busy_commit=1), CR[1], "bin", "test")
check("holding bin, database busy before the move: nothing moves and nothing is recorded", code == 503 and "nothing was moved" in obj["error"] and os.lstat(CR[1]).st_ino == inos[1] and pending(CR[1]) == [], (code, obj))
code, obj = d.hold_file(Conn(c, busy_commit=2), CR[1], "bin", "test")
check("holding bin, database busy right after the move: the move is undone, no record and no copy is left in the bin", code == 503 and "undone" in obj["error"] and os.lstat(CR[1]).st_ino == inos[1] and pending(CR[1]) == [] and in_bin(os.path.basename(CR[1])) == [], (code, obj))
died(lambda: d.hold_file(Conn(c, die_on="UPDATE held SET state=NULL"), CR[2], "bin", "test")); d.scan(now=now); n_bin, _ = d.purge_holding(c, time.time() + (d.HOLD_DAYS + 1) * 86400)
check("holding bin: a cut-short move settled by the next scan is deleted when its days run out, like any other", n_bin >= 1 and in_bin(os.path.basename(CR[2])) == [] and pending(CR[2]) == [], (n_bin, in_bin(os.path.basename(CR[2]))))
c2 = d.db(); CR4, CR5, CR6 = [fake_disk.blob(os.path.join(TV, f"Nobody.Knows.crash{k}.mkv"), 2, f"unique-crash{k}") for k in (4, 5, 6)]; d.scan(now=now)
ld = d.LOCK_DIR; d.LOCK_DIR = os.path.join(CR6, "no-lock-folder")   # no lock folder can exist under a file: only the process's own list of moves under way protects
code, obj = d.hold_file(Conn(c, after=lambda: d.reconcile_holding(c2)), CR4, "bin", "test"); hr = pending(CR4); d.LOCK_DIR = ld
check("holding bin: a scan beside a move (no lock folder), settling cut-short moves the moment its record is saved, leaves it alone: the move finishes, recorded, with Put back",
      code == 200 and len(hr) == 1 and hr[0]["state"] is None and any(h["orig"] == CR4 for h in d.holding(c)["items"]), (code, obj, hr))
def other_run():   # another run of Dedupearr (a --scan beside the daemon) cannot see this process's moves; only the lock the move holds tells it
    mine = set(d.MOVING); d.MOVING.clear()
    try: d.reconcile_holding(c2)
    finally: d.MOVING.update(mine)
code, obj = d.hold_file(Conn(c, after=other_run), CR5, "bin", "test"); hr = pending(CR5)
check("holding bin: another run of the app leaves a move under way alone too, by the lock the move holds", code == 200 and len(hr) == 1 and hr[0]["state"] is None and any(h["orig"] == CR5 for h in d.holding(c)["items"]), (code, obj, hr))
died(lambda: d.hold_file(Conn(c, die_on="UPDATE held SET state=NULL"), CR6, "bin", "test")); hid6 = pending(CR6)[0]["id"]; _lr = d._lock_read
def finished_meanwhile(m): c2.execute("UPDATE held SET state=NULL, note='finished by the other run' WHERE id=?", (hid6,)); c2.commit(); return _lr(m)
d._lock_read = finished_meanwhile; out = d.reconcile_holding(c); d._lock_read = _lr
check("holding bin: a move that was finished while the list of cut-short moves was read is not settled a second time", out == {} and pending(CR6)[0]["note"] == "finished by the other run", (out, pending(CR6)))
CR7 = fake_disk.blob(os.path.join(TV, "Crash Folder", "Nobody.Knows.crash7.mkv"), 2, "unique-crash7"); d.scan(now=now)
code, obj = d.hold_file(Conn(c, busy_commit=2), CR7, "bin", "test", now)
check("holding bin: a move undone because the database was busy leaves no empty folder behind in the bin", code == 503 and os.path.exists(CR7) and not os.path.isdir(os.path.dirname(d.hold_target(CR7, now))) and os.path.isdir(d.HOLDING_DIR), (code, obj))
c2.close()
RL = fake_disk.blob(os.path.join(TV, "Crash.Show.S01E01.1080p-GRP.mkv"), 3, "crash-rl"); RLL = fake_disk.blob(os.path.join(DATA, "media", "tv", "Crash Show", "Season 01", "Crash Show - S01E01.mkv"), 3, "crash-rl")
d.scan(now=now); ino_c, ino_l = os.lstat(RL).st_ino, os.lstat(RLL).st_ino; r = row(RL); _lnk = os.link; spare = lambda: [n for n in os.listdir(TV) if n.startswith(".dedupearr-relink-")]  # noqa: E731
def lnk_die(a, b):
    if os.path.basename(b).startswith(".dedupearr-relink-"): raise Crash()
    return _lnk(a, b)
os.link = lnk_die; died(lambda: d.ui_fix(c, RL)); os.link = _lnk
check("relink, process dies while the library file gets its spare name: the download's name is still there, still the copy", r["fix_kind"] == "relink" and os.path.exists(RL) and os.lstat(RL).st_ino == ino_c and os.lstat(RLL).st_nlink == 1, (r["fix_kind"], os.path.exists(RL)))
out = d.reconcile_holding(c)
check("relink: on the next start the half step is undone: no second name in the bin, no record", out.get("undone") == 1 and pending(RL) == [] and os.lstat(RL).st_nlink == 1 and in_bin(os.path.basename(RL)) == [] and spare() == [], (out, pending(RL)))
def ren_die(after):
    def f(a, b):
        if os.path.basename(a).startswith(".dedupearr-relink-"):
            if after: _ren(a, b)
            raise Crash()
        return _ren(a, b)
    return f
d.scan(now=now); os.rename = ren_die(False); died(lambda: d.ui_fix(c, RL)); os.rename = _ren
check("relink, process dies just before the library file takes the download's name: the name is still the copy", os.lstat(RL).st_ino == ino_c and os.lstat(RLL).st_nlink == 2 and spare(), (os.lstat(RLL).st_nlink, spare()))
out = d.reconcile_holding(c)
check("relink: on the next start the spare name and the second name in the bin are taken away again", out.get("undone") == 1 and pending(RL) == [] and os.lstat(RL).st_nlink == 1 and os.lstat(RLL).st_nlink == 1 and spare() == [] and in_bin(os.path.basename(RL)) == [], out)
d.scan(now=now); os.rename = ren_die(True); died(lambda: d.ui_fix(c, RL)); os.rename = _ren
check("relink, process dies right after the last step: the download's name is already the library file", os.lstat(RL).st_ino == ino_l and pending(RL)[0]["state"] == "moving")
out = d.reconcile_holding(c); hr = pending(RL)
check("relink: on the next start the record is finished: the copy waits in the bin and Put back swaps it in again", out.get("done") == 1 and hr[0]["state"] is None and os.lstat(hr[0]["held"]).st_ino == ino_c and d.restore_held(c, hr[0]["id"])[0] == 200 and os.lstat(RL).st_ino == ino_c and os.lstat(RLL).st_nlink == 1, (out, hr))
def lnk_fail(a, b):
    if os.path.basename(b).startswith(".dedupearr-relink-"): raise OSError(5, "Input/output error")
    return _lnk(a, b)
d.scan(now=now); os.link = lnk_fail; code, obj = d.ui_fix(c, RL); os.link = _lnk
check("relink: the library's spare name cannot be made after the copy got its name in the bin: that name goes again, no record, nothing changed",
      code == 500 and "back in its place" in obj["error"] and pending(RL) == [] and os.lstat(RL).st_ino == ino_c and os.lstat(RL).st_nlink == 1 and in_bin(os.path.basename(RL)) == [], (code, obj))
d.FIX_MODE = "dryrun"
# ---- #49 (2026-12-16): a pair Dedupearr merged that something copies apart again (a disk balancer moving library folders between disks).
# The row says so in plain words; it never counts in 'can go right now', the morning message or 'Move all'; its own button still works
d.FIX_MODE = "on"; SP = fake_disk.blob(os.path.join(TV, "Split.Show.S01E01.1080p-GRP.mkv"), 3, "split-show"); SPL = fake_disk.blob(os.path.join(DATA, "media", "tv", "Split Show", "Season 01", "Split Show - S01E01.mkv"), 3, "split-show")
def sp_row(): S_ = d.state(c); return S_, next((i for i in S_["items"] if i["path"] == SP), None)
d.scan(now=now); S0, v0 = sp_row(); dg0 = d.digest(c)["now_bytes"]; sz = os.lstat(SP).st_size
check("split: before any merge, an identical download nobody holds is a relink that can go right now, no warning", v0 and v0["code"] == "DUPLICATE_COPY" and v0["fix_kind"] == "relink" and v0["removable"] and not v0["split"] and "came apart" not in v0["plain"], v0)
code, obj = d.ui_fix(c, SP); mg = c.execute("SELECT * FROM merged WHERE path=?", (SP,)).fetchone()
check("split: a relink writes down the pair it merged, with the day and the library file's inode", code == 200 and mg and mg["twin"] == SPL and mg["ino"] == os.lstat(SPL).st_ino and mg["held_id"] == obj["held_id"], (code, obj, mg and dict(mg)))
d.scan(now=now); check("split: while the pair stays one file, nothing is said", row(SP)["code"] == "LINKED_SEED" and not any("came apart" in h["text"] for h in d.about(c)["health"]))
tmp = SP + ".balancer"; shutil.copyfile(SPL, tmp); os.replace(tmp, SP); ino_split = os.lstat(SP).st_ino   # what the disk balancer does: the name now points at a separate copy
d.scan(now=now); S1, v1 = sp_row(); day = datetime.datetime.fromtimestamp(mg["at"]).strftime("%Y-%m-%d")
check("split: the row says when it was merged and that it came apart again, in plain words", v1["code"] == "DUPLICATE_COPY" and v1["split"] and f"Merged on {day}, came apart again" in v1["plain"] and "copies files between disks" in v1["plain"] and "won't stick" in v1["plain"] and day in v1["evidence"], v1["plain"])
check("split: it never counts in 'can go right now' and has no 'can go now' chip", not v1["removable"] and S1["now_bytes"] == S0["now_bytes"] - sz, (S0["now_bytes"], S1["now_bytes"], sz))
check("split: the morning message's 'can go right now' leaves it out too", d.digest(c)["now_bytes"] == dg0 - sz, (dg0, d.digest(c)["now_bytes"]))
check("split: it never rides along with 'Move all shown', and says why", not v1["bulk"] and (lambda r: r[1]["done"] == 0 and "came apart again" in r[1]["skipped"][0]["error"])(d.ui_fix_all(c, [SP])) and os.lstat(SP).st_ino == ino_split)
check("split: About names it once, as a warning", any(h["level"] == "warn" and "came apart again" in h["text"] and "1 download " in h["text"] for h in d.about(c)["health"]))
check("split: the plan says it first, and its own button still works (not a hard refusal)", v1["fixable"] and v1["fix_kind"] == "relink" and "came apart again" in d.plan_fix(dict(c.execute("SELECT * FROM verdict WHERE path=?", (SP,)).fetchone()))[1][0])
vsp = dict(c.execute("SELECT * FROM verdict WHERE path=?", (SP,)).fetchone()); code, obj = d.relink_fix(c, vsp, d.plan_fix(vsp)[1], now=time.time() + 86400)   # a day later: today's slot in the holding bin still holds the first merge's copy
mg2 = c.execute("SELECT * FROM merged WHERE path=?", (SP,)).fetchone(); d.scan(now=now)
check("split: merged again from its row: one file again, the record is the new merge, and the warning is gone", code == 200 and os.lstat(SP).st_ino == os.lstat(SPL).st_ino and mg2["held_id"] == obj["held_id"] and row(SP)["code"] == "LINKED_SEED" and not any("came apart" in h["text"] for h in d.about(c)["health"]), (code, obj))
code, obj = d.restore_held(c, obj["held_id"]); d.scan(now=now); S2, v2 = sp_row()
check("split: Put back undoes the merge on purpose, so the pair is not called 'came apart' afterwards", code == 200 and os.lstat(SP).st_ino == ino_split and c.execute("SELECT 1 FROM merged WHERE path=?", (SP,)).fetchone() is None and v2["code"] == "DUPLICATE_COPY" and not v2["split"] and "came apart" not in v2["plain"] and v2["removable"], (code, v2 and v2["plain"]))
d.FIX_MODE = "on"; d.scan(now=now); orph = next((i for i in d.state(c)["items"] if i["fixable"] and i["code"] == "ORPHAN"), None)
code, obj = d.ui_fix(c, orph["path"]) if orph else (0, {}); ho = [h for h in d.holding(c)["items"] if orph and h["orig"] == orph["path"]]
check("magnet: a held orphan that no torrent held carries no link", code == 200 and len(ho) == 1 and ho[0]["magnet"] == "", (code, obj, ho))
check("magnet: a torrent id that is no info-hash gives no link; the client's own link is used when it is for this torrent", d.magnet_link({"id": "scary", "name": "x"}) is None
      and d.magnet_link({"id": HX.upper(), "name": "x"}, "magnet:?xt=urn:btih:" + HX + "&tr=" + TRK) == "magnet:?xt=urn:btih:" + HX + "&tr=" + TRK
      and d.magnet_link({"id": HX, "name": "a b"}, "magnet:?xt=urn:btih:" + "f" * 40).startswith("magnet:?xt=urn:btih:" + HX + "&dn=a%20b"))
world["qbit"].append({"id": HX, "name": "Q", "save_path": DATA, "state": "uploading", "ratio": 2.0, "seeding_time": 9e6, "files": [], "magnet": "magnet:?xt=urn:btih:" + HX + "&dn=Q&tr=" + TRK})
check("magnet: qBittorrent's own magnet link is read for the torrent", d.torrent_magnet({"client": "qBittorrent", "kind": "qBittorrent", "id": HX, "name": "Q"}) == world["qbit"][-1]["magnet"])
world["qbit"].pop(); world["_down"] = {"deluge"}
check("magnet: a client that does not answer still leaves a link from the info-hash and the name", d.torrent_magnet({"client": "Deluge", "kind": "Deluge", "id": HX, "name": "N"}) == "magnet:?xt=urn:btih:" + HX + "&dn=N"); world.pop("_down")
check("magnet: no add-torrent call was ever made to any client", sent and not any("add" in u.split(" ")[0].rsplit("/", 1)[-1] or "add_torrent" in u for u in sent), [u for u in sent if "add" in u][:3])
d.http_json = _hj
d.FIX_MODE = "dryrun"
srv.shutdown(); srv.server_close(); c.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
