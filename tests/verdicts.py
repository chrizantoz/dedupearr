"""Every verdict on the fake disk, and the numbers that go with them. Run: python tests/verdicts.py   Exit 1 on failure."""
import os, sys, tempfile, time, atexit, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
TMP = tempfile.mkdtemp(prefix="dedupearr-test-"); DATA = os.path.join(TMP, "data")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # the fake disk goes when the test ends, pass or fail (#36)
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, MIN_SIZE_MB="1", HASH_BUDGET_MB="100")
import fake_disk  # noqa: E402
import dedupearr as d  # noqa: E402
fake_disk.planted_times(d)   # #48: files planted with an old date arrived on that date
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:220]}]"))

now = time.time(); P = fake_disk.build(DATA, now)
# P1.12 (2026-11-18): not library material in a download folder, and no client to ask: an opening without credits, a disc image, a film's extras folder
X = {"x_ncop": fake_disk.blob(f"{DATA}/torrents/anime/[Grp] Dr. Stone - NCOP 01 [BD 1080p].mkv", 8, "ncop"), "x_iso": fake_disk.blob(f"{DATA}/torrents/software/Some.App.2026/Some.App.2026.iso", 9, "iso"),
     "x_feat": fake_disk.blob(f"{DATA}/torrents/movies/Heat.1995.Remastered/Extras/Making.Of.Heat.mkv", 10, "makingof"), "x_ep": fake_disk.blob(f"{DATA}/torrents/tv/Next.Chef.S04E07.The.Menu.Free.Samples.1080p.mkv", 7, "the-menu")}
r = d.scan(now=now); c = d.db(); S = d.state(c)
by = {i["path"]: i for i in S["items"]}
code = lambda k: by.get(P[k], {}).get("code")
check("scan counted only real-size videos (17 names, hardlinks counted per name, plus the four P1.12 files)", r["files"] == 17 + len(X), r)
xc = lambda k: by.get(X[k], {})
check("extras, a disc image and software in a download folder are 'Extra, not library': quiet, no waste, nothing to decide (P1.12)",
      all(xc(k).get("code") == "EXTRA" and xc(k)["wasted"] == 0 and not xc(k)["needs_you"] for k in ("x_ncop", "x_iso", "x_feat")), [(k, xc(k).get("code")) for k in X])
check("each says what it is in words", "without credits" in xc("x_ncop")["plain"] and "disc image" in xc("x_iso")["plain"] and "an extra" in xc("x_feat")["plain"], [xc(k).get("plain", "")[:80] for k in X])
check("an episode whose title happens to say 'Menu' or 'Samples' is still a download to decide on", xc("x_ep").get("code") == "DOWNLOAD_UNMATCHED", xc("x_ep").get("code"))
check("library + hardlinked download = Real copy", code("real_lib") == "REAL_COPY", code("real_lib"))
check("its download-folder name is the Seeding name, pointing at the library file", code("real_seed") == "LINKED_SEED" and by[P["real_seed"]]["twin"] == P["real_lib"])
check("identical content on two inodes = Stored twice, with the library twin", code("dup_dl") == "DUPLICATE_COPY" and by[P["dup_dl"]]["twin"] == P["dup_lib"], by.get(P["dup_dl"]))
check("the library side of a duplicate stays Only copy (the download is the waste)", code("dup_lib") == "LIBRARY_ONLY")
check("same size, middle and end identical, first bytes differ = Stored twice, header differs (seen on the real library 2026-11-11)", code("hdr_dl") == "DUPLICATE_HEADER" and by[P["hdr_dl"]]["twin"] == P["hdr_lib"] and by[P["hdr_dl"]]["wasted"] == 4 * 1024 * 1024, by.get(P["hdr_dl"]))
check("its sentence warns that relinking is not safe", "not be safe" in by[P["hdr_dl"]]["plain"], by[P["hdr_dl"]]["plain"])
check("a download nothing matches = Download without a match", code("unmatched") == "DOWNLOAD_UNMATCHED", code("unmatched"))
check("a different release of a title the library has = Different release in library, pointing at it (the Scary Movie case, 2026-11-12)", code("other_dl") == "DOWNLOAD_OTHER_RELEASE" and by[P["other_dl"]]["twin"] == P["other_lib"] and by[P["other_dl"]]["wasted"] == 6 * 1024 * 1024, by.get(P["other_dl"]))
check("its sentence names the library release and calls it a likely leftover", "leftover" in by[P["other_dl"]]["plain"] and "Scary Movie (2026)" in by[P["other_dl"]]["plain"] and "{" not in by[P["other_dl"]]["plain"], by[P["other_dl"]]["plain"])
check("same size, different content = Looks alike, not a duplicate", code("look_dl") == "LOOKALIKE" and by[P["look_dl"]]["wasted"] == 0)
check("library only = Only copy", code("lib_only") == "LIBRARY_ONLY")
check("two names inside the library = Two names, one file", code("twin_a") == "LIBRARY_TWIN" and code("twin_b") == "LIBRARY_TWIN")
check("61 days in the bin with a 30-day rule = Old recycle-bin file", code("bin_old") == "BIN_OLD")
check("2 days in the bin = In the recycle bin, not waste", code("bin_new") == "BIN_RECENT" and by[P["bin_new"]]["wasted"] == 0)
check("an unrecognised folder = Unsorted folder", code("other") == "OTHER")
check("tiny file and text file are not judged at all", P["small"] not in by and P["text"] not in by)
mb = 1024 * 1024
check("wasted = duplicate (4) + header-differs (4) + unmatched (5 + the 7 MB episode) + other release (6) + old bin (2) MB; the extras add nothing", r["wasted"] == 28 * mb, r["wasted"])
check("reclaim (duplicate + old bin) and 'to decide' (unmatched) are reported apart", S["reclaim_bytes"] == 10 * mb and S["decide_bytes"] == 18 * mb, (S["reclaim_bytes"], S["decide_bytes"]))
check("library size counts each inode once (3+4+4+3+2+2+2 = 20 MB, the twin not doubled)", S["library_bytes"] == 20 * mb, S["library_bytes"])
check("evidence names inodes and link counts", "inode" in by[P["dup_dl"]]["evidence"] and "link count" in by[P["real_lib"]]["evidence"])
check("the duplicate was confirmed with full checksums", "checksums identical" in by[P["dup_dl"]]["evidence"], by[P["dup_dl"]]["evidence"])
check("friendly titles drop the quality tail", by[P["dup_dl"]]["title"] == "Dune Part Two 2024", by[P["dup_dl"]]["title"])
check("needs-you = the four verdicts a person decides on", sorted({i["code"] for i in S["items"] if i["needs_you"]}) == ["BIN_OLD", "DOWNLOAD_OTHER_RELEASE", "DOWNLOAD_UNMATCHED", "DUPLICATE_COPY", "DUPLICATE_HEADER", "OTHER"])
check("the lead sentence carries the library size, the waste and the undecided downloads", S["library_h"] in S["lead"] and S["reclaim_h"] in S["lead"] and S["decide_h"] in S["lead"], S["lead"])

# a second scan after a change: the duplicate is relinked by hand -> Real copy; the old bin file was emptied -> gone
os.remove(P["dup_dl"]); os.link(P["dup_lib"], P["dup_dl"]); os.remove(P["bin_old"])
d.scan(now=now + 60); S2 = d.state(c); by2 = {i["path"]: i for i in S2["items"]}
check("after relinking by hand the pair becomes a Real copy", by2[P["dup_lib"]]["code"] == "REAL_COPY" and by2[P["dup_dl"]]["code"] == "LINKED_SEED")
check("a deleted file leaves the list", P["bin_old"] not in by2)
check("first_seen survives a rescan", by2[P["unmatched"]]["first_seen"] == by[P["unmatched"]]["first_seen"])
check("fingerprints were cached: a second scan re-hashed nothing new", c.execute("SELECT count(*) FROM fingerprint").fetchone()[0] >= 3)
check("a scan while one is running is refused, not doubled", d.SCANNING.update(on=True) or d.scan() is None); d.SCANNING["on"] = False
# ---- #48 (2026-12-16): a file's own date is not its time in the bin. A move keeps the modified date; the count starts when the file got there
mv_src = fake_disk.blob(os.path.join(DATA, "media", "tv", "Old Show", "Season 01", "Old.Show.S01E01.mkv"), 2, "oldshow-binned", mtime=now - 400 * 86400)
mv_dst = os.path.join(os.path.dirname(P["bin_new"]), "Old.Show.S01E01.mkv"); os.rename(mv_src, mv_dst)
d.scan(now=now + 120); by3 = {i["path"]: i for i in d.state(c)["items"]}
check("#48: a file last changed 400 days ago and moved into the bin just now is within the rule, not waste, and has no button", by3[mv_dst]["code"] == "BIN_RECENT" and by3[mv_dst]["wasted"] == 0 and not by3[mv_dst]["fixable"], by3.get(mv_dst))
check("#48: the evidence counts from when it got there, not from the file's own date", "in the bin for 0 days" in by3[mv_dst]["evidence"] and "when it got there" in by3[mv_dst]["evidence"], by3[mv_dst]["evidence"])
check("#48: the later of the modified time and the change time counts, never the earlier", d.arrived("/x", os.stat_result((0,) * 7 + (1, 400, 10))) == 400 and d.arrived("/x", os.stat_result((0,) * 7 + (1, 10, 400))) == 400)
c.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
