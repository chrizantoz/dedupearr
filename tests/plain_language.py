"""Every sentence a person reads is plain: no raw codes, no paths in the sentence itself, ends with a full stop, says what happens next.
Run: python tests/plain_language.py   Exit 1 on failure."""
import os, re, sys, time, tempfile, atexit, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
os.environ.update(CONFIG_DIR=tempfile.mkdtemp(prefix="dedupearr-pl-"), SCAN_ROOTS="/nonexistent")
atexit.register(shutil.rmtree, os.environ["CONFIG_DIR"], ignore_errors=True)   # removed when the test ends (#36)
import dedupearr as d  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:200]}]"))
CODE = re.compile(r"\b[A-Z]{3,}_[A-Z_]{3,}\b")
for code, label in d.LABEL.items():
    v = {"code": code, "size": 4_200_000_000, "twin": "/data/media/movies/Dune Part Two (2024)/Dune.Part.Two.2024.2160p.WEB-DL.mkv"}
    s = d.sentence(v)
    check(f"{code}: no raw code in the sentence or label", not CODE.search(s) and not CODE.search(label), s)
    check(f"{code}: ends with a full stop", s.endswith("."), s)
    check(f"{code}: no raw path in the sentence", "/data/" not in s and ".mkv" not in s, s)
    check(f"{code}: label is short title case words", 2 <= len(label) <= 28 and label[0].isupper(), label)
check("waste sentences say how much", "4.2 GB" in d.sentence({"code": "DUPLICATE_COPY", "size": 4_200_000_000, "twin": None}) and "4.2 GB" in d.sentence({"code": "BIN_OLD", "size": 4_200_000_000}))
check("the unmatched sentence says who decides next", "Connect Sonarr or Radarr on the Setup tab" in d.sentence({"code": "DOWNLOAD_UNMATCHED", "size": 1, "twin": None}))
for st, want in (("failed", "marked it failed"), ("finished", "finished it"), ("deleted/manual", "lists it as deleted, manual")):   # a finished usenet job nobody imported (seen on a real server 2026-11-12)
    s = d.sentence({"code": "DOWNLOAD_UNMATCHED", "size": 11_300_000_000, "twin": None, "client": {"client": "NZBGet", "state": st, "finished": True}})
    check(f"usenet job NZBGet {st}: says so, says usenet does not seed, never says seeding or torrent, ends with a full stop", want in s and "does not seed" in s and "11.3 GB" in s and "seeding it" not in s and "torrent" not in s and s.endswith(".") and not CODE.search(s), s)
s = d.sentence({"code": "DOWNLOAD_UNMATCHED", "size": 2_000_000_000, "twin": None, "client": {"client": "SABnzbd", "usenet": True, "state": "failed", "finished": True}})   # P2.3
check("usenet job SABnzbd failed: names SABnzbd, says usenet does not seed, never torrent words", "SABnzbd marked it failed" in s and "does not seed" in s and "torrent" not in s and s.endswith("."), s)
for cl in ("rTorrent", "Transmission"):
    s = d.no_remove_sentence({"client": cl})
    check(f"{cl} cannot be told to remove: the sentence says so, says what to do there and what happens next", f"remove the torrent in {cl}".lower() in s.lower() and "keep its files" in s and "next scan" in s and s.endswith(".") and not CODE.search(s), s)
# 2026-12-16: a download nobody can call free (a client not heard from, its folders not seen here, a client that cannot be read) and one file that
# several torrents share say so in words, on the row and in the refused fix
WHY = [d.unknown_for("/x", {"unknown": [("Deluge could not be read in the last scan", "Deluge was not read")]}), d.unknown_for("/x", {"unknown": [("Radarr also uses Flood, which Dedupearr cannot read yet (switch it off in Radarr if you no longer use it)", "Flood cannot be read")]}),
       d.unknown_for("/x/a.mkv", {"unseen_files": {"a.mkv": "Deluge"}})]
DEL = {"client": "Deluge", "name": "x", "state": "seeding", "ratio": 0.02, "seeding_days": 2, "finished": True, "id": "a", "private": True}; DEL2 = dict(DEL, id="b", ratio=2.5, seeding_days=30, private=False)
for code in sorted(set(d.FIXABLE) | {"DOWNLOAD_UNMATCHED"}):
    for k, why in enumerate(WHY):
        for ci in (None, DEL):
            v = {"code": code, "path": "/data/torrents/tv/Show.S01E01.mkv", "size": 4_200_000_000, "twin": "/data/media/tv/Show/Show - S01E01.mkv", "kind": "recycle" if code == "BIN_OLD" else "download", "client": ci, "unknown": {"why": "; ".join(w for w, _ in why), "short": why[0][1]}}
            s_ = d.sentence(v); kind, steps, _ = d.plan_fix(v)
            ok = (not CODE.search(s_) and s_.endswith(".") and "/data/" not in s_ and ".mkv" not in s_ and (code in ("BIN_OLD", "ORPHAN") or "not known" in s_)
                  and (code in ("BIN_OLD", "DOWNLOAD_UNMATCHED") or (kind is None and "not known" in steps[0] and steps[0].endswith(".") and not CODE.search(steps[0]))))
            check(f"{code}, not known ({why[0][1]}, {'held' if ci else 'no holder'}): the row and the refused fix say why in words", ok, (s_, kind, steps))
for code in ("DUPLICATE_HEADER", "LEFTOVER", "DOWNLOAD_OTHER_RELEASE"):
    v = {"code": code, "path": "/data/torrents/tv/Show.S01E01.mkv", "size": 1_000_000, "twin": None, "kind": "download", "client": DEL, "holders": [DEL, DEL2], "removable": False}; s_ = d.sentence(v); kind, steps, _ = d.plan_fix(v)
    check(f"{code}, shared by two torrents: the row says another torrent shares the file, the refused fix says why", "1 other torrent shares this file" in s_ and s_.endswith(".") and not CODE.search(s_) and kind is None and steps[0].endswith("."), (s_, steps))
    v = dict(v, client=DEL2, holders=[DEL2, dict(DEL2, id="c")], removable=True); s_ = d.sentence(v); kind, steps, _ = d.plan_fix(v)
    check(f"{code}, shared by two torrents both past the rule: can go by the rule, but the fix says to remove both in the client first", "past your rule too" in s_ and kind is None and "2 torrents share this file" in steps[0] and "keep their files" in steps[0] and steps[0].endswith(".") and not CODE.search(steps[0]), (s_, steps))
# P2.5: the two Plex sentences, word for word
check("Outside Plex's folders: says what it is, what would change it, and that nothing is wasted",
      d.sentence({"code": "NOT_IN_PLEX_FOLDER", "size": 1, "twin": None}) == "In your library, but in a folder no Plex library looks in, so Plex never shows it. Add this folder to a Plex library, or move the file into a folder Plex already has, and it appears. No space is wasted; press Ignore if this folder is meant to stay out of Plex.", d.sentence({"code": "NOT_IN_PLEX_FOLDER", "size": 1, "twin": None}))
check("Plex does not show it: says the usual reasons and what to do",
      d.sentence({"code": "NOT_IN_PLEX", "size": 1, "twin": None, "path": "/data/media/movies/Odd Name Film/odd_name_film_final_v2.mkv"}) == "In a folder Plex looks in, but Plex does not show this file. Usually Plex cannot match the name, or has not scanned since the file arrived. Rename it the way Plex expects, or run a library scan in Plex; once Plex lists it, this note goes away. No space is wasted.", d.sentence({"code": "NOT_IN_PLEX", "size": 1, "twin": None, "path": "/data/media/movies/Odd Name Film/odd_name_film_final_v2.mkv"}))
check("Plex does not show it, for a trailer: says that is expected",
      d.sentence({"code": "NOT_IN_PLEX", "size": 1, "twin": None, "path": "/data/media/movies/Heat (1995)/Trailers/Heat.1995.Trailer.mkv"}) == "In a folder Plex looks in, but Plex does not show this file. The name says it is an extra (a trailer, sample, menu or bonus clip), which Plex does not list on its own, so that is expected. Rename it the way Plex expects, or run a library scan in Plex; once Plex lists it, this note goes away. No space is wasted.", d.sentence({"code": "NOT_IN_PLEX", "size": 1, "twin": None, "path": "/data/media/movies/Heat (1995)/Trailers/Heat.1995.Trailer.mkv"}))
check("Outside Plex's folders needs a person, Plex does not show it is a quiet note, and neither has a fix", "NOT_IN_PLEX_FOLDER" in d.NEEDS_YOU and "NOT_IN_PLEX" not in d.NEEDS_YOU and not set(d.PLEX_CODES) & (set(d.FIXABLE) | set(d.RECLAIM)))
check("sizes read like a person says them", d.human(0) == "0 B" and d.human(999) == "999 B" and d.human(48_200_000_000) == "48.2 GB" and d.human(1_000_000_000_000) == "1 TB", [d.human(x) for x in (0, 999, 48_200_000_000, 1_000_000_000_000)])
check("friendly title: scene name", d.friendly_title("/x/Dune.Part.Two.2024.2160p.UHD.BluRay.x265-GRP.mkv") == "Dune Part Two 2024")
check("friendly title: keeps the episode number", d.friendly_title("/x/Shogun.S01E05.1080p.WEB.h264-GRP.mkv") == "Shogun S01E05")
check("friendly title: plain names untouched", d.friendly_title("/x/Heat (1995)/Heat 1995.mkv") == "Heat 1995")
check("friendly title: arr tags dropped", d.friendly_title("/x/Scary Movie (2026) {tmdb-1273221} - {edition-Theatrical Cut} [Bluray-1080p][EAC3 7.1][x264]-playHD.mkv") == "Scary Movie (2026)", d.friendly_title("/x/Scary Movie (2026) {tmdb-1273221} - {edition-Theatrical Cut} [Bluray-1080p][EAC3 7.1][x264]-playHD.mkv"))
check("title key: scene name and arr name agree", d.title_key("/x/Scary.Movie.2026.1080p.BluRay.x264-EniaHD.mkv") == d.title_key("/x/Scary Movie (2026) {tmdb-1273221} - {edition-Theatrical Cut} [Bluray-1080p][EAC3 7.1][x264]-playHD.mkv") == "scary movie 2026")
check("title key: episodes", d.title_key("/x/Shogun.S01E05.1080p.WEB.mkv") == "shogun s01e05" and d.same_title(d.title_key("/x/Isekai Maou - E04 [BD 1080p].mkv"), d.title_key("/x/Isekai Maou (2018) - S01E04 - Name.mkv")) and d.same_title(d.title_key("/x/Bleach.S17E46.1080p.mkv"), d.title_key("/x/Bleach (2004) - S17E46 - 412 - THE END.mkv")))
check("title key: different years or episodes do not match", not d.same_title(d.title_key("/x/Heat.1995.mkv"), d.title_key("/x/Heat.2024.mkv")) and not d.same_title("shogun s01e05", "shogun s01e06"))
# 2026-12-16: 'Different release in library' (it offers to remove the download, in bulk too) matched another show of the same name, because an
# episode's year was dropped, and another episode, because a number without a season matched on its last digits
tk = lambda n: d.title_key("/x/" + n)
for a, b, why in (("Doctor.Who.1963.S01E01.DVDRip.mkv", "Doctor Who (2005) - S01E01 - Rose.mkv", "Doctor Who 1963 is not Doctor Who (2005)"),
                  ("Battlestar.Galactica.1978.S01E01.mkv", "Battlestar Galactica (2003) - S01E01 - 33.mkv", "Battlestar Galactica 1978 is not the one of 2003"),
                  ("One.Piece.E04.1080p.mkv", "One Piece (1999) - S01E104 - Name.mkv", "E04 is not S01E104"), ("One.Piece.E04.1080p.mkv", "One Piece (1999) - S05E04 - Name.mkv", "E04 is not S05E04"),
                  ("One.Piece.E104.1080p.mkv", "One Piece (1999) - S05E04 - Name.mkv", "the absolute E104 is not S05E04"), ("One.Piece.E04.mkv", "One.Piece.E104.mkv", "E04 is not E104"),
                  ("Show.S01E04.mkv", "Show - S01E14 - Name.mkv", "S01E04 is not S01E14"), ("Show.S01E04.mkv", "Show - S02E04 - Name.mkv", "S01E04 is not S02E04"),
                  ("Heat.1995.mkv", "Heat (2024) {tmdb-1}.mkv", "a film of another year"), ("S01E01.1080p.mkv", "1923 (2022) - S01E01 - Name.mkv", "a name without a show")):
    check(f"title match: {why}", not d.same_title(tk(a), tk(b)) and not d.same_title(tk(b), tk(a)), (tk(a), tk(b)))
for a, b, why in (("Doctor.Who.2005.S01E01.720p.HDTV.mkv", "Doctor Who (2005) - S01E01 - Rose.mkv", "the same year on both"), ("Doctor.Who.S01E01.720p.mkv", "Doctor Who (2005) - S01E01 - Rose.mkv", "a year on one side only"),
                  ("Isekai Maou - E04 [BD 1080p].mkv", "Isekai Maou (2018) - S01E04 - Name.mkv", "a number without a season is that episode of season 1"),
                  ("One.Piece.E104.1080p.mkv", "One Piece (1999) - S01E104 - Name.mkv", "a three-digit number without a season, in season 1"), ("Show.S1E4.mkv", "Show - S01E04 - Name.mkv", "S1E4 is S01E04"),
                  ("1923.S01E01.1080p.mkv", "1923 (2022) - S01E01 - Name.mkv", "a show named by a year"), ("Bleach.S17E46.1080p.mkv", "Bleach (2004) - S17E46 - 412 - THE END.mkv", "Bleach"),
                  ("Scary.Movie.2026.1080p.BluRay.x264-EniaHD.mkv", "Scary Movie (2026) {tmdb-1273221} - {edition-Theatrical Cut} [Bluray-1080p]-playHD.mkv", "a film and its year")):
    check(f"title match still finds: {why}", d.same_title(tk(a), tk(b)) and d.same_title(tk(b), tk(a)), (tk(a), tk(b)))
c = d.db(); now = time.time(); L, T = "/data/media/tv/", "/data/torrents/tv/"   # the verdict itself, on a small database (sizes differ: nothing is identical)
for path, kind, size in ((L + "Doctor Who (2005)/Season 01/Doctor Who (2005) - S01E01 - Rose.mkv", "library", 5000), (T + "Doctor.Who.1963.S01E01.DVDRip.mkv", "download", 3000), (T + "Doctor.Who.2005.S01E01.720p.HDTV.mkv", "download", 4000),
                         (L + "One Piece (1999)/Season 05/One Piece (1999) - S05E04 - Name.mkv", "library", 6000), (L + "One Piece (1999)/Season 01/One Piece (1999) - S01E104 - Name.mkv", "library", 6100), (T + "One.Piece.E04.1080p.mkv", "download", 2000)):
    c.execute("INSERT INTO file(path,dev,ino,nlink,size,mtime,kind,seen) VALUES(?,?,?,?,?,?,?,?)", (path, 1, size, 1, size, now, kind, now))
d.judge(c, now); code = {r["path"]: r["code"] for r in c.execute("SELECT path, code FROM verdict")}; c.close()
check("verdict: Doctor Who 1963 beside Doctor Who (2005) stays a download without a match; the 2005 release is a different release", code[T + "Doctor.Who.1963.S01E01.DVDRip.mkv"] == "DOWNLOAD_UNMATCHED" and code[T + "Doctor.Who.2005.S01E01.720p.HDTV.mkv"] == "DOWNLOAD_OTHER_RELEASE", code)
check("verdict: One Piece E04 beside S01E104 and S05E04 stays a download without a match", code[T + "One.Piece.E04.1080p.mkv"] == "DOWNLOAD_UNMATCHED", code)
check("classify: recycle wins over library", d.classify("/data/media/.trash/tv/x.mkv") == "recycle")
check("classify: downloads", d.classify("/data/torrents/movies/x.mkv") == "download" and d.classify("/mnt/user/downloads/complete/x.mkv") == "download")
check("classify: library", d.classify("/data/media/movies/x.mkv") == "library" and d.classify("/data/tv/Show/x.mkv") == "library")
check("classify: unknown", d.classify("/data/stuff/x.mkv") == "other")
# #49: a pair Dedupearr merged that came apart again: the row and the plan say it in plain words
import json  # noqa: E402
vsp = {"code": "DUPLICATE_COPY", "path": "/data/torrents/tv/Show.S01E01.mkv", "size": 4_200_000_000, "twin": "/data/media/tv/Show/Show - S01E01.mkv", "kind": "download", "split": json.dumps({"at": time.time(), "ino": 12345})}
s_ = d.sentence(vsp); steps = d.plan_fix(vsp)[1]
check("a merge that came apart again: the row says when, what happened and that merging again won't stick, without codes, paths or inode numbers",
      "Merged on " in s_ and "came apart again" in s_ and "won't stick" in s_ and s_.endswith(".") and not CODE.search(s_) and "/data/" not in s_ and "12345" not in s_, s_)
check("... and the plan says it before the steps, as a full sentence", "came apart again" in steps[0] and steps[0].endswith(".") and not CODE.search(steps[0]) and len(steps) > 1, steps)
check("... a missing date still reads as words", "an earlier day" in d.split_sentence({}) and "an earlier day" in d.split_sentence(None))
# #50: a seeding clock that looks reset is said once on every row the torrent holds, in plain words
ck = {"client": "Deluge", "id": "a", "ratio": 0.1, "seeding_days": 1.0, "finished": True, "private": True, "clock": {"since_days": 45.2, "seeding_days": 1.0, "from": "finished"}}
for code in ("SEEDING_ONLY", "DUPLICATE_HEADER", "LEFTOVER", "LINKED_SEED"):
    s_ = d.sentence({"code": code, "path": "/data/torrents/tv/Show.S01E01.mkv", "size": 4_200_000_000, "twin": "/data/media/tv/Show/Show - S01E01.mkv", "kind": "download", "client": json.dumps(ck), "clients_known": True})
    check(f"{code}, a seeding clock that looks reset: said once, with the client, the days and what it means, as full sentences without codes",
          s_.count("seeding clock looks reset") == 1 and "Deluge's seeding clock looks reset: the torrent finished 45 days ago, but Deluge reports 1 day of seeding." in s_ and s_.endswith(".") and not CODE.search(s_), s_[-300:])
s_ = d.clock_sentence([dict(ck, clock={"since_days": 30, "seeding_days": 0.2, "from": "added"}), dict(ck, id="b")])
check("... a clock known only from the add date says 'was added', and two torrents with a reset clock say so", "the torrent was added 30 days ago" in s_ and "0 days of seeding" in s_ and "(and for 1 more torrent on this file)" in s_, s_)
bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
