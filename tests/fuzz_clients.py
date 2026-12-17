"""Fuzz the client and arr answers: the fake clients reply with randomly wounded JSON (keys gone, nulls, wrong types, huge strings).
The scan must finish every time, verdict codes must stay valid, and nothing may be called waste without a size.
D5 (2026-12-17): a second qBittorrent, wounded too, holds one file; then random set-ups of two clients of one kind, with a check right before a fix.
Run: python tests/fuzz_clients.py [rounds=12] [seed=7]   Exit 1 on any broken rule or crash."""
import os, sys, time, tempfile, socket, atexit, shutil, json, random
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
TMP = tempfile.mkdtemp(prefix="dedupearr-fuzzc-"); DATA = os.path.join(TMP, "data")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # the fake disk goes when the test ends, pass or fail (#36)
import fake_disk, mock_clients  # noqa: E402
N = int(sys.argv[1]) if len(sys.argv) > 1 else 12; SEED = int(sys.argv[2]) if len(sys.argv) > 2 else 7
def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); n = s.getsockname()[1]; s.close(); return n
port = free_port(); M = f"http://127.0.0.1:{port}"
P = fake_disk.build(DATA); P.update(mock_clients.extra_files(DATA, fake_disk.blob)); world = mock_clients.world_for(P, DATA)
# D5: a second qBittorrent at its own address, switched on in Radarr, alone in holding F2 (private, ratio 0.1: never free while it holds it)
port2 = free_port(); F2 = fake_disk.blob(f"{DATA}/torrents/movies/Second.Client.Film.2021.1080p/Second.Client.Film.2021.1080p.mkv", 19, "second-client")
w2 = {"qbit": [{"id": "2c1f0a", "name": "Second.Client.Film.2021.1080p", "save_path": f"{DATA}/torrents/movies", "files": ["Second.Client.Film.2021.1080p/Second.Client.Film.2021.1080p.mkv"], "state": "uploading", "ratio": 0.1, "seeding_time": 86400, "label": "movies", "private": True},
               {"id": "2c1f0b", "name": "Own.Pack", "save_path": f"{DATA}/torrents/movies", "files": ["Own.Pack.mkv"], "state": "uploading", "ratio": 3.0, "seeding_time": 40 * 86400, "label": ""}]}
world["downloadclients"]["radarr"].append(mock_clients._dc("QBittorrent", True, 2, "/qbit", port=port2, host="127.0.0.1"))
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, MIN_SIZE_MB="1", HASH_BUDGET_MB="100", CLIENT_TIMEOUT="5", **mock_clients.env_for(M))
import dedupearr as d  # noqa: E402
fake_disk.planted_times(d)   # #48: files planted with an old date arrived on that date
CID2 = d.client_id("qBittorrent", f"http://127.0.0.1:{port2}/qbit"); ASKED = []; _qb = d.READERS["qBittorrent"]; _arrs = d.read_arr_clients; FOUND = []
def _rec_qb(cfg, timeout=None):   # what each qBittorrent answered, by identity
    try: got = _qb(cfg, timeout)
    except Exception as e: ASKED.append((cfg.get("cid"), e)); raise
    ASKED.append((cfg.get("cid"), got)); return got
def _rec_arrs(down=None): FOUND[:] = _arrs(down); return FOUND
d.READERS["qBittorrent"] = _rec_qb; d.read_arr_clients = _rec_arrs
bad = 0; crashed = 0; f2_rounds = [0, 0, 0]   # the second qBittorrent: held F2 / silent while switched on / not asked or said it does not hold it
for n in range(N):
    srv = mock_clients.start(world, port, mangle_seed=SEED + n); srv2 = mock_clients.start(w2, port2, mangle_seed=SEED + n + 1000); ASKED.clear()
    try:
        r = d.scan(now=time.time() + n)
    except Exception as e:
        crashed += 1; print(f"FAIL round {n}: scan crashed on a wounded answer: {e!r}"); srv.shutdown(); srv.server_close(); srv2.shutdown(); srv2.server_close(); continue
    c = d.db(); S = d.state(c); c.close(); srv.shutdown(); srv.server_close(); srv2.shutdown(); srv2.server_close()
    ans2 = next((a for cid, a in reversed(ASKED) if cid == CID2), None); listed = any(f.get("known") and f.get("enabled") and f.get("url") and d.client_id(f["kind"], f["url"]) == CID2 for f in FOUND)
    i2 = next((i for i in S["items"] if i["path"] == F2), None); free2 = bool(i2 and (i2["removable"] or i2["fixable"] or i2["bulk"]))
    held2 = isinstance(ans2, dict) and F2 in ans2; silent2 = listed and isinstance(ans2, Exception); f2_rounds[0 if held2 else 1 if silent2 else 2] += 1
    if free2 and (held2 or listed and not isinstance(ans2, dict)): bad += 1; print(f"FAIL round {n}: the file only the second qBittorrent holds is called free although it {'named it' if held2 else 'was switched on in Radarr and did not answer' if silent2 else 'was switched on in Radarr and never asked'}: {i2['plain'][-140:]}")
    px = [i for i in S["items"] if i["code"] in d.PLEX_CODES]   # P2.5: a wounded Plex answer never crashes the scan, and a Plex that was not read in full says nothing
    if px and not d.PLEX_STATUS.get("ok"): bad += 1; print(f"FAIL round {n}: {len(px)} Plex verdict(s) although Plex was not read in full: {d.PLEX_STATUS.get('note')}")
    if any(i["kind"] != "library" or i["wasted"] or i["fixable"] for i in px): bad += 1; print(f"FAIL round {n}: a Plex verdict on something that is not a library file, or counted as waste, or with a fix")
    if world["plex"]["token"] in str(d.LOG) + str(d.ERRORS) + str(S["plex"]): bad += 1; print(f"FAIL round {n}: Plex's secret reached a log line or the page")
    plex_rounds = globals().get("plex_rounds", [0, 0]); plex_rounds[0 if d.PLEX_STATUS.get("ok") else 1] += 1
    if r is None or S["last_run"]["note"] != "ok": bad += 1; print(f"FAIL round {n}: scan did not end ok: {S['last_run']}")
    for i in S["items"]:
        if i["code"] not in d.LABEL: bad += 1; print(f"FAIL round {n}: unknown code {i['code']}")
        if i["wasted"] not in (0, i["size"]): bad += 1; print(f"FAIL round {n}: wasted is neither 0 nor the size: {i['path']}")
        if not i["plain"].endswith(".") or "None" in i["plain"] or "nan" in i["plain"].lower(): bad += 1; print(f"FAIL round {n}: sentence broke: {i['plain'][-80:]!r}")
        if i["client_text"] and ("None" in i["client_text"] or "nan" in i["client_text"]): bad += 1; print(f"FAIL round {n}: client line broke: {i['client_text']!r}")
    if S["now_bytes"] > S["reclaim_bytes"] + S["decide_bytes"]: bad += 1; print(f"FAIL round {n}: 'can go now' exceeds the waste")
    down = [k for k, v in d.CLIENT_STATUS.items() if (k in d.CLIENTS or v.get("kind") in d.CLIENTS) and not v.get("ok")]; down_rounds = globals().get("down_rounds", [0]); down_rounds[0] += 1 if down else 0
    if down and any(i["kind"] == "download" and (i["removable"] or i["fixable"] or i["bulk"]) for i in S["items"]): bad += 1; print(f"FAIL round {n}: {down} not read, yet a download is called free or has a button")   # 2026-12-16: not known is not free
    if any(i.get("unknown") and (i["removable"] or i["fixable"] or i["bulk"]) for i in S["items"]): bad += 1; print(f"FAIL round {n}: a row that says it is not known still has a button")
print(f"The second qBittorrent held its file in {f2_rounds[0]} rounds, was switched on and silent in {f2_rounds[1]}, was not asked or did not name it in {f2_rounds[2]}")
d.READERS["qBittorrent"] = _qb; d.read_arr_clients = _arrs
# ---- D5: two clients of one kind in random set-ups (answers not wounded). Each round picks the kind, whether the first is set here or only found through
# Sonarr, where the second is listed (Sonarr or Radarr, switched on or off, at its own address or at the first one's), which of them hold F (a download no
# arr imported), whether the second answers, and what changes before a fix. The rules: a file a client holds is never free; while a switched-on client is
# silent nothing in the download folders is free; a file nobody holds is free once every client answered; the check right before a fix agrees with what
# the clients say at that moment. The second always seeds something of its own too: two clients never answer with exactly the same torrents unless they
# are one client (see same_client).
rnd = random.Random(SEED); world["downloadclients"]["radarr"].pop(); dc0 = json.loads(json.dumps(world["downloadclients"])); srv = mock_clients.start(world, port); wB = {}; srvB = mock_clients.start(wB, port2)
F = fake_disk.blob(f"{DATA}/torrents/movies/Fuzz.Two.Clients.2020.1080p/Fuzz.Two.Clients.2020.1080p.mkv", 23, "fuzz-two-clients"); topo = {"rounds": 0, "free": 0, "fix_checked": 0}
d.FIX_MODE = "on"
def tor(tid, rel, ratio=0.1): return {"id": tid, "name": rel.split("/")[0], "save_path": f"{DATA}/torrents/movies", "files": [rel], "state": "Seeding", "ratio": ratio, "seeding_time": 86400, "label": "movies", "private": True}
TF = "Fuzz.Two.Clients.2020.1080p/Fuzz.Two.Clients.2020.1080p.mkv"
for n in range(N * 2):
    kind = rnd.choice(["qBittorrent", "Deluge"]); key, base, impl = ("qbit", "/qbit", "QBittorrent") if kind == "qBittorrent" else ("deluge", "/deluge", "Deluge")
    a_here = rnd.random() < 0.6; b_app = rnd.choice(["sonarr", "radarr"]); b_on = rnd.random() < 0.7; b_same = rnd.random() < 0.2; b_up = rnd.random() < 0.75
    holds = rnd.choice(["none", "a", "b", "both", "both-same-hash"]); world["downloadclients"] = json.loads(json.dumps(dc0)); url0 = d.CLIENTS[kind]["url"]
    a_list = [t for t in world.get(key, []) if t["id"] not in ("fz-a", "fz-x")]; world[key] = a_list + ([tor("fz-a" if holds != "both-same-hash" else "fz-x", TF)] if holds in ("a", "both", "both-same-hash") else [])
    wB.clear(); wB[key] = [tor("fz-own", "Own.Second.mkv", 3.0)] + ([tor("fz-b" if holds != "both-same-hash" else "fz-x", TF)] if holds in ("b", "both", "both-same-hash") else [])
    if not b_up: wB["_down"] = {key}
    if not a_here: d.CLIENTS[kind]["url"] = ""; world["downloadclients"]["sonarr"].append(mock_clients._dc(impl, True, 1, base))
    world["downloadclients"][b_app].append(mock_clients._dc(impl, b_on, 2, base) if b_same else mock_clients._dc(impl, b_on, 2, base, port=port2, host="127.0.0.1"))
    try:
        d.scan(now=time.time() + 100 + n); c = d.db(); S = d.state(c); row = next(i for i in S["items"] if i["path"] == F)
        held_by_b = not b_same and b_up and holds in ("b", "both", "both-same-hash"); held_by_a = holds in ("a", "both", "both-same-hash")
        must_down = not b_same and b_on and not b_up; dl_free = [i["path"] for i in S["items"] if i["kind"] == "download" and (i["removable"] or i["fixable"] or i["bulk"])]
        free = row["removable"] or row["fixable"] or row["bulk"]; topo["rounds"] += 1; topo["free"] += 1 if free else 0
        want_free = not must_down and not held_by_a and not held_by_b
        what = f"{kind}, first {'set here' if a_here else 'via Sonarr'}, second in {b_app} {'on' if b_on else 'off'} {'at the same address' if b_same else 'at its own'} {'up' if b_up else 'down'}, held by {holds}"
        if free != want_free: bad += 1; print(f"FAIL D5 round {n} ({what}): the file is {'free' if free else 'not free'}, expected {'free' if want_free else 'not free'}: {row['code']} {row['plain'][-120:]}")
        if must_down and dl_free: bad += 1; print(f"FAIL D5 round {n} ({what}): a switched-on client was silent, yet {len(dl_free)} download(s) are free")
        if free and row["fix_kind"] == "bin":   # the check right before a fix, after the world moves on
            now_a = rnd.random() < 0.3; now_b = rnd.random() < 0.3; b_up2 = b_up if rnd.random() < 0.7 else not b_up
            if now_a: world[key] = world[key] + [tor("fz-late-a", TF)]
            if now_b: wB[key] = wB[key] + [tor("fz-late-b", TF)]
            wB.pop("_down", None)
            if not b_up2: wB["_down"] = {key}
            try: fresh = d.ask_clients_now(); err = d.changed_now(F, dict(c.execute("SELECT * FROM verdict WHERE path=?", (F,)).fetchone()), fresh, "bin"); notnow = False
            except d.NotNow: err, notnow = "", True
            must_down2 = not b_same and b_on and not b_up2   # a client switched on and silent now stops every move
            held_now = now_a or (not b_same and b_up2 and (now_b or holds in ("b", "both", "both-same-hash")))   # a switched-off second that was silent at the scan may answer now
            topo["fix_checked"] += 1
            if must_down2 and not notnow: bad += 1; print(f"FAIL D5 round {n} ({what}): the second client is switched on and silent at fix time, yet the check went on ({err or 'nothing said'})")
            elif not must_down2 and held_now and not (notnow or err): bad += 1; print(f"FAIL D5 round {n} ({what}): a client holds the file at fix time (first {now_a}, second {now_b}), yet the check said it may go")
            elif not must_down2 and not held_now and (notnow or err): bad += 1; print(f"FAIL D5 round {n} ({what}): nothing holds the file at fix time and every client answers, yet the check refused: {err or 'NotNow'}")
        c.close()
    except Exception as e: crashed += 1; print(f"FAIL D5 round {n}: crashed: {e!r}")
    finally: d.CLIENTS[kind]["url"] = url0; world[key] = [t for t in world.get(key, []) if not str(t["id"]).startswith("fz-")]
srv.shutdown(); srv.server_close(); srvB.shutdown(); srvB.server_close(); d.FIX_MODE = "dryrun"
print(f"Two clients of one kind: {topo['rounds']} random set-ups, the file was free in {topo['free']}, the check before a fix was tried in {topo['fix_checked']}")
print(f"Plex was read in full in {globals().get('plex_rounds', [0, 0])[0]} rounds and refused as incomplete in {globals().get('plex_rounds', [0, 0])[1]}")
print(f"A download client was not read in full in {globals().get('down_rounds', [0])[0]} rounds (no download may then be free)")
print(f"\n{N} rounds of wounded client answers, {crashed} crash(es), {bad} broken rule(s)"); sys.exit(1 if bad or crashed else 0)
