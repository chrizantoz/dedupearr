"""Phase 2: with the fake Deluge, NZBGet, qBittorrent and arrs answering, downloads get their real verdicts and the seeding rule decides
"can go now". Run: python tests/clients.py   Exit 1 on failure."""
import os, sys, json, time, tempfile, socket, atexit, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
TMP = tempfile.mkdtemp(prefix="dedupearr-clients-"); DATA = os.path.join(TMP, "data")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # the fake disk goes when the test ends, pass or fail (#36)
import fake_disk, mock_clients  # noqa: E402
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close(); M = f"http://127.0.0.1:{port}"
now = time.time(); P = fake_disk.build(DATA, now)
P.update(mock_clients.extra_files(DATA, fake_disk.blob)); world = mock_clients.world_for(P, DATA)
srv = mock_clients.start(world, port)
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, MIN_SIZE_MB="1", HASH_BUDGET_MB="100", SEED_MIN_RATIO="1.0", SEED_MIN_DAYS="14", SEED_RULE="both", CLIENT_TIMEOUT="5", **mock_clients.env_for(M))
import dedupearr as d  # noqa: E402
fake_disk.planted_times(d)   # #48: files planted with an old date arrived on that date
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:240]}]"))
def _raises(f, *a):
    try: f(*a); return False
    except Exception: return True
r = d.scan(now=now); c = d.db(); S = d.state(c); by = {i["path"]: i for i in S["items"]}
code = lambda k: by.get(P[k], {}).get("code")
check("paths() of an existing fake disk equals what build() returned (the demo relies on it)", {k: v for k, v in fake_disk.paths(DATA).items()} == {k: v for k, v in P.items() if k not in mock_clients.extra_files(DATA, lambda *a: a[0])}, "")
check("every client and arr was read", all(v["ok"] for v in d.CLIENT_STATUS.values()) and set(d.CLIENT_STATUS) == {"Deluge", "NZBGet", "qBittorrent", "rTorrent", "Transmission", "SABnzbd", "Sonarr", "Radarr"}, d.CLIENT_STATUS)
# P2.0 + P2.3 (2026-11-18): rTorrent, Transmission and SABnzbd have no address set here; Sonarr's Download Clients page gave them
check("rTorrent, Transmission and SABnzbd were found on Sonarr's Download Clients page, the others came from the container settings",
      all(d.CLIENT_STATUS[k].get("source") == "sonarr" for k in ("rTorrent", "Transmission", "SABnzbd")) and all(d.CLIENT_STATUS[k].get("source") == "container" for k in ("Deluge", "NZBGet", "qBittorrent")), {k: v.get("source") for k, v in d.CLIENT_STATUS.items()})
check("no write call ever reached rTorrent, Transmission or SABnzbd (the readers only read)", "_writes" not in world, world.get("_writes"))
check("rTorrent: a torrent seeding that no arr imported = Seeding only, with rTorrent's state and its ratio from thousandths", code("rt_seed") == "SEEDING_ONLY" and "rTorrent: seeding, ratio 2.50, 40 days" in by[P["rt_seed"]]["client_text"], by.get(P["rt_seed"], {}).get("client_text"))
check("rTorrent: a public torrent is marked public, a private one private", by[P["rt_seed"]]["client"]["private"] is False and by[P["rt_left"]]["client"]["private"] is True)
check("rTorrent: a leftover past the rule can go, but there is no button: Dedupearr cannot remove torrents from rTorrent, and the row says to remove it there first",
      code("rt_left") == "LEFTOVER" and by[P["rt_left"]]["removable"] and not by[P["rt_left"]]["fixable"] and by[P["rt_left"]]["wait"] == "Remove it in rTorrent first (keep its files)", (by.get(P["rt_left"], {}).get("fixable"), by.get(P["rt_left"], {}).get("wait")))
check("Transmission: a torrent 40% done = Still downloading, not waste", code("tr_dl") == "DOWNLOADING" and by[P["tr_dl"]]["wasted"] == 0 and "Transmission" in by[P["tr_dl"]]["plain"], by.get(P["tr_dl"], {}).get("plain"))
check("Transmission: both files of a private two-file torrent are known (files under a folder), seeding only, and the label comes from its labels",
      code("tr_pack1") == code("tr_pack2") == "SEEDING_ONLY" and by[P["tr_pack1"]]["client"]["private"] is True and by[P["tr_pack1"]]["client"]["id"] == by[P["tr_pack2"]]["client"]["id"], (code("tr_pack1"), code("tr_pack2")))
check("Transmission: a torrent that is done counts as finished although Transmission's own isFinished says false (it means 'stopped at its limit')", by[P["tr_pack1"]]["client"]["finished"] is True)
check("SABnzbd: a finished job Radarr imported and the library moved on from = Leftover, no seeding to wait for, can go now",
      code("sab_done") == "LEFTOVER" and by[P["sab_done"]]["removable"] and by[P["sab_done"]]["fixable"] and "usenet" in by[P["sab_done"]]["plain"], by.get(P["sab_done"], {}).get("plain"))
check("SABnzbd: a failed job nobody imported is a download to decide on, never seeding, and its sentence names SABnzbd",
      code("sab_failed") == "DOWNLOAD_UNMATCHED" and "SABnzbd marked it failed" in by[P["sab_failed"]]["plain"] and "seeding it" not in by[P["sab_failed"]]["plain"] and by[P["sab_failed"]]["removable"], by.get(P["sab_failed"], {}).get("plain"))
check("SABnzbd's API key was asked for by name, never sent in the clear to the page", "test" not in json.dumps(d.state(c)["clients"]))
dz = d.discovery()
check("Radarr's switched-off rTorrent at another address is asked once, briefly (D5: it may be a second rTorrent still running); silent, it is a quiet note that names its address; and a kind Dedupearr cannot read is named on About",
      any("cannot read yet" in n and "Flood" in n for n in dz["notes"]) and any(n.startswith("rTorrent (127.0.0.1:9) is switched off in Radarr and did not answer") for n in dz["notes"]) and d.CLIENT_STATUS["rTorrent"]["ok"], dz["notes"])
check("what the arrs list is kept without user names or passwords", dz["found"] and all("user" not in f and "password" not in json.dumps(f).lower().replace("passwords", "") for f in dz["found"]), dz["found"][:1])
check("identical copy seeding past the rule: Stored twice, can go now", code("dup_dl") == "DUPLICATE_COPY" and by[P["dup_dl"]]["removable"] and "can go now" in by[P["dup_dl"]]["plain"], by.get(P["dup_dl"], {}).get("plain"))
check("header-differs copy still seeding: Stored twice, header differs, not removable, the sentence names the rule", code("hdr_dl") == "DUPLICATE_HEADER" and not by[P["hdr_dl"]]["removable"] and "still seeding" in by[P["hdr_dl"]]["plain"] and "ratio 1" in by[P["hdr_dl"]]["plain"], by.get(P["hdr_dl"], {}).get("plain", "")[-200:])
check("the download Sonarr imported, whose library file was replaced = Leftover, removable by nothing holding it? no: Deluge does not know it, so it can go", code("unmatched") == "LEFTOVER" and by[P["unmatched"]]["removable"], by.get(P["unmatched"]))
check("the leftover's evidence names the arr, the date and the replaced file", "Sonarr imported it on 2026-10-14" in by[P["unmatched"]]["evidence"] and "replaced" in by[P["unmatched"]]["evidence"], by[P["unmatched"]]["evidence"])
# categories (2026-11-12, owner request): from the arrs' own folders first, then the import, the client label, then folder names
cat = lambda k: by[P[k]]["category"]
check("a movie and the seed linked to it are Movies (Radarr's root folder, then the twin)", cat("real_lib") == "movies" and cat("real_seed") == "movies", (cat("real_lib"), cat("real_seed")))
check("Sonarr's anime flag wins: the library episode and its download copy are Anime", cat("hdr_lib") == "anime" and cat("hdr_dl") == "anime", (cat("hdr_lib"), cat("hdr_dl")))
check("the same title in Sonarr's standard folder is TV shows, not Anime", cat("look_lib") == "tv", cat("look_lib"))
check("a usenet download Sonarr imported is TV shows", by[P["usenet"]]["category"] == "tv", by[P["usenet"]]["category"])
check("a leftover that happens to be the size of an unrelated movie names the file the arr imported it to, never that movie", by[P["usenet"]]["code"] == "LEFTOVER" and by[P["usenet"]]["twin"].endswith("/media/tv/Show/Season 01/Show - S01E01.mkv") and "Heat" not in by[P["usenet"]]["evidence"] + by[P["usenet"]]["plain"], (by[P["usenet"]]["twin"], by[P["usenet"]]["evidence"]))
check("a software torrent no arr knows is Other", by[P["soft"]]["category"] == "other", by[P["soft"]]["category"])
check("every row has a category and the totals add up", all(i["category"] in d.CAT_LABEL for i in S["items"]) and sum(cc["files"] for cc in S["categories"]) == len(S["items"]), S["categories"])
check("a release name never outvotes its folder: FLAC and Dual Audio anime in completed/tv is TV, not Music (seen on the owner's server 2026-11-12)",
      [d.category_of(x, {}) for x in ("/data/completed/tv/Demon.Slayer.S05E08.REPACK.1080p.FLAC.2.0.AVC.REMUX-X/a.mkv", "/data/completed/tv/Bleach.S13E33.Dual.Audio-ZR/b.mkv", "/data/torrents/music/Album/c.mkv")] == ["tv", "tv", "music"])
check("client labels and folder words map to categories", [d.words_category(t) for t in ("tv-sonarr", "Anime", "xxx", "radarr", "software", "")] == ["tv", "anime", "adult", "movies", None, None])
check("Scary Movie: different release, ratio reached but only 3 of 14 days = still seeding under the 'both' rule", code("other_dl") == "DOWNLOAD_OTHER_RELEASE" and not by[P["other_dl"]]["removable"] and "ratio 1 and 14 days" in by[P["other_dl"]]["plain"], by.get(P["other_dl"], {}).get("plain", "")[-160:])
check("a same-size lookalike that no client and no arr knows = Orphan (nothing holds it)", code("look_dl") == "ORPHAN" and by[P["look_dl"]]["wasted"] == by[P["look_dl"]]["size"] and by[P["look_dl"]]["removable"], by.get(P["look_dl"]))
check("software torrent seeding, never imported = Seeding only, not waste, not needs-you", code("soft") == "SEEDING_ONLY" and by[P["soft"]]["wasted"] == 0 and not by[P["soft"]]["needs_you"], by.get(P["soft"]))
check("its sentence says what it is (P1.12: a disc image, not library material)", "(it is a disc image)" in by[P["soft"]]["plain"], by[P["soft"]]["plain"])
check("usenet download imported by Sonarr, library file gone = Leftover with 'no seeding to wait for'", code("usenet") == "LEFTOVER" and "usenet" in by[P["usenet"]]["plain"] and by[P["usenet"]]["removable"], by.get(P["usenet"], {}).get("plain"))
check("a usenet download still in NZBGet's queue is not removable", code("usenet_new") in ("DOWNLOAD_UNMATCHED", "SEEDING_ONLY", "DOWNLOADING") and not by[P["usenet_new"]]["removable"], by.get(P["usenet_new"]))
# #20 (raised in #18): a download still coming in is "Still downloading", never "Seeding only" with torrent words
check("a usenet download still in NZBGet's queue = Still downloading, not waste, not needs-you, no seeding or torrent words",
      code("usenet_new") == "DOWNLOADING" and by[P["usenet_new"]]["wasted"] == 0 and not by[P["usenet_new"]]["needs_you"] and not any(w in by[P["usenet_new"]]["plain"].lower() for w in ("seed", "torrent")), by.get(P["usenet_new"], {}).get("plain"))
check("a finished download Sonarr is about to import = Waiting for import, not waste, names Sonarr",
      code("await_imp") == "AWAITING_IMPORT" and by[P["await_imp"]]["wasted"] == 0 and not by[P["await_imp"]]["needs_you"] and not by[P["await_imp"]]["removable"] and "Sonarr" in by[P["await_imp"]]["plain"], by.get(P["await_imp"], {}).get("plain"))
check("a finished download Radarr cannot import says so, gives Radarr's reason and where to fix it, and is never 'can go'",
      code("blocked_imp") == "AWAITING_IMPORT" and "cannot import it on its own" in by[P["blocked_imp"]]["plain"] and "Manual Import required" in by[P["blocked_imp"]]["plain"] and "Activity queue" in by[P["blocked_imp"]]["plain"] and not by[P["blocked_imp"]]["removable"], by.get(P["blocked_imp"], {}).get("plain"))
check("a failed usenet job nobody imported is never 'Seeding only': it is a download to decide on, counted in full, needs you, can go now (seen on a real server 2026-11-12)",
      code("usenet_failed") == "DOWNLOAD_UNMATCHED" and by[P["usenet_failed"]]["wasted"] == by[P["usenet_failed"]]["size"] and by[P["usenet_failed"]]["needs_you"] and by[P["usenet_failed"]]["removable"], by.get(P["usenet_failed"]))
check("the same, for a failed-job file whose size nothing in the library shares", code("usenet_failed2") == "DOWNLOAD_UNMATCHED" and by[P["usenet_failed2"]]["wasted"] == by[P["usenet_failed2"]]["size"] and by[P["usenet_failed2"]]["needs_you"], by.get(P["usenet_failed2"]))
check("its sentence says usenet does not seed and that NZBGet marked it failed", "does not seed" in by[P["usenet_failed"]]["plain"] and "failed" in by[P["usenet_failed"]]["plain"] and "seeding it" not in by[P["usenet_failed"]]["plain"], by[P["usenet_failed"]]["plain"])
check("the undecided total includes both failed usenet files", S["decide_bytes"] >= by[P["usenet_failed"]]["size"] + by[P["usenet_failed2"]]["size"], (S["decide_bytes"], by[P["usenet_failed"]]["size"]))
check("evidence carries the client's state for every download", all(any(k + ":" in i["evidence"] for k in d.CLIENTS) or "not in any download client" in i["evidence"] for i in S["items"] if i["kind"] == "download"), [i["evidence"][-80:] for i in S["items"] if i["kind"] == "download" and "client" not in i["evidence"]][:2])
check("the lead says how much can go right now", "can go right now" in S["lead"] and S["now_bytes"] >= by[P["dup_dl"]]["size"], S["lead"])
check("reclaim counts leftovers and orphans, undecided counts the rest", S["reclaim_bytes"] >= by[P["unmatched"]]["size"] + by[P["dup_dl"]]["size"], (S["reclaim_bytes"], S["decide_bytes"]))
a = d.about(c)
check("About lists every connection and never a password", any("Deluge:" in h["text"] for h in a["health"]) and "test" not in json.dumps(a["settings"]["connections"]) and "password" not in json.dumps(a["settings"]).lower(), a["settings"]["connections"])
# a restart: the in-memory client status is gone, but the page must still say what the last scan learned (seen on production 2026-11-12: lead lost 'can go right now')
d.CLIENT_STATUS.clear(); S_r = d.state(c)
check("after a restart the lead still says how much can go right now", "can go right now" in S_r["lead"] and S_r["clients"], S_r["lead"][-120:])
d.CLIENT_STATUS.clear(); d.kv_set(c, "client_status", ""); S_u = d.state(c)   # upgraded from a build that never saved the status: rows with client knowledge are enough
check("after an upgrade without a saved status the lead still says how much can go right now", "can go right now" in S_u["lead"], S_u["lead"][-120:])
d.ACTIVE.clear(); conn = {k["name"]: k for k in d.setup_view(c)["connections"]}   # #22 (found by uibot/restart_bot.js): the Setup tab after a restart
check("after a restart the Setup tab still shows rTorrent at the address Sonarr's list gave, not as not connected", conn["rTorrent"]["url"] and conn["rTorrent"]["source"] == "arr", (conn["rTorrent"]["url"], conn["rTorrent"]["source"]))
# 2026-11-13 (owner: "some are private but most are public"): the rule follows each torrent's private flag, and a row without a button says when it can go
ci_h = by[P["hdr_dl"]].get("client") or {}; ci_d = by[P["dup_dl"]].get("client") or {}
check("the Deluge reader carries each torrent's private flag", ci_h.get("private") is True and ci_d.get("private") is False, (ci_h.get("private"), ci_d.get("private")))
old_rule = d.SEED_RULE
try:
    d.SEED_RULE = "auto"
    pub = dict(client="Deluge", finished=True, ratio=0.02, seeding_days=15, private=False); prv = dict(pub, private=True); unk = dict(pub, private=None)
    check("auto: a public torrent past 14 days can go even at a low ratio", d.seeding_done(pub) and d.seed_wait(pub) == "")
    check("auto: a private torrent past 14 days still waits for ratio 1, and the row says so", not d.seeding_done(prv) and d.seed_wait(prv) == "Still seeding (private) · can go once ratio reaches 1", d.seed_wait(prv))
    check("auto: a client that does not say is treated as private (the safe side)", not d.seeding_done(unk) and "does not say" in d.seed_sentence(unk), d.seed_sentence(unk))
    young = dict(pub, seeding_days=10.2)
    check("auto: a young public torrent says when it can go", d.seed_wait(young) == "Still seeding · can go in about 4 days, or sooner at ratio 1", d.seed_wait(young))
    check("auto: the sentence says public and the rule it used", "a public torrent" in d.seed_sentence(young) and "ratio 1 or 14 days" in d.seed_sentence(young), d.seed_sentence(young))
    d.SEED_RULE = "both"
    check("SEED_RULE=both still holds every torrent to ratio and days", not d.seeding_done(pub) and d.rule_for(pub) == "both")
    d.SEED_RULE = "either"
    check("SEED_RULE=either lets a private one go on days alone", d.seeding_done(prv))
finally: d.SEED_RULE = old_rule
check("a waiting row carries why there is no button; a row with a button carries none", by[P["hdr_dl"]]["wait"].startswith("Still seeding") and not by[P["hdr_dl"]]["fixable"] and all(not i["wait"] for i in S["items"] if i["fixable"]), by[P["hdr_dl"]].get("wait"))
# P2.0: a client the arrs list but have switched off. Not running: a quiet note, never a fault (the staged update would refuse a build that calls it broken).
# Running anyway: it is read, because its files are still seeding and must not look like orphans.
saved_dc = json.loads(json.dumps(world["downloadclients"])); tr = next(e for e in world["downloadclients"]["sonarr"] if e["implementation"] == "Transmission"); tr["enable"] = False
d.CLIENT_STATUS.clear(); d.scan(now=now + 30); S3 = d.state(c); by3 = {i["path"]: i for i in S3["items"]}
check("a client switched off in the arr but still running is read, and About says so", d.CLIENT_STATUS.get("Transmission", {}).get("ok") and "switched off in Sonarr, but still running" in d.CLIENT_STATUS["Transmission"]["note"] and by3[P["tr_dl"]]["code"] == "DOWNLOADING", d.CLIENT_STATUS.get("Transmission"))
next(f for f in tr["fields"] if f["name"] == "port")["value"] = 9
d.CLIENT_STATUS.clear(); d.scan(now=now + 40); S3 = d.state(c); a3 = d.about(c)
check("a client switched off in the arr and not running is a quiet note, not a fault, and the scan is fine", "Transmission" not in d.CLIENT_STATUS and S3["last_run"]["note"] == "ok" and any("Transmission is switched off in Sonarr" in h["text"] and h["level"] == "ok" for h in a3["health"]) and not any("could not be read" in h["text"] for h in a3["health"]), [h["text"][:70] for h in a3["health"]])
rt = next(e for e in world["downloadclients"]["sonarr"] if e["implementation"] == "RTorrent"); rt["enable"] = False; next(f for f in rt["fields"] if f["name"] == "port")["value"] = 9
read_, soft_, notes_ = d.plan_clients(d.read_arr_clients(), d.CLIENTS)
kinds_ = lambda p, k: [src for cfg, src in p.values() if cfg["kind"] == k]  # noqa: E731
check("plan: one address set here and listed by an arr is asked once, as the one set here; a kind only switched off everywhere is asked softly", kinds_(read_, "Deluge") == ["container"] and kinds_(soft_, "rTorrent") and not kinds_(read_, "rTorrent"), (list(read_), list(soft_)))
key = d.CLIENTS["SABnzbd"]["key"]; d.CLIENTS["SABnzbd"]["key"] = ""
d.CLIENT_STATUS.clear(); d.scan(now=now + 50); d.CLIENTS["SABnzbd"]["key"] = key
check("a client found in an arr that needs its key says the arr does not share keys and where to set it", not d.CLIENT_STATUS["SABnzbd"]["ok"] and "never share passwords or API keys" in d.CLIENT_STATUS["SABnzbd"]["note"], d.CLIENT_STATUS.get("SABnzbd"))
world["downloadclients"] = saved_dc; d.CLIENT_STATUS.clear(); d.scan(now=now + 60)
# ---- #43 (2026-12-16): no client saying anything about a file means "not known", never "nothing holds it". A reviewer saw a private torrent at
# ratio 0.02 go to the holding bin because Deluge was down during the scan. Until every client answers, no file in the download folders is free or has a button
def rescan(t): d.CLIENT_STATUS.clear(); d.scan(now=now + t); s_ = d.state(c); return s_, {i["path"]: i for i in s_["items"]}
dl = lambda b: [i for i in b.values() if i["kind"] == "download"]  # noqa: E731
world["_down"] = {"deluge"}; S4, by4 = rescan(70); a4 = d.about(c); world.pop("_down")
h4 = by4[P["hdr_dl"]]
check("Deluge down at scan time: its private torrent at ratio 0.02 is not called free, has no button, and the row says why in words",
      h4["code"] == "DUPLICATE_HEADER" and not h4["removable"] and not h4["fixable"] and not h4["bulk"] and "is not known: Deluge could not be read in the last scan" in h4["plain"] and h4["wait"] == "Not known yet · Deluge was not read", (h4["plain"][-200:], h4["wait"]))
check("... a file no client names is no Orphan while a client was not heard from, and nothing in the download folders can go, has a button or rides with 'Move all shown'",
      by4[P["look_dl"]]["code"] != "ORPHAN" and not any(i["removable"] or i["fixable"] or i["bulk"] for i in dl(by4)), [(i["path"][-30:], i["code"]) for i in dl(by4) if i["removable"] or i["fixable"] or i["bulk"]])
check("... that holds for the files of the clients that did answer (an NZBGet leftover), and 'can go right now' counts none of them",
      by4[P["usenet"]]["code"] == "LEFTOVER" and not by4[P["usenet"]]["removable"] and all(i["kind"] != "download" for i in S4["items"] if i["removable"]), by4[P["usenet"]]["plain"][-160:])
check("... About says no download is called free until a scan hears from every client, and names Deluge",
      any(h["level"] == "warn" and "until a scan hears from every download client" in h["text"] and "Deluge could not be read" in h["text"] for h in a4["health"]), [h["text"][:90] for h in a4["health"]])
check("... a recycle bin is not a download folder: an old recycle-bin file still has its button", any(i["code"] == "BIN_OLD" and i["fixable"] for i in S4["items"]), [i["code"] for i in S4["items"] if i["fixable"]])
check("a holder is never assumed: seeding_done(None) is False, and a reader with no address raises instead of answering 'no torrents'",
      d.seeding_done(None) is False and all(_raises(f, {"url": ""}) for f in (d.read_deluge, d.read_qbit, d.read_nzbget, d.read_rtorrent, d.read_transmission, d.read_sabnzbd)))
fl = next(e for e in world["downloadclients"]["radarr"] if e["implementation"] == "Flood"); fl["enable"] = True; S5, by5 = rescan(80); fl["enable"] = False
check("a client Radarr has switched on that Dedupearr cannot read (Flood) may hold any download: nothing is free, and the row names it",
      by5[P["look_dl"]]["code"] != "ORPHAN" and not any(i["removable"] or i["fixable"] for i in dl(by5)) and "Radarr also uses Flood, which Dedupearr cannot read yet" in by5[P["dup_dl"]]["plain"], by5[P["dup_dl"]]["plain"][-200:])
sk = d.ARRS["sonarr"]["url"]; d.ARRS["sonarr"]["url"] = "http://127.0.0.1:9"; S6, by6 = rescan(90); d.ARRS["sonarr"]["url"] = sk
check("Sonarr not answering: the clients only Sonarr lists were not asked, so nothing is free, and the row says Sonarr did not say which clients it uses",
      not any(i["removable"] or i["fixable"] for i in dl(by6)) and "Sonarr did not say which download clients it uses" in by6[P["hdr_dl"]]["plain"], by6[P["hdr_dl"]]["plain"][-200:])
S7_, by7_ = rescan(95)
check("every client answering again: the orphan and the seeded-out copy are free once more", by7_[P["look_dl"]]["code"] == "ORPHAN" and by7_[P["look_dl"]]["fixable"] and by7_[P["dup_dl"]]["removable"] and not by7_[P["dup_dl"]].get("unknown"), (by7_[P["look_dl"]]["code"], by7_[P["dup_dl"]].get("unknown")))
# ---- #44 (2026-12-16): cross-seeding. Two torrents on one file are both kept; the file is free only when every one of them is past the rule
T_sc = next(t for t in world["deluge"] if t["id"] == "scary"); T_sc0 = dict(T_sc); XS = dict(T_sc, id="xseed", name=T_sc["name"] + " (cross-seed)", ratio=0.1, seeding_time=86400, private=True)
world["deluge"].insert(0, XS); S8, by8 = rescan(100); r8 = by8[P["other_dl"]]
check("cross-seeding: Deluge's reader keeps both torrents on the one file, not one in place of the other", sorted(h["id"] for h in d.read_deluge()[P["other_dl"]]) == ["scary", "xseed"], d.read_deluge().get(P["other_dl"]))
check("... the row names the torrent that keeps the file longest (the private one at ratio 0.1), is not free, and says another torrent shares the file",
      r8["client"]["id"] == "xseed" and len(r8["holders"]) == 2 and not r8["removable"] and not r8["fixable"] and "1 other torrent shares this file (cross-seeding)" in r8["plain"] and "and 1 other torrent on the same file" in r8["client_text"], (r8["client"], r8["plain"][-200:]))
XS.update(ratio=2.5, seeding_time=30 * 86400, private=False); T_sc.update(ratio=2.5, seeding_time=30 * 86400); S9, by9 = rescan(110); r9 = by9[P["other_dl"]]
check("... with both past the rule it can go by the rule, but there is no button (one press removes one torrent): the row says to remove both in Deluge first",
      r9["removable"] and not r9["fixable"] and not r9["bulk"] and r9["wait"] == "Shared by 2 torrents · remove them in Deluge first (keep the files)" and "past your rule too" in r9["plain"], (r9["wait"], r9["plain"][-160:]))
world["deluge"].remove(XS); T_sc.clear(); T_sc.update(T_sc0)
# ---- #45 (2026-12-16): a client whose paths are not folders Dedupearr sees (CLIENT_PATH_MAP missing or wrong) is not "fine", and its files are not orphans
saved_sp = [(t, t["save_path"]) for t in world["deluge"]]
for t in world["deluge"]: t["save_path"] = t["save_path"].replace(f"{DATA}/torrents", "/downloads")
S10, by10 = rescan(120); a10 = d.about(c); st10 = dict(d.CLIENT_STATUS["Deluge"])
check("Deluge answering under /downloads with no path map: About does not call it fine; it says none of its folders is seen here and names CLIENT_PATH_MAP",
      not st10["ok"] and st10.get("answered") and "CLIENT_PATH_MAP" in st10["note"] and "/downloads" in st10["note"] and any(h["level"] == "warn" and h["text"].startswith("Deluge answered, but none of its folders") for h in a10["health"]) and not any(h["level"] == "ok" and h["text"].startswith("Deluge:") for h in a10["health"]), st10)
check("... none of its torrents' files becomes an Orphan or gets a button, and the row says to set the client path map",
      by10[P["soft"]]["code"] != "ORPHAN" and by10[P["look_dl"]]["code"] != "ORPHAN" and not any(i["removable"] or i["fixable"] or i["bulk"] for i in dl(by10)) and "client path map" in by10[P["hdr_dl"]]["plain"], by10[P["hdr_dl"]]["plain"][-220:])
check("... the morning message names it as trouble", any("Deluge's folders" in t_ for t_ in d.digest(c)["trouble"]), d.digest(c)["trouble"])
d.CLIENT_PATH_MAP = [("/downloads", f"{DATA}/torrents")]; S11, by11 = rescan(130); d.CLIENT_PATH_MAP = []
check("... with the path map set, the same answer is matched again", d.CLIENT_STATUS["Deluge"]["ok"] and by11[P["soft"]]["code"] == "SEEDING_ONLY" and by11[P["look_dl"]]["code"] == "ORPHAN", (d.CLIENT_STATUS["Deluge"], by11[P["soft"]]["code"]))
for t, sp in saved_sp: t["save_path"] = sp
check("a client path counts as seen only inside the scanned folders: a folder that exists elsewhere (or the root) proves nothing, a pack folder gone from a download folder still counts",
      d.path_check({f"{TMP}/x/a.mkv": [], "/a.mkv": [], "/downloads/": []}) == (0, [f"{TMP}/x/a.mkv", "/a.mkv", "/downloads/"]) and d.path_check({f"{DATA}/torrents/movies/Gone.Pack/a.mkv": []}) == (1, []), (d.path_check({f"{TMP}/x/a.mkv": [], "/a.mkv": []}), d.path_check({f"{DATA}/torrents/movies/Gone.Pack/a.mkv": []})))
UN = {"id": "elsewhere", "name": "Elsewhere", "save_path": "/somewhere/else", "files": [os.path.basename(P["look_dl"])], "state": "Seeding", "ratio": 0.1, "seeding_time": 86400, "label": ""}
world["deluge"].append(UN); S12, by12 = rescan(140); a12 = d.about(c); world["deluge"].remove(UN)
check("one Deluge torrent in a folder not seen here lists a file of the orphan's name: that file is not called free, the rest are, and About warns",
      by12[P["look_dl"]]["code"] != "ORPHAN" and not by12[P["look_dl"]]["removable"] and "may be this file under another path" in by12[P["look_dl"]]["evidence"] and by12[P["dup_dl"]]["removable"]
      and d.CLIENT_STATUS["Deluge"]["ok"] and d.CLIENT_STATUS["Deluge"].get("warn") and any(h["level"] == "warn" and h["text"].startswith("Deluge:") for h in a12["health"]), (by12[P["look_dl"]]["evidence"][-160:], d.CLIENT_STATUS["Deluge"]))
rescan(150)
# ---- #50 (2026-12-16): a client's seeding clock that has obviously been reset (Deluge killed before it saved its counters: a torrent that
# finished 45 days ago reports 2 days seeded) is said on the row and in About, in plain words. The seeding rule is not changed by it
S13, by13 = rescan(160); a13 = d.about(c); r13 = by13[P["hdr_dl"]]
check("seeding clock: with every client's times in step, no row and no About line says a clock looks reset", not any("clock looks reset" in i["plain"] for i in S13["items"]) and not any("clock looks reset" in h["text"] for h in a13["health"]), [i["plain"][-120:] for i in S13["items"] if "clock" in i["plain"]][:2])
T_h = next(t for t in world["deluge"] if t["id"] == "hdr1"); T_h.update(added=time.time() - 46 * 86400, completed=time.time() - 45 * 86400)
T_tr = next(t for t in world["transmission"] if t["id"] == 2); T_tr.update(added=time.time() - 61 * 86400, completed=time.time() - 60 * 86400)
QB = {"id": "qb-clock", "name": "Look.Alike.Download", "save_path": os.path.dirname(P["look_dl"]), "files": [os.path.basename(P["look_dl"])], "state": "uploading", "ratio": 0.2, "seeding_time": 3 * 86400, "label": "", "added": time.time() - 31 * 86400, "completed": time.time() - 30 * 86400}
world["qbit"].append(QB); S14, by14 = rescan(170); a14 = d.about(c); r14 = by14[P["hdr_dl"]]
check("seeding clock: Deluge reports 2 days for a torrent that finished 45 days ago: the row says its seeding clock looks reset, and why, in plain words",
      "Deluge's seeding clock looks reset: the torrent finished 45 days ago, but Deluge reports 2 days of seeding." in r14["plain"] and "stopped without saving" in r14["plain"] and "still goes by Deluge's number" in r14["plain"] and r14["plain"].endswith("."), r14["plain"][-330:])
check("seeding clock: About says it for Deluge once, as a warning with the count (the client's own line stays as it was)",
      sum(1 for h in a14["health"] if h["level"] == "warn" and h["text"].startswith("Deluge's seeding clock looks reset for 1 torrent:")) == 1 and d.CLIENT_STATUS["Deluge"]["reset"] == 1 and "clock" not in d.CLIENT_STATUS["Deluge"]["note"], [h["text"][:90] for h in a14["health"] if "clock" in h["text"]])
check("seeding clock: the rule is not changed by it: the row can go, waits and reads its numbers exactly as before",
      (r14["removable"], r14["fixable"], r14["bulk"], r14["wait"], d.seeding_done(r14["client"])) == (r13["removable"], r13["fixable"], r13["bulk"], r13["wait"], d.seeding_done(r13["client"])) and r14["client"]["seeding_days"] == r13["client"]["seeding_days"], (r13["wait"], r14["wait"]))
check("seeding clock: Transmission's and qBittorrent's dates are read the same way", any("Transmission's seeding clock looks reset" in by14[P[k]]["plain"] for k in ("tr_pack1", "tr_pack2")) and "qBittorrent's seeding clock looks reset" in by14[P["look_dl"]]["plain"]
      and any(h["text"].startswith("Transmission's seeding clock looks reset for 1 torrent") for h in a14["health"]) and any(h["text"].startswith("qBittorrent's seeding clock looks reset for 1 torrent") for h in a14["health"]), (by14[P["tr_pack1"]]["plain"][-200:], by14[P["look_dl"]]["plain"][-200:]))
check("seeding clock: the plan of a fix the rule holds back says it too", by14[P["hdr_dl"]]["fixable"] or "seeding clock looks reset" in " ".join(d.plan_fix(dict(c.execute("SELECT * FROM verdict WHERE path=?", (P["hdr_dl"],)).fetchone()))[1]))
world["qbit"].remove(QB); [t.pop(k, None) for t in (T_h, T_tr) for k in ("added", "completed")]; S15, by15 = rescan(180)
check("seeding clock: once the dates are in step again, the warning goes", not any("clock looks reset" in i["plain"] for i in S15["items"]) and not any("clock looks reset" in h["text"] for h in d.about(c)["health"]))
day = 86400; tn = time.time(); ck = lambda seed, added, done, **kw: d.clock_check(dict({"finished": True, "seeding_days": seed}, **kw), added, done)  # noqa: E731
check("seeding clock: a torrent that waited long to download but finished 2 days ago and seeded 2 days is in step (the finish counts, not the add)", ck(2, tn - 45 * day, tn - 2 * day) == 0)
check("seeding clock: without a finish time the add time counts; a finish time in the future or a 'never' marker is not believed", ck(1, tn - 45 * day, 0) == 1 and ck(1, tn - 45 * day, 4294967295) == 1 and ck(1, tn - 45 * day, -1) == 1)
check("seeding clock: small gaps are not called a reset (finished 10 days ago, 4.9 seeded; 5 days ago, 0 seeded), a big one is (14 days ago, 6.9 seeded)", ck(4.9, 0, tn - 10 * day) == 0 and ck(0, 0, tn - 5 * day) == 0 and ck(6.9, 0, tn - 14 * day) == 1)
check("seeding clock: a torrent still downloading, a usenet download and wounded dates never warn, and never crash", ck(0, tn - 45 * day, tn - 45 * day, finished=False) == 0 and ck(0, tn - 45 * day, 0, usenet=True) == 0 and ck(0, "x", None) == 0 and ck(0, float("nan"), {"a": 1}) == 0)
rescan(150)
# ---- D5 (2026-12-17): two clients of the same kind. One address per kind was read (the one set here, else an arr's first by priority), so a file only
# a second qBittorrent held had no holder: an Orphan with a button, moved to the holding bin while that qBittorrent still seeded it
s_ = socket.socket(); s_.bind(("127.0.0.1", 0)); port2 = s_.getsockname()[1]; s_.close()
F2 = fake_disk.blob(f"{DATA}/torrents/movies/Second.Client.Film.2021.1080p/Second.Client.Film.2021.1080p.mkv", 19, "second-client")
F2_LIB = fake_disk.blob(f"{DATA}/media/movies/Second Client Film (2021)/Second Client Film (2021).mkv", 19, "second-client")
with open(F2_LIB, "r+b") as fh: fh.seek(100); fh.write(b"tagged-in-place")   # header differs: the download waits for its seeding, then goes through its client
T2 = {"id": "2c1f0a", "name": "Second.Client.Film.2021.1080p", "save_path": f"{DATA}/torrents/movies", "files": ["Second.Client.Film.2021.1080p/Second.Client.Film.2021.1080p.mkv"], "state": "uploading", "ratio": 0.1, "seeding_time": 86400, "label": "movies", "private": True}
w2 = {"qbit": [dict(T2)]}; srv2 = mock_clients.start(w2, port2); L1, L2 = f"qBittorrent (127.0.0.1:{port})", f"qBittorrent (127.0.0.1:{port2})"
dc0 = json.loads(json.dumps(world["downloadclients"])); QB2 = mock_clients._dc("QBittorrent", True, 2, "/qbit", port=port2, host="127.0.0.1"); world["downloadclients"]["radarr"].append(QB2)
S16, by16 = rescan(190); a16 = d.about(c); r16 = by16[F2]
check("D5: a second qBittorrent that Radarr switches on is read beside the one set here: the file only it holds is no Orphan, has no button, and its row names that qBittorrent by address",
      r16["code"] == "DUPLICATE_HEADER" and r16["wait"].startswith("Still seeding") and not (r16["removable"] or r16["fixable"] or r16["bulk"]) and (r16["client"] or {}).get("client") == L2 and L2 in r16["plain"], (r16["code"], r16.get("client"), r16["plain"][-160:]))
check("... About has a line for each qBittorrent, told apart by address, and every client counts as heard from",
      any(h["level"] == "ok" and h["text"].startswith(L1 + ": 0 torrents") for h in a16["health"]) and any(h["level"] == "ok" and h["text"].startswith(L2 + ": 1 torrents") for h in a16["health"]) and not d.clients_unknown(),
      [h["text"][:70] for h in a16["health"] if "qBittorrent" in h["text"]])
check("... a kind with one client keeps its plain name (Deluge, not Deluge with its address)", "Deluge" in d.CLIENT_STATUS and by16[P["hdr_dl"]]["client"]["client"] == "Deluge", sorted(d.CLIENT_STATUS))
plan16 = json.loads(d.kv_get(c, "client_plan"))
check("... both qBittorrents are remembered for after a restart, each by kind and address, never with a password", sum(1 for v in plan16.values() if v.get("kind") == "qBittorrent") == 2 and "password" not in json.dumps(plan16), sorted(plan16))
qurl = d.CLIENTS["qBittorrent"]["url"]; d.CLIENTS["qBittorrent"]["url"] = ""; world["downloadclients"]["sonarr"].append(mock_clients._dc("QBittorrent", True, 1, "/qbit"))
S17, by17 = rescan(200)
check("... both found through the arrs, none set here: the arr's first by priority no longer hides the second", by17[F2]["code"] == "DUPLICATE_HEADER" and not by17[F2]["removable"] and (by17[F2]["client"] or {}).get("client") == L2 and {L1, L2} <= set(d.CLIENT_STATUS), (by17[F2]["code"], sorted(d.CLIENT_STATUS)))
next(f for f in QB2["fields"] if f["name"] == "port")["value"] = 9; S18, by18 = rescan(210); a18 = d.about(c); L9 = "qBittorrent (127.0.0.1:9)"
check("... the second qBittorrent not answering: no file in the download folders is free or has a button, and About and the rows name that qBittorrent",
      not any(i["removable"] or i["fixable"] or i["bulk"] for i in dl(by18)) and any(h["level"] == "warn" and h["text"].startswith(L9 + " could not be read") for h in a18["health"])
      and L9 in by18[P["hdr_dl"]]["wait"] and f"{L9} could not be read in the last scan" in by18[F2]["plain"], (by18[P["hdr_dl"]]["wait"], by18[F2]["plain"][-160:]))
next(f for f in QB2["fields"] if f["name"] == "port")["value"] = port2
w2["qbit"][0].update(ratio=2.5, seeding_time=30 * 86400, private=False); world["qbit"] = [dict(w2["qbit"][0]), {"id": "1a2b3c", "name": "Elsewhere.Pack", "save_path": f"{DATA}/torrents/movies", "files": ["Elsewhere.Pack.mkv"], "state": "uploading", "ratio": 3.0, "seeding_time": 40 * 86400, "label": ""}]
S19, by19 = rescan(220); r19 = by19[F2]
check("... the same torrent in both qBittorrents on one file is two torrents: past the rule in both, it can go, but the row says to remove it in both first",
      r19["removable"] and not r19["fixable"] and len(r19["holders"] or []) == 2 and r19["wait"] == f"Shared by 2 torrents · remove them in {' and '.join(sorted([L1, L2]))} first (keep the files)", (r19["wait"], r19.get("holders")))
d.CLIENTS["qBittorrent"]["url"] = qurl; world["downloadclients"] = json.loads(json.dumps(dc0)); world["qbit"] = [dict(w2["qbit"][0])]
world["downloadclients"]["radarr"].append(mock_clients._dc("QBittorrent", True, 2, "/qbit", host="localhost"))
S20, by20 = rescan(230); a20 = d.about(c); r20 = by20[F2]
check("... one qBittorrent set here by one name and listed by Radarr by another (localhost) answers the same both times: one client, named plainly, its torrent not 'shared', and About says why",
      sorted(k for k in d.CLIENT_STATUS if k.startswith("qBittorrent")) == ["qBittorrent"] and r20["holders"] is None and (r20["client"] or {}).get("client") == "qBittorrent" and r20["fixable"] and r20["fix_kind"] == "remove"
      and any(h["level"] == "ok" and "answers with the same torrents" in h["text"] for h in a20["health"]), (sorted(d.CLIENT_STATUS), r20.get("holders"), [h["text"][:90] for h in a20["health"] if "qBittorrent" in h["text"]]))
q_ = lambda url: {"kind": "qBittorrent", "url": url, "cid": d.client_id("qBittorrent", url), "label": "qBittorrent"}  # noqa: E731
plan_ = [(q_("http://qbit:8080")["cid"], q_("http://qbit:8080"), "container", True), (q_("http://localhost:8080")["cid"], q_("http://localhost:8080"), "sonarr", True), (q_("http://localhost:8081")["cid"], q_("http://localhost:8081"), "radarr", True)]
same_ = d.same_client(plan_, {plan_[0][0]: {"/x/a.mkv": [{"id": "h"}]}, plan_[1][0]: OSError("refused"), plan_[2][0]: OSError("refused")})
check("... an arr's entry at localhost (only the arr's own container reaches it) that does not answer, beside a qBittorrent set here on the same port, is that qBittorrent; one on another port is not",
      set(same_) == {plan_[1][0]}, same_)
check("... an address is the same however it is written (case, a trailing slash, the default port, Transmission's RPC path) and never keeps a user or password",
      d.client_id("qBittorrent", "HTTP://QBit:80/") == d.client_id("qBittorrent", "http://qbit") and d.client_id("Transmission", "http://h:9091") == d.client_id("Transmission", "http://h:9091/transmission/rpc")
      and d.client_id("qBittorrent", "http://a:8080") != d.client_id("qBittorrent", "http://b:8080") and "secret" not in d.client_id("Deluge", "http://user:secret@h:8112"), "two ways of writing one address gave two identities, two addresses gave one, or a user name stayed in it")
world["downloadclients"]["radarr"].append(mock_clients._dc("QBittorrent", True, 4, "/qbit", host="")); S21, by21 = rescan(240); a21 = d.about(c)
check("... an arr listing a qBittorrent without an address Dedupearr can use, beside the one it reads: taken to be that one, and About says so",
      not d.clients_unknown() and by21[F2]["removable"] and any(h["level"] == "ok" and "Radarr lists qBittorrent without an address" in h["text"] for h in a21["health"]), (d.clients_unknown(), [h["text"][:90] for h in a21["health"] if "address" in h["text"]]))
world["downloadclients"] = json.loads(json.dumps(dc0)); world["qbit"] = []; srv2.shutdown(); srv2.server_close(); [(os.remove(f), os.rmdir(os.path.dirname(f))) for f in (F2, F2_LIB)]; rescan(250)
# a client that stops answering: the scan still completes and About says so
srv.shutdown(); srv.server_close(); d.CLIENT_STATUS.clear()
r2 = d.scan(now=now + 60); S2 = d.state(c); a2 = d.about(c)
check("with every client down the scan still finishes", r2 is not None and S2["last_run"]["note"] == "ok")
check("About names each client that could not be read", sum(1 for h in a2["health"] if "could not be read" in h["text"]) >= 3, [h["text"][:60] for h in a2["health"]])
check("with the arrs down, categories still come from folder names (an anime torrent folder stays Anime)", {i["path"]: i["category"] for i in S2["items"]}.get(P["hdr_dl"]) == "anime", [(i["path"][-40:], i["category"]) for i in S2["items"]][:6])
check("downloads fall back to the content-only verdicts, never a guess about seeding", all(i["code"] not in ("LEFTOVER", "ORPHAN", "SEEDING_ONLY") for i in S2["items"]), [i["code"] for i in S2["items"] if i["kind"] == "download"])
c.close(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
