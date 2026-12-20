"""Mutation check: prove the verdict suite has teeth. Copies the code to a temp dir, breaks one rule on purpose, runs tests/verdicts.py there
and demands a FAILURE. If a mutant survives, the suite is decorative for that rule.
Run: python tests/mutation_check.py [all | index]   (CI rotates one mutant per day; 'all' runs every mutant)"""
import datetime, os, shutil, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUTANTS = [   # (name, exact text in dedupearr.py, replacement that silently breaks the rule)
    ("holding bin: a removed torrent's magnet link is not kept with the held file (#24)", 'torrent_ref(torrent), mag, obj["held_id"]', 'torrent_ref(torrent), None, obj["held_id"]'),
    ("holding bin: Delete all now deletes without being told you are sure", 'if sure is not True: return 400, {"error": "this deletes every file', 'if False: return 400, {"error": "this deletes every file'),
    ("holding bin: Delete all now runs beside a scan", 'if SCANNING["on"]: return 409, {"error": "a scan is running; try again in a minute, so nothing is deleted', 'if False: return 409, {"error": "a scan is running; try again in a minute, so nothing is deleted'),
    ("hardlinks never recognised", 'if "library" in kinds and "download" in kinds:', 'if False and "library" in kinds and "download" in kinds:'),
    ("identical copies never confirmed", "if s1 == s2 and (f1 is None or f2 is None or f1 == f2):", "if False and s1 == s2:"),
    ("header-differs duplicates ignored", 'if r["size"] > 3 * SAMPLE and s1.split(":")[1:] == s2.split(":")[1:]:', 'if False:'),
    ("recycle rule never expires", "old = days > RECYCLE_DAYS", "old = days > 999999"),
    ("recycle-bin age counted from the file's own date", "    return max(st.st_mtime, st.st_ctime)", "    return st.st_mtime"),
    ("recycle-bin age read from the modified time again", 'days = int((now - (r.get("arrived") or now)) // 86400)', 'days = int((now - r["mtime"]) // 86400)'),
    ("waste never counted", 'r["size"] if code in ("DUPLICATE_COPY", "DUPLICATE_HEADER", "DOWNLOAD_UNMATCHED", "DOWNLOAD_OTHER_RELEASE", "LEFTOVER", "ORPHAN") else 0', '0'),
    ("morning message counts ignored files", 'needs = [v for v in s["items"] if v["needs_you"]]; back = s["reclaim_bytes"]', 'needs = list(s["items"]); back = s["reclaim_bytes"]'),
    ("morning message sent from the public demo", "    if not NTFY_URL or SANDBOX: return False\n    headers", "    if not NTFY_URL: return False\n    headers"),
    ("morning message hides trouble", 'lines.append("Trouble: " + "; ".join(trouble) if trouble else "No errors since yesterday")', 'lines.append("No errors since yesterday")'),
    ("Auditarr trash counted as library", 'or any(part in AUDITARR_TRASH_NAMES for part in path.split("/")[:-1])', 'or False'),
    ("Auditarr trash offered for emptying", 'elif r["path"] in atrash: verdicts[r["path"]] = ("AUDITARR_BIN"', 'elif False: verdicts[r["path"]] = ("AUDITARR_BIN"'),
    ("Auditarr change never explained", 'if (a := by_auditarr(l["path"])): extra_a[r["path"]] = a;', 'if False and (a := by_auditarr(l["path"])): extra_a[r["path"]] = a;'),
    ("seeding rule always satisfied", 'return (r_ok or d_ok) if rule_for(ci) == "either" else (r_ok and d_ok)', 'return True'),
    ("seeding rule ignores public torrents", 'return "either" if (ci or {}).get("private") is False else "both"', 'return "both"'),
    ("same-title leftovers never noticed", 'if same_title(k, k2):', 'if False:'),
    ("title match: the show's year ignored (Doctor Who 1963 taken for Doctor Who 2005)", 'if ya and yb and not set(ya.split(",")) & set(yb.split(",")): return False', 'if False: return False'),
    ("title match: episode numbers matched on their last digits (E04 taken for S01E104)", 'return pa[1] == pb[1] and season(pa) == season(pb)', 'return str(pa[1]).endswith(str(pb[1])) or str(pb[1]).endswith(str(pa[1]))'),
    ("title match: a number without a season matched in any season (E04 taken for S05E04)", 'season = lambda p: 1 if p[0] is None else p[0]', 'season = lambda p: 0'),
    ("recycle bin mistaken for library", 'if any(p in RECYCLE_HINTS and _hint_marked(p) for p in parts): return "recycle"', 'if any(p in RECYCLE_HINTS and _hint_marked(p) for p in parts): return "library"'),
    ("safety: names: a show called Trash is a recycle bin again (the word counts anywhere in the path)", 'if any(p in RECYCLE_HINTS and _hint_marked(p) for p in parts): return "recycle"', 'if any(p in RECYCLE_HINTS for p in parts): return "recycle"'),
    ("safety: names: an arr's root folders are not asked what a folder is", '("library", [*LIBRARY_DIRS, *KNOWN_LIBRARY["arr"]])', '("library", [*LIBRARY_DIRS])'),
    ("safety: names: a hint word inside one of Plex's library folders still makes a bin or a download", 'if kind: return "library" if plex is not None and i >= plex else kind', 'if kind: return kind'),
    ("safety: names: an arr that does not answer tonight has its root folders forgotten", '    arr = {a: [str(p) for p in ps] for a, ps in was.items() if a in ARRS and ARRS[a]["url"] and isinstance(ps, list)}', '    arr = {}'),
    ("safety: names: a folder named as library and as downloads is downloads", 'and len(dl) > best[0]: best = (len(dl), kind)', 'and len(dl) >= best[0]: best = (len(dl), kind)'),
    ("vanished files kept forever", 'if r["path"] not in seen: c.execute("DELETE FROM verdict WHERE id=?"', 'if False: c.execute("DELETE FROM verdict WHERE id=?"'),
    ("library size double-counts hardlinks", "GROUP BY dev, ino", "GROUP BY path"),
    ("arr match: a record whose library file is gone still ties the download (P1.12)", 'if not (skipped_folder(a["imported"]) or os.path.exists(a["imported"])): return None', 'if False: return None'),
    ("arr match: two candidates and the first one is taken (P1.12)", 'if len({a["imported"] for _, _, a in pick}) != 1: return None', 'if not pick: return None'),
    ("arr match: any file of a torrent is taken for its one import (P1.12)", 'pick = [x for x in recs if held_n.get(_hid(x[0])) == 1]', 'pick = recs'),
    ("arr match: the arr's download id is never asked (P1.12)", 'and (ai := arr_match(r["path"], hs)): via[r["path"]] = ai', 'and False: pass'),
    ("holding bin moves a file that changed since the scan", 'if (st.st_dev, st.st_ino, st.st_size) != (f["dev"], f["ino"], f["size"]):', 'if False:'),
    ("holding bin purge ignores the days", '(now + 1 if everything else now - HOLD_DAYS * 86400,)', '(now + 1e12,)'),
    ("Put back overwrites a new file", 'if os.path.lexists(r["orig"]):\n', 'if False:\n'),
    ("a download still coming in called seeding only", 'elif ci and not ci.get("finished") and code in ("DOWNLOAD_UNMATCHED", "LOOKALIKE"):', 'elif False:'),
    ("the arr's import queue ignored", 'elif (aq := queue_for(r["path"], queue)) and code in', 'elif (aq := None) and code in'),
    ("remove fix deletes the torrent's files", '"core.remove_torrent", [ci["id"], False]', '"core.remove_torrent", [ci["id"], True]'),
    ("remove fix trusts last night's scan", 'if (h := next((h for h in hs if not seeding_done(h)), None)): return "the client says', 'if False: return "the client says'),
    ("remove fix ignores the torrent's other files", 'if others: return remove_pack(c, v, torrent, [path] + others, why, now, cfg)', 'if False: return 1'),
    ("remove fix takes a pack although one file is in no library", 'if odd: return [], 0,', 'if False: return [], 0,'),
    ("remove fix leaves half a pack in the bin when a later file cannot move", 'if code != 200: return back(f"one file of the torrent', 'if code != 200: return code, obj; back(f"one file of the torrent'),
    ("holding bin move ignores the lock Auditarr holds", 'if _lock_theirs(info, age): raise FileBusy(_lock_sentence(info))', 'if False: raise FileBusy(_lock_sentence(info))'),
    ("relink does not lock the library file", 'for p in (v["path"], v.get("twin") or ""): toks.append(', 'for p in (v["path"],): toks.append('),
    ("Put back ignores the lock Auditarr holds", 'tok = lock_take(r["orig"], "putting a file back from the holding bin") if r else None', 'tok = None'),
    ("relink trusts the scan and skips the byte comparison", 'if not same: return 409', 'if False: return 409'),
    ("relink leaves a half-done change when the link fails", 'res = _settle(c, row, finish=False)   # put back the half', 'res = "undone"   # put back the half'),
    ("Put back after a relink overwrites something new", '(so.st_ino, so.st_size) == (r["link_ino"], r["size"]) and so.st_nlink >= 2', 'True'),
    ("seeding clock reset is never noticed", '        info["clock"] = {"since_days"', '        return 0; info["clock"] = {"since_days"'),
    ("seeding clock counted from the add date, not the finish", 'since, frm = (completed, "finished") if 0 < completed <= now + 60 else (added, "added") if 0 < added <= now + 60 else (0, "")', 'since, frm = (added, "added") if 0 < added <= now + 60 else (0, "")'),
    ("seeding clock called reset on any small gap", 'if since_d >= CLOCK_MIN_DAYS and seed_d < since_d / 2 and since_d - seed_d >= CLOCK_MIN_DAYS:', 'if since_d > seed_d:'),
    ("About says nothing about a reset seeding clock", 'if (n := int(_num(st_.get("reset")))) > 0:', 'if False:'),
    ("a seeding row says nothing about a reset clock", 'said = _sentence(v); hs = _j(v, "holders") or ([_j(v, "client")] if _j(v, "client") else []); clock = clock_sentence(hs)', 'said = _sentence(v); clock = ""'),
    ("relink forgets the pair it merged", '"INSERT OR REPLACE INTO merged(path,twin,dev,ino,at,held_id) VALUES(?,?,?,?,?,?)"', '"SELECT ?,?,?,?,?,?"'),
    ("a relinked pair that came apart again looks like a new one", 'sp = sp if sp and sp["twin"] == twin else None', 'sp = None'),
    ("a relink that came apart again counts in can go right now", 'and not unk and not v["split"]   # never in', 'and not unk   # never in'),
    ("morning message counts a relink that came apart again", 'and not v.get("split"))   # the part of', ')   # the part of'),
    ("Move all shown says nothing about a relink that came apart again", 'if _j(r, "split") and r.get("code") == "DUPLICATE_COPY": skipped', 'if False: skipped'),
    ("Put back after a relink still calls the pair merged", 'c.execute("DELETE FROM merged WHERE held_id=?", (hid,)); ', ''),
    ("remove fix rides along with 'Move all'", 'not (kind == "remove" and ci and ckind(ci) in REMOVE_READERS)', 'True'),
    ("remove fix leaves the file in the bin when the client refuses", 'back, _ = restore_held(c, obj["held_id"])', 'back = 0'),
    ("failed usenet job called seeding only", 'elif is_usenet(ci) and ci.get("finished") and code in', 'elif False and is_usenet(ci) and ci.get("finished") and code in'),
    ("client reader: rTorrent ratio read as a whole number", '"ratio": _num(ratio) / 1000', '"ratio": _num(ratio)'),
    ("client reader: Transmission's own 'finished' trusted", 'done = _num(t.get("percentDone")) >= 1 and _num(t.get("leftUntilDone")) == 0', 'done = t.get("isFinished") is True'),
    ("client reader: a switched-off client reported as broken", 'if not must:   # switched off in the arr', 'if False:   # switched off in the arr'),
    ("client discovery from the arrs ignored", 'clients = {}; arr_down = []; found = read_arr_clients(arr_down);', 'clients = {}; arr_down = []; found = [];'),
    ("remove fix moves a file rTorrent still holds", 'if no_remove_call(ci): return 409, {"error": no_remove_sentence(ci)}', 'if False: return 409, {}'),
    ("extras called something to decide", 'if code == "DOWNLOAD_UNMATCHED" and not (is_usenet(ci) and ci.get("finished")) and (xk := extra_kind(r["path"])):', 'if False and (xk := ""):'),
    ("settings: the container's value no longer wins", 'if _envset(name) or (SETTABLE[name][0].startswith("conn:") and group_locked(name)): return', 'if False: return'),
    ("settings: changed from outside the home network without a sign-in", 'if direct_local(ip, headers): return True, ""', 'return True, ""'),
    ("settings: a new address keeps the old password", 'if new.get(u, "") != SETTINGS.get(u, "") and SETTINGS.get(u):', 'if False:'),
    ("settings: FIX_MODE settable from the page", 'unknown = [k for k in list(changes) + reset if k not in SETTABLE]', 'unknown = [k for k in list(changes) + reset if k not in SETTABLE and k != "FIX_MODE"]'),
    ("write gate: nothing checked before a change", 'bad = foreign_request(self.headers, need_json=p != "/login")', 'bad = None'),
    ("write gate: a change that is not JSON taken (a page elsewhere can post text/plain)", 'if need_json and (headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":', 'if False:'),
    ("write gate: a page at another address may change things", 'if _hostport(src, url=True) in own_addresses(headers): return None', 'return None'),
    ("write gate: the browser saying cross-site ignored", 'if (headers.get("Sec-Fetch-Site") or "").strip().lower() in ("cross-site", "same-site"):', 'if False:'),
    ("write gate: a link on another site signs you out", 'if foreign_request(self.headers, need_json=False): return self._redirect("./")', 'if False: return self._redirect("./")'),
    ("write gate: every change but the settings open through a proxy without a sign-in", 'if p in WRITE_REFUSAL:   # every other change', 'if False:   # every other change'),
    ("write gate: loopback through a proxy on the same machine taken for the container itself", 'if v is not None and not _loopback_name(_hostport(v, url=name != "Host")): return False', 'pass'),
    ("write gate: an empty proxy header ignored", 'return any(headers.get(h) is not None for h in PROXY_HEADERS)', 'return any(headers.get(h) for h in PROXY_HEADERS)'),
    ("shared-mount test: two mounts called one", 'if set(lm) & set(dm) and same_dev:', 'if True:'),
    ("remove fix offered for a client it cannot tell", 'if v["fix_kind"] == "remove" and no_remove_call(ci):', 'if False:'),
    ("Plex: the day of grace removed", 'if now - max(r["mtime"], r.get("arrived") or 0) < PLEX_GRACE_H * 3600:', 'if False:'),
    ("Plex: the day of grace counted from the file's own date (an old file imported today)", 'if now - max(r["mtime"], r.get("arrived") or 0) < PLEX_GRACE_H * 3600:', 'if now - r["mtime"] < PLEX_GRACE_H * 3600:'),
    ("Plex: a file with no known arrival time loses its day of grace", 'if now - max(r["mtime"], r.get("arrived") or 0) < PLEX_GRACE_H * 3600:', 'if now - (r.get("arrived") or 0) < PLEX_GRACE_H * 3600:'),
    ("Plex: a list that stops early treated as complete", 'if not md: raise ValueError(f"the list of its library {sec[\'title\']} stopped early ({start} of {total} items)")', 'if not md: return files'),
    ("Plex: a library folder Plex never looks in is not named", 'return "NOT_IN_PLEX_FOLDER", f"no Plex library looks in this folder', 'return None, f"no Plex library looks in this folder'),
    ("Plex: the token sent in the address", 'j = http_json(PLEX_URL + path, headers=h, timeout=timeout)', 'j = http_json(PLEX_URL + path + ("&" if "?" in path else "?") + "X-Plex-Token=" + PLEX_TOKEN, headers=h, timeout=timeout)'),
    ("Plex: verdicts although Plex's folders are not folders seen here (path map missing)", 'if folders and not any(os.path.isdir(f) for f, _ in folders):', 'if False:'),
    # 2026-12-16: no client saying anything about a file means "not known", never "nothing holds it" (a client down, a cross-seed, a path map missing, a restart)
    ("client down: a client not heard from counts as 'nothing holds it'", 'def unknown_for(path, ctx):\n', 'def unknown_for(path, ctx):\n    return []\n'),
    ("client reader: a second torrent on one file replaces the first (cross-seeding)", 'out.setdefault(key, []).append(info)', 'out[key] = [info]'),
    ("client reader: a client answering in folders Dedupearr cannot see called fine (path map missing)", 'if got and not seen:   #', 'if False:   #'),
    ("remove fix and holding bin go on while a client does not answer", 'if not must: continue\n                raise NotNow(', 'continue\n                raise NotNow('),
    ("holding bin moves an orphan a torrent holds since the scan", 'if (err := changed_now(v["path"], v, fresh, "bin")): return 409', 'if False: return 409'),
    ("remove fix ignores a torrent added since the scan", 'if new: return f"{new[0][\'client\']} now holds this file', 'if False: return f"{new[0][\'client\']} now holds this file'),
    ("remove fix takes a pack although another torrent shares one of its files", 'if shared: return [], 0, f"another torrent also holds', 'if False: return [], 0, f"another torrent also holds'),
    ("remove fix forgets a client found through an arr after a restart", 'for cid, s in _saved_plan().items():', 'for cid, s in {}.items():'),
    ("Setup tab forgets a client found through an arr after a restart (#22)", 'next((a for a in remembered_clients().values() if a["kind"] == g', 'next((a for a in ACTIVE.values() if a["kind"] == g'),
    ("holding bin moves a file before its record is saved", 'MOVING.add(row["id"]); c.commit()   # marked as ours', 'MOVING.add(row["id"])   # marked as ours'),
    ("holding bin lets a scan settle a move under way", 'MOVING.add(row["id"]); c.commit()   # marked as ours', 'c.commit(); MOVING.add(row["id"])   # marked as ours'),
    ("holding bin lets another run settle a move under way", 'if info is not None and info.get("app") == LOCK_APP and age <= LOCK_STALE_H * 3600: continue', 'if False: continue'),
    ("holding bin leaves empty folders after a move it undid", 'if res == "undone": tidy_holding(os.path.dirname(dest))', 'if False: tidy_holding(os.path.dirname(dest))'),
    ("holding bin settles a finished move a second time", 'if not now_ or now_["state"] != "moving": continue', 'if not now_: continue'),
    ("holding bin forgets a move cut short by a crash", "for r in c.execute(\"SELECT * FROM held WHERE state='moving'\").fetchall():", "for r in []:"),
    ("relink leaves the download's name missing for a moment", 'os.link(path, dest); row["made"].add("dest"); os.link(link_to, relink_tmp(path, hid)); os.rename(relink_tmp(path, hid), path)', 'os.rename(path, dest); row["made"].add("dest"); os.link(link_to, path)'),
    ("relink goes on while a client downloads the file right now", 'if (err := changed_now(path, v, fresh, "relink")): return 409', 'if False: return 409'),
    # D5 (2026-12-17): two clients of one kind are two clients
    ("client plan: one address per kind again, a second qBittorrent dropped", 'if i["cid"] in read or (i["cid"] in soft and not f["enabled"]): continue', 'if any(x["kind"] == k for x, _ in read.values()) or (i["cid"] in soft and not f["enabled"]): continue'),
    ("holding bin asks one client per kind right before a move", 'want = {cid: (cfg, True) for cid, (cfg, _) in read.items()}', 'want = {cid: (cfg, True) for cid, (cfg, _) in read.items() if cid == next(c2 for c2, (f2, _) in read.items() if f2["kind"] == cfg["kind"])}'),
    ("remove fix tells the first client of the kind, not the one that holds the torrent", 'cfg = fresh["cfg"].get(cur.get("cid"))', 'cfg = next((x for x in fresh["cfg"].values() if x["kind"] == ckind(cur)), None)'),
    ("client identity: the same torrent in two qBittorrents counted as one torrent", 'def _hid(h): return (str(h.get("cid") or h.get("client")), str(h.get("id")))', 'def _hid(h): return (ckind(h), str(h.get("id")))'),
    ("client identity: two qBittorrents that answer differently read as one", 'sig = (cfg["kind"], frozenset((p, str(h.get("id"))) for p, lst in ans.items() for h in lst if isinstance(h, dict)))', 'sig = (cfg["kind"],)'),
    # #38: folders the scan skips
    ("skip: a skipped folder is walked anyway", 'if n != hold and n not in skip: stack.append(e.path)', 'if n != hold: stack.append(e.path)'),
    ("skip: a download linked into a skipped folder looks free", 'if sdev and r["dev"] in sdev and r["nlink"] > len(groups[(r["dev"], r["ino"])]):', 'if False:'),
    ("safety: links: a folder that became a link is followed like any folder", '    try: return os.path.realpath(path) == os.path.join(os.path.realpath(top), os.path.relpath(path, top))', '    try: return True'),
    ("safety: links: Put back follows a link at the file's old folder", 'if not plain_way(r["orig"]): return 409, {"error": "a folder on the way to its old place', 'if False: return 409, {"error": "a folder on the way to its old place'),
    ("safety: links: Put back takes the file out of a holding-bin folder that is a link", 'if not plain_way(r["held"], held_top(r["orig"], r["held"])): return 409,', 'if False: return 409,'),
    ("safety: links: the purge deletes through a holding-bin folder that is a link", 'if not plain_way(r["held"], held_top(r["orig"], r["held"])): c.execute("UPDATE held SET note=?', 'if False: c.execute("UPDATE held SET note=?'),
    ("safety: links: folders are made behind a link in the holding bin before it is noticed", 'if not plain_way(dest, HOLDING_DIR): return 409, {"error": "a folder inside the holding bin', 'if False: return 409, {"error": "a folder inside the holding bin'),
    ("safety: links: a move cut short is put back through a folder that became a link", 'if not (plain_way(orig) and plain_way(dest, held_top(orig, dest))):   # one of', 'if False:   # one of'),
    ("safety: two presses: another thread is handed the lock a thread already holds", 'if h[0] != me: raise FileBusy(SAY_IN_FLIGHT)', 'if False: raise FileBusy(SAY_IN_FLIGHT)'),
    ("safety: two presses: a file whose move is under way is taken by a second press", 'if any(IN_FLIGHT[p][0] != me for p in paths if p in IN_FLIGHT): raise FileBusy(SAY_IN_FLIGHT)', 'if False: raise FileBusy(SAY_IN_FLIGHT)'),
    ("safety: two presses: a press that gives up removes the name another press made in the bin", 'if (made is not None and "dest" not in made) or other: res, sql = "undone", gone', 'if False: res, sql = "undone", gone'),
    ("safety: two presses: after a restart a second record for one file in the bin is kept", 'other = c.execute("SELECT 1 FROM held WHERE held=? AND id!=?', 'other = c.execute("SELECT 1 FROM held WHERE held=? AND id=?'),
    ("safety: two presses: the long fix is looked at in one step and started in another", '            if FIXING["path"]: return 409', '            if False: return 409'),
    ("safety: library file: a removal no longer looks at the library file it was judged against", 'if (err := twin_changed(c, v)): return 409, {"error": err[0].upper() + err[1:]}', 'if False: return 409, {"error": ""}'),
    ("safety: library file: a pack starts moving before its library files are looked at", 'if (n := sum(1 for p in hold if twin_changed(c, rows[p]))):', 'if (n := 0):'),
    ("safety: library file: one written to since the scan passes when its size is the same", '(st.st_dev, st.st_ino, st.st_size, st.st_mtime) == (f["dev"], f["ino"], f["size"], f["mtime"])', '(st.st_dev, st.st_ino, st.st_size) == (f["dev"], f["ino"], f["size"])'),
    ("safety: library file: one the scan has no record of counts as unchanged", 'if not f: return "" if v.get("code") == "LEFTOVER" else SAY_TWIN_CHANGED', 'if not f: return ""'),
    ("skip: a download imported into a skipped folder looks like a leftover", 'if ai and ai.get("imported") and (sf := skipped_folder(ai["imported"])):', 'if False and (sf := ""):'),
    ("skip: a file in a skipped folder can be moved to the holding bin", '    if (no := skip_refusal(path, link_to)): return 409, {"error": no}   # #38', '    pass   # #38'),
    ("skip: a torrent that also holds a skipped folder is removed", '        if any(holds_skipped(p) for p in mine): return 409, {"error": SAY_SKIP_TORRENT}', '        pass'),
    ("skip: rows of a newly skipped folder stay until the next scan", 'c.execute("DELETE FROM verdict WHERE path=?", (r["path"],)); closed += 1', 'closed += 1'),
    ("skip: taking a folder off the list brings back a file that changed meanwhile", 'if not isinstance(vr, dict) or not stat_regular(st) or (isinstance(fr, dict) and (st.st_dev, st.st_ino, st.st_size) != (fr.get("dev"), fr.get("ino"), fr.get("size"))): continue', 'if not isinstance(vr, dict): continue'),
    ("hidden folders: one skipped from About stays listed as library", 'not skipped_folder(str(f.get("path") or ""))]', 'True]'),
    ("disk: the holding bin takes the lock before it looks the path up in the scan's record (#30, #31)", '    f = c.execute("SELECT path FROM file WHERE path=?", (path,)).fetchone()   # the lock', '    lock_drop(lock_take(path, "a look first")); f = c.execute("SELECT path FROM file WHERE path=?", (path,)).fetchone()   # the lock'),
    ("disk: a remove fix looks at a torrent's other files on the disk before the scan's record knows them (#31)", 'q = known[p] if p in known else client_file(p)', 'q = known[p] if p in known else p'),
    ("Unraid: a pair split across cache and array is offered as one file", 'return {"here": a, "twin": b} if a and b and a != b else None', 'return None'),   # P4.2
    ("Unraid: a relink no longer asks where the two files are right now", 'if (ap := apart_of(path, twin)): return None,', 'if (ap := None): return None,'),
    ("Unraid: a system that is not Unraid is asked for a disk name too", 'if m and m["fs"].split(".")[-1] == "shfs" else None', 'if m else None'),
]
arg = sys.argv[1] if len(sys.argv) > 1 else str(datetime.date.today().timetuple().tm_yday % len(MUTANTS))
todo = MUTANTS if arg == "all" else [] if arg == "anchors" else [MUTANTS[int(arg) % len(MUTANTS)]]
src = open(os.path.join(ROOT, "dedupearr.py")).read(); bad = 0
if arg == "anchors":   # every run: each mutant must still find its line (2026-11-12: a security fix moved one, and the one-a-day rotation would not have said so for weeks)
    miss = [n for n, old, _ in MUTANTS if old not in src and old.replace("id=?", "path=?") not in src]
    print(f"{len(MUTANTS) - len(miss)} of {len(MUTANTS)} mutant anchors found" + (": missing " + ", ".join(miss) if miss else "")); sys.exit(1 if miss else 0)
for name, old, new in todo:
    if old not in src:   # the vanished-files mutant anchors on a line that uses 'path', not 'id'
        alt = old.replace("id=?", "path=?")
        if alt in src: old, new = alt, new.replace("id=?", "path=?")
        else: print(f"FAIL mutant '{name}': anchor text not found in dedupearr.py (update the mutant)"); bad += 1; continue
    tmp = tempfile.mkdtemp(prefix="dedupearr-mut-")
    shutil.copytree(os.path.join(ROOT, "tests"), os.path.join(tmp, "tests"), ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(os.path.join(ROOT, "ui.html"), tmp)   # tests/auth.py reads the page too: without it the suite fails whatever the mutant, and every mutant looks caught
    open(os.path.join(tmp, "dedupearr.py"), "w").write(src.replace(old, new, 1))
    suites = [os.path.join(tmp, "tests", "verdicts.py")] + ([os.path.join(tmp, "tests", "clients.py")] if any(w in name for w in ("seeding", "import", "usenet", "client")) else []) + ([os.path.join(tmp, "tests", "fixes.py")] if "holding" in name or "Put back" in name or "remove fix" in name or "relink" in name else []) + ([os.path.join(tmp, "tests", "digest.py")] if "morning message" in name else []) + ([os.path.join(tmp, "tests", "auditarr_link.py")] if "Auditarr" in name else []) + ([os.path.join(tmp, "tests", "settings.py")] if name.startswith(("settings", "shared-mount")) else []) + ([os.path.join(tmp, "tests", "plex.py")] if name.startswith("Plex") else []) + ([os.path.join(tmp, "tests", "auth.py")] if name.startswith("write gate") else []) + ([os.path.join(tmp, "tests", "plain_language.py")] if name.startswith("title match") else []) + ([os.path.join(tmp, "tests", "skip_folders.py")] if name.startswith("skip:") else []) + ([os.path.join(tmp, "tests", "hidden_folders.py")] if name.startswith("hidden folders") else []) + ([os.path.join(tmp, "tests", "disk_paths.py")] if name.startswith("disk:") else [])
    suites = [os.path.join(tmp, "tests", "verdicts.py")] + ([os.path.join(tmp, "tests", "clients.py")] if any(w in name for w in ("seeding", "import", "usenet", "client")) else []) + ([os.path.join(tmp, "tests", "fixes.py")] if "holding" in name or "Put back" in name or "remove fix" in name or "relink" in name else []) + ([os.path.join(tmp, "tests", "digest.py")] if "morning message" in name else []) + ([os.path.join(tmp, "tests", "auditarr_link.py")] if "Auditarr" in name else []) + ([os.path.join(tmp, "tests", "settings.py")] if name.startswith(("settings", "shared-mount")) else []) + ([os.path.join(tmp, "tests", "plex.py")] if name.startswith("Plex") else []) + ([os.path.join(tmp, "tests", "auth.py")] if name.startswith("write gate") else []) + ([os.path.join(tmp, "tests", "plain_language.py")] if name.startswith("title match") else []) + ([os.path.join(tmp, "tests", "skip_folders.py")] if name.startswith("skip:") else []) + ([os.path.join(tmp, "tests", "unraid.py")] if name.startswith("Unraid") else [])
    suites = [os.path.join(tmp, "tests", "verdicts.py")] + ([os.path.join(tmp, "tests", "clients.py")] if any(w in name for w in ("seeding", "import", "usenet", "client")) else []) + ([os.path.join(tmp, "tests", "fixes.py")] if "holding" in name or "Put back" in name or "remove fix" in name or "relink" in name else []) + ([os.path.join(tmp, "tests", "digest.py")] if "morning message" in name else []) + ([os.path.join(tmp, "tests", "arr_match.py")] if name.startswith("arr match") else []) + ([os.path.join(tmp, "tests", "auditarr_link.py")] if "Auditarr" in name else []) + ([os.path.join(tmp, "tests", "settings.py")] if name.startswith(("settings", "shared-mount")) else []) + ([os.path.join(tmp, "tests", "plex.py")] if name.startswith("Plex") else []) + ([os.path.join(tmp, "tests", "auth.py")] if name.startswith("write gate") else []) + ([os.path.join(tmp, "tests", "plain_language.py")] if name.startswith("title match") else []) + ([os.path.join(tmp, "tests", "skip_folders.py")] if name.startswith("skip:") else [])
    suites += [os.path.join(tmp, "tests", "safety.py")] if name.startswith("safety:") else []
    caught = any(subprocess.run([sys.executable, t], capture_output=True, text=True, timeout=600).returncode != 0 for t in suites)
    p = subprocess.run([sys.executable, suites[-1]], capture_output=True, text=True, timeout=600) if not caught else subprocess.CompletedProcess([], 1, "", "")
    print(f"{'PASS' if caught else 'FAIL'} mutant '{name}': {'caught by the suite' if caught else 'SURVIVED - the suite did not notice'}  ({[l for l in p.stdout.splitlines() if l.startswith('FAIL')][:2]})")
    bad += 0 if caught else 1; shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{len(todo) - bad} of {len(todo)} mutants caught"); sys.exit(1 if bad else 0)
