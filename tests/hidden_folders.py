"""#29: About lists the hidden folders (a name that starts with a dot) that the scan judged as library: usually another app's bin or cache,
the way Auditarr's trash once went unnoticed. Each top-most one once, with its files and size; nothing when there are none; a skipped folder
is never listed, because the scan never walks it and About already names every skipped folder. Run: python tests/hidden_folders.py   Exit 1 on failure."""
import os, sys, json, time, tempfile, atexit, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
TMP = tempfile.mkdtemp(prefix="dedupearr-hidden-"); DATA = os.path.join(TMP, "data"); MEDIA = os.path.join(DATA, "media")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # the fake disk goes when the test ends, pass or fail (#36)
import fake_disk  # noqa: E402
blob = fake_disk.blob
# a library named in LIBRARY_DIRS (explicit folders win over the recycle-bin names, so its .trash is judged library: the real-world case),
# with another app's .trash (a file with two names in it), a .cache with a hidden folder inside it, a normal folder, and a hidden folder of downloads
TRASH = f"{MEDIA}/.trash"; CACHE = f"{MEDIA}/.cache"
blob(f"{MEDIA}/Movies/Some Film (2020)/Some Film (2020).mkv", 2, "film")
blob(f"{TRASH}/Old Film (2001).mkv", 3, "old"); blob(f"{TRASH}/Other Film (2002).mkv", 2, "other")
os.makedirs(f"{TRASH}/again"); os.link(f"{TRASH}/Other Film (2002).mkv", f"{TRASH}/again/Other Film (2002).mkv")
blob(f"{CACHE}/thumbs/.deep/Clip (2010).mkv", 1, "clip"); blob(f"{CACHE}/Preview (2011).mkv", 1, "preview")
blob(f"{DATA}/torrents/.incomplete/Part.2012.mkv", 1, "part")
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, LIBRARY_DIRS=MEDIA, MIN_SIZE_MB="1", HASH_BUDGET_MB="50", SKIP_DIRS="")
for k in [k for k in os.environ if k.endswith(("_URL", "_MAP"))]: os.environ.pop(k)   # no client, arr or Plex: nothing to ask
import dedupearr as d  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
c = d.db(); now = time.time(); MB = fake_disk.MB
d.scan(c, now=now); hl = d.about(c)["hidden_library"]
check("only the hidden folders judged as library are listed, the biggest first, with their files and size (a file with two names counted once)",
      [(f["path"], f["files"], f["bytes"]) for f in hl["folders"]] == [(TRASH, 3, 5 * MB), (CACHE, 2, 2 * MB)], hl["folders"])
check("a hidden folder inside another is said once, at the top one", not any(".deep" in f["path"] for f in hl["folders"]), hl["folders"])
check("the result is kept with the scan's other results", [f["path"] for f in json.loads(d.kv_get(c, "hidden_library"))] == [TRASH, CACHE])
check("one plain sentence names them and says what to do", hl["text"] == f"These hidden folders were treated as part of your library: {TRASH} (3 files, 5.2 MB); {CACHE} (2 files, 2.1 MB). They are often another app's bin or cache. If one should not count, skip it." and not hl["locked"], hl["text"])
d.LIBRARY_DIRS = [MEDIA, TRASH]
check("a hidden folder named in LIBRARY_DIRS was chosen on purpose and is not listed", [f["path"] for f in d.hidden_library(c)] == [CACHE], d.hidden_library(c))
d.LIBRARY_DIRS = [MEDIA]; real = d.group_locked; d.group_locked = lambda g: True
check("with the skip list set on the container, the sentence says to change it there", d.hidden_info(c)["text"].endswith("If one should not count, add it to the folders to skip on the container."))
d.group_locked = real
code, j = d.ui_skip(c, {"folder": TRASH}, "tester"); hl = d.about(c)["hidden_library"]
check("skipping one from About takes it off the list at once, before any scan, in a sentence for one folder", code == 200 and [f["path"] for f in hl["folders"]] == [CACHE]
      and hl["text"].startswith(f"This hidden folder was treated as part of your library: {CACHE} (2 files") and hl["text"].endswith("If it should not count, skip it."), (code, hl))
d.scan(c, now=now + 5); hl = d.about(c)["hidden_library"]
check("a hidden folder on the skip list is not listed after the next scan either (never walked, and About names it as skipped)", [f["path"] for f in hl["folders"]] == [CACHE]
      and any(TRASH in h["text"] and "skips 1 folder" in h["text"] for h in d.about(c)["health"]), (hl, [h["text"] for h in d.about(c)["health"]][-4:]))
d.ui_skip(c, {"folder": CACHE}, "tester"); d.scan(c, now=now + 10); hl = d.about(c)["hidden_library"]
check("none left: no folders and no sentence, so the page shows no block", hl == {"folders": [], "locked": False, "text": ""}, hl)
print(f"\n{results.count(False)} failure(s) of {len(results)}"); sys.exit(1 if False in results else 0)
