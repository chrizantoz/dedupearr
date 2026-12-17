"""P4.2: on an Unraid user share one folder can sit on the cache pool and on an array disk, and no hardlink joins two disks. A library file and
an identical download that sit apart are explained in the row's sentence and get no fix; the same pair on one disk, a pair whose disk is not known,
and every system that is not Unraid behave as before. The share's answer is faked here (d._mounts, d._location): no Unraid is needed.
Run: python tests/unraid.py   Exit 1 on failure."""
import os, re, sys, time, tempfile, socket, atexit, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
TMP = tempfile.mkdtemp(prefix="dedupearr-unraid-"); DATA = os.path.join(TMP, "data")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
import fake_disk, mock_clients  # noqa: E402
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close(); M = f"http://127.0.0.1:{port}"
now = time.time(); P = fake_disk.build(DATA, now); P.update(mock_clients.extra_files(DATA, fake_disk.blob)); world = mock_clients.world_for(P, DATA); srv = mock_clients.start(world, port)
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, MIN_SIZE_MB="1", HASH_BUDGET_MB="100", CLIENT_TIMEOUT="5", FIX_MODE="on", **mock_clients.env_for(M))
import dedupearr as d  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
def pair(n):
    return (fake_disk.blob(os.path.join(DATA, "torrents", "tv", f"Show.{n}.S01E01.1080p-GRP.mkv"), 2, f"show-{n}"),
            fake_disk.blob(os.path.join(DATA, "media", "tv", f"Show {n}", "Season 01", f"Show {n} - S01E01.mkv"), 2, f"show-{n}"))
SAME, SAME_L = pair("Same"); APART, APART_L = pair("Apart"); UNK, UNK_L = pair("Unknown"); LATE, LATE_L = pair("Late")
WHERE = {SAME: "cache", SAME_L: "cache", APART: "cache", APART_L: "disk1", UNK: "cache", LATE: "disk2", LATE_L: "disk2"}   # UNK_L: the share does not say
asked = []
def location(p): asked.append(p); return WHERE.get(p)
SHFS = [{"point": "/", "root": "/", "fs": "overlay"}, {"point": DATA, "root": "/data", "fs": "fuse.shfs"}]
PLAIN = [{"point": "/", "root": "/", "fs": "overlay"}, {"point": DATA, "root": "/data", "fs": "ext4"}]
fake_disk.planted_times(d); real_location = d._location; d._location = location; c = d.db()
def rows(): return {i["path"]: i for i in d.state(c)["items"]}
def inodes(): return {p: os.lstat(p).st_ino for p in (SAME, SAME_L, APART, APART_L, UNK, UNK_L, LATE, LATE_L)}

# ---- not Unraid: the share is never asked and every pair is a relink, as before
d._mounts = lambda: PLAIN; d.scan(now=now); by = rows()
check("not Unraid: the disk is never asked where a file sits", not asked, asked[:3])
check("not Unraid: all four identical pairs are offered as one file, as before", all(by[p]["code"] == "DUPLICATE_COPY" and by[p]["fix_kind"] == "relink" and not by[p]["apart"] for p in (SAME, APART, UNK, LATE)), [(by[p]["code"], by[p]["fix_kind"]) for p in (SAME, APART, UNK, LATE)])
plain_before = by[APART]["plain"]

# ---- an Unraid user share
d._mounts = lambda: SHFS; d.scan(now=now); by = rows(); a = by[APART]
check("Unraid, both on one disk: the relink is offered as today", by[SAME]["fix_kind"] == "relink" and by[SAME]["fixable"] and not by[SAME]["apart"] and "Unraid" not in by[SAME]["plain"], by[SAME])
check("Unraid, disk of one file not known: the relink is offered as today", by[UNK]["fix_kind"] == "relink" and by[UNK]["fixable"] and not by[UNK]["apart"] and "Unraid" not in by[UNK]["plain"], by[UNK])
check("Unraid, cache and array: still stored twice, but no fix, no 'can go right now', not in Move all", a["code"] == "DUPLICATE_COPY" and a["needs_you"] and not a["fixable"] and a["fix_kind"] == "" and not a["bulk"] and not a["removable"] and a["wait"] == "On two disks", a)
s = a["plain"]
check("Unraid, cache and array: the sentence names both disks, says why and what happens next, in plain words", "is on disk1" in s and "download on cache" in s and "cannot have a name on two disks" in s and "mover" in s and "next scan" in s and s.endswith(".")
      and DATA not in s and ".mkv" not in s and not re.search(r"\b[A-Z]{3,}_[A-Z_]{3,}\b", s) and "Making them one file again would free" not in s and s != plain_before, s)
check("Unraid, cache and array: the evidence line says where each file is", "this download is on cache and the library file on disk1" in a["evidence"], a["evidence"])
before = inodes(); code, obj = d.ui_fix(c, APART)
check("Unraid, cache and array: asking for the fix anyway is refused with the same words and changes nothing", code == 400 and "two disks" in obj["error"] and inodes() == before and not c.execute("SELECT COUNT(*) FROM held").fetchone()[0], (code, obj))
kind, steps, _ = d.plan_fix(dict(c.execute("SELECT * FROM verdict WHERE path=?", (APART,)).fetchone()))
check("Unraid, cache and array: there is no plan, only the reason", kind is None and "two disks" in steps[0] and steps[0].endswith("."), (kind, steps))
c2 = d.db(); n = [r[1] for r in c2.execute("PRAGMA table_info(verdict)")]; check("the database of an older version gets the new column on start", "apart" in n, n)

# ---- a fix acts on what is true now: the pair was on one disk at the scan, the mover took one file to another disk since
check("moved since the scan: the row still offers the relink (the scan saw one disk)", by[LATE]["fix_kind"] == "relink", by[LATE])
WHERE[LATE] = "cache"; before = inodes(); code, obj = d.ui_fix(c, LATE)
check("moved since the scan: the relink asks again, refuses in words, and changes nothing", code == 409 and "different disks of the Unraid share (cache and disk2)" in obj.get("error", "") and inodes() == before and os.path.exists(LATE)
      and not c.execute("SELECT COUNT(*) FROM held").fetchone()[0], (code, obj))
d.scan(now=now); by = rows(); check("moved since the scan: the next scan explains it on the row", by[LATE]["apart"] == {"here": "cache", "twin": "disk2"} and not by[LATE]["fixable"], by[LATE])
WHERE[APART] = "disk1"; d.scan(now=now); by = rows()
check("after the mover put both on one disk, the next scan offers the relink again", by[APART]["fix_kind"] == "relink" and not by[APART]["apart"] and by[APART]["plain"] == plain_before, by[APART])
code, obj = d.ui_fix(c, SAME)
check("Unraid, both on one disk: the relink runs and the two names are one file", code == 200 and os.lstat(SAME).st_ino == os.lstat(SAME_L).st_ino, (code, obj))
xa = {"v": b"disk12\x00"}
def getxattr(p, name): return xa["v"] if name == "system.LOCATION" else b""
d.os.getxattr = getxattr; ok = real_location(SAME) == "disk12"; xa["v"] = b"../a name\nwith <odd> bytes"; ok = ok and real_location(SAME) is None
def refuse(p, name): raise OSError(95, "Operation not supported")
d.os.getxattr = refuse; check("the share's answer is read as a plain disk name; anything else, or no answer, counts as not known", ok and real_location(SAME) is None)
print(f"\n{sum(results)} of {len(results)} checks passed"); sys.exit(0 if all(results) else 1)
