"""The public demo (SANDBOX=1): the page knows it is the demo, the health says so, and writes are rate-limited per visitor. Last, the playground is
started the way sandbox/run.sh starts it, and must show every example of the fake disk (D9). Run: python tests/sandbox_mode.py   Exit 1 on failure."""
import os, sys, json, time, tempfile, socket, urllib.request, urllib.error, atexit, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
TMP = tempfile.mkdtemp(prefix="dedupearr-sbx-"); DATA = os.path.join(TMP, "data")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # the fake disk goes when the test ends, pass or fail (#36)
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, MIN_SIZE_MB="1", SANDBOX="1", SANDBOX_RATE="5")
import fake_disk  # noqa: E402
import dedupearr as d  # noqa: E402
fake_disk.planted_times(d)   # #48: files planted with an old date arrived on that date
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:200]}]"))
fake_disk.build(DATA); s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
srv = d.serve(port, block=False); base = f"http://127.0.0.1:{port}"
def post(p, body=None, ip=None):
    req = urllib.request.Request(base + p, data=json.dumps(body or {}).encode(), headers={"Content-Type": "application/json", **({"X-Forwarded-For": ip} if ip else {})}, method="POST")
    try: r = urllib.request.urlopen(req, timeout=10); return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")
st, j = post("/api/scan"); time.sleep(1.5)
state = json.loads(urllib.request.urlopen(base + "/api/state", timeout=10).read())
check("the state says it is the demo and carries the note", state["sandbox"] is True and "resets on the hour" in state["sandbox_note"], state.get("sandbox_note"))
about = json.loads(urllib.request.urlopen(base + "/api/about", timeout=10).read())
check("About health names the demo", any("public demo" in h["text"] for h in about["health"]))
codes = [post("/api/ignore", {"path": "/x"}, ip="203.0.113.9")[0] for _ in range(7)]
check("a visitor gets SANDBOX_RATE writes a minute, then 429 with a plain message", codes[:5] == [200] * 5 and codes[5] == 429, codes)
st2, j2 = post("/api/ignore", {"path": "/x"}, ip="203.0.113.9"); check("the 429 says what to do", st2 == 429 and "slow down" in j2["error"], j2)
check("another visitor is not affected", post("/api/ignore", {"path": "/x"}, ip="203.0.113.10")[0] == 200)
check("reads are never limited", all(urllib.request.urlopen(base + "/api/state", timeout=10).status == 200 for _ in range(10)))
# 2026-12-16: without a sign-in only your own network may change things; the demo has no sign-in and every button still works for its visitors
got = {p: post(p, b, ip="203.0.113.30") for p, b in (("/api/fix", {"path": "/nowhere.mkv"}), ("/api/purge", {"sure": True, "ids": []}), ("/api/restore", {"id": 999}))}
check("a demo visitor through the proxy reaches the fixes, Delete all now and Put back (answered about the file, not refused)", got["/api/fix"][0] == 404 and got["/api/purge"][0] == 200 and got["/api/restore"][0] == 404 and not any("own network" in str(v[1]) for v in got.values()), got)
check("the demo's settings stay fixed", post("/api/settings", {"set": {"RECYCLE_DAYS": "7"}}, ip="203.0.113.31")[0] == 403)
req = urllib.request.Request(base + "/api/purge", data=b'{"sure":true}', headers={"Content-Type": "text/plain", "Origin": "https://evil.example", "X-Forwarded-For": "203.0.113.32"}, method="POST")
try: st3 = urllib.request.urlopen(req, timeout=10).status
except urllib.error.HTTPError as e: st3 = e.code
check("the demo too refuses a change that is not JSON from its own page", st3 == 415, st3)
check("the page still says read-only (the demo changes nothing either)", state["read_only"] is True)
srv.shutdown()
# D9 (2026-12-16): the playground started the way sandbox/run.sh starts it: its own command and its own settings, with this checkout for /app and a
# temp folder for /data. The app counts bin age and Plex's day of grace from when a file got to its place (#48, D7), and a fake disk built a second
# ago got everywhere a second ago, so only a playground that believes the dates the fake disk planted still shows its old examples.
import re, signal, subprocess  # noqa: E402
run_sh = open(os.path.join(ROOT, "sandbox", "run.sh")).read(); free = []
for _ in range(2): s_ = socket.socket(); s_.bind(("127.0.0.1", 0)); free.append(s_.getsockname()[1]); s_.close()
mock_port, app_port = (str(x) for x in free); PG = os.path.join(TMP, "playground"); PG_DATA = os.path.join(PG, "data")
cmd = re.search(r'sh -c "([^"]+)"', run_sh).group(1)
cmd = re.sub(r"(?<=\s)/data\b", PG_DATA, cmd).replace("/app/", ROOT + "/").replace("python3 ", sys.executable + " ").replace("8765", mock_port)
env = {k: v.strip('"').replace("8765", mock_port) for k, v in re.findall(r"-e (\w+)=(\S+)", run_sh) if "$" not in v}
env.update({k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LD_LIBRARY_PATH", "TMPDIR") if k in os.environ}, PYTHONUNBUFFERED="1", TZ="UTC", CONFIG_DIR=os.path.join(PG, "config"), SCAN_ROOTS=PG_DATA, PORT=app_port)
os.makedirs(PG_DATA); os.makedirs(env["CONFIG_DIR"]); pg_log = os.path.join(PG, "log.txt")
pg = subprocess.Popen(["sh", "-c", cmd], env=env, cwd=PG, stdout=subprocess.DEVNULL, stderr=open(pg_log, "w"), start_new_session=True)
atexit.register(lambda: pg.poll() is None and os.killpg(pg.pid, signal.SIGTERM))   # the playground's own process group: its app and its fake clients
pg_state = {}; deadline = time.time() + 90
while time.time() < deadline and pg.poll() is None:
    try: pg_state = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{app_port}/api/state", timeout=5).read())
    except (OSError, ValueError): pg_state = {}
    if (pg_state.get("last_run") or {}).get("note") == "ok": break
    time.sleep(1)
import mock_clients  # noqa: E402
PP = fake_disk.paths(PG_DATA); PP.update(mock_clients.extra_files(PG_DATA, lambda path, *a: path)); pgc = {i["path"]: i["code"] for i in pg_state.get("items", [])}
pc = lambda k: pgc.get(PP[k])
check("the playground, started as sandbox/run.sh starts it, finished its first scan", (pg_state.get("last_run") or {}).get("note") == "ok" and pg_state.get("sandbox") is True, open(pg_log).read()[-300:] or pg_state.get("last_run"))
check("the playground still has its old recycle-bin file (planted 61 days ago) next to the recent one", pc("bin_old") == "BIN_OLD" and pc("bin_new") == "BIN_RECENT", (pc("bin_old"), pc("bin_new")))
check("the playground still has its Plex examples: an old unindexed film and a trailer past the day of grace, an hour-old episode within it, a folder Plex does not look in",
      pc("px_unindexed") == pc("px_trailer") == "NOT_IN_PLEX" and pc("px_fresh") == "LIBRARY_ONLY" and pc("px_outside") == "NOT_IN_PLEX_FOLDER", [pc(k) for k in ("px_unindexed", "px_trailer", "px_fresh", "px_outside")])
check("the playground shows every kind of row the fake disk and its fake clients plant", {"REAL_COPY", "LINKED_SEED", "DUPLICATE_COPY", "DUPLICATE_HEADER", "DOWNLOAD_UNMATCHED", "DOWNLOAD_OTHER_RELEASE", "LIBRARY_ONLY", "LIBRARY_TWIN", "BIN_OLD", "BIN_RECENT", "OTHER",
                                                                                         "NOT_IN_PLEX", "NOT_IN_PLEX_FOLDER", "SEEDING_ONLY", "DOWNLOADING", "AWAITING_IMPORT", "LEFTOVER", "ORPHAN"} <= set(pgc.values()), sorted(set(pgc.values())))
if pg.poll() is None: os.killpg(pg.pid, signal.SIGTERM); pg.wait(10)
bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
