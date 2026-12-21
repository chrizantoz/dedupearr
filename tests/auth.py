"""Sign-in: off without AUTH_USER/AUTH_PASSWORD; with them the page asks, except the container itself, TRUST_PROXY_AUTH's header,
and (LOCAL_NO_LOGIN=1) a browser on your own network talking to the port directly. Through any reverse proxy it always asks.
Run: python tests/auth.py   Exit 1 on failure."""
import os, re, sys, json, time, tempfile, socket, urllib.request, urllib.error, urllib.parse, atexit, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="dedupearr-auth-"); os.makedirs(os.path.join(TMP, "data"))
atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # the fake disk goes when the test ends, pass or fail (#36)
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=os.path.join(TMP, "data"), AUTH_USER="", AUTH_PASSWORD="", LOCAL_NO_LOGIN="", TRUST_PROXY_AUTH="0")
import dedupearr as d  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:200]}]"))
class Fake:
    def __init__(self, ip, headers=None): self.client_address = (ip, 1); self.headers = dict(headers or {})
auth = d.Handler._auth

check("no AUTH_USER/AUTH_PASSWORD: the page is open", auth(Fake("8.8.8.8")) == "")
d.AUTH_USER, d.AUTH_PASSWORD = "owner", "correct horse battery"
check("sign-in on: a public address is asked", auth(Fake("8.8.8.8")) is None)
check("sign-in on: the LAN is asked too while LOCAL_NO_LOGIN is off", auth(Fake("192.168.1.20")) is None)
check("sign-in on: the container itself (health checks, the page bot) gets in", auth(Fake("127.0.0.1")) == "local")
check("sign-in on: loopback through a proxy on the same host is asked", auth(Fake("127.0.0.1", {"X-Forwarded-For": "203.0.113.4"})) is None)
ck = "dedupearr_s=" + d.session_cookie()
check("a valid cookie names the user", auth(Fake("8.8.8.8", {"Cookie": ck})) == "owner")
check("a tampered cookie is refused", auth(Fake("8.8.8.8", {"Cookie": ck[:-3] + ("aaa" if not ck.endswith("aaa") else "bbb")})) is None)
check("an expired cookie is refused", auth(Fake("8.8.8.8", {"Cookie": "dedupearr_s=" + d.session_cookie(days=-1)})) is None)
d.AUTH_PASSWORD = "a new password 2"; check("changing AUTH_PASSWORD signs every browser out", auth(Fake("8.8.8.8", {"Cookie": ck})) is None); d.AUTH_PASSWORD = "correct horse battery"
check("the proxy header is ignored unless TRUST_PROXY_AUTH=1", auth(Fake("172.25.0.9", {"Remote-User": "alice", "X-Forwarded-For": "1.2.3.4"})) is None)
d.TRUST_PROXY_AUTH = True; check("TRUST_PROXY_AUTH=1: the proxy's Remote-User counts", auth(Fake("172.25.0.9", {"Remote-User": "alice", "X-Forwarded-For": "1.2.3.4"})) == "alice"); d.TRUST_PROXY_AUTH = False
d.LOCAL_NO_LOGIN_ENV = "1"
check("LOCAL_NO_LOGIN=1: a direct LAN browser gets in", auth(Fake("192.168.1.20")) == "lan")
check("LOCAL_NO_LOGIN=1: a tailnet address gets in", auth(Fake("100.101.5.7")) == "lan")
check("LOCAL_NO_LOGIN=1: an IPv6 ULA address gets in", auth(Fake("fd00::12")) == "lan")
check("LOCAL_NO_LOGIN=1: a public address is still asked", auth(Fake("8.8.8.8")) is None)
for h in ("X-Forwarded-For", "X-Real-IP", "CF-Connecting-IP", "Forwarded", "X-Forwarded-Host", "Tailscale-Funnel-Request"):
    check(f"LOCAL_NO_LOGIN=1: through a proxy ({h}) from a private address is still asked", auth(Fake("172.25.0.9", {h: "203.0.113.4"})) is None)
check("LOCAL_NO_LOGIN=1: a garbage address is not local", auth(Fake("not-an-ip")) is None)
check("the right password passes, a wrong one or a wrong user does not", d.check_password("owner", "correct horse battery") and not d.check_password("owner", "nope") and not d.check_password("eve", "correct horse battery"))
# 2026-12-16: a reverse proxy on the same machine that adds none of the proxy headers came in from 127.0.0.1 and counted as the container
# itself, past the sign-in. It still passes on what the browser said: the domain (Host) and the page it came from (Origin, Referer)
check("LOCAL_NO_LOGIN=1: loopback asking for a domain (a proxy on the same machine) is not your own network", auth(Fake("127.0.0.1", {"Host": "dedupearr.example.com"})) is None)
d.LOCAL_NO_LOGIN_ENV = ""
for hd, why in (({"Host": "dedupearr.example.com"}, "the domain in Host"), ({"Host": "127.0.0.1:3092", "Origin": "https://dedupearr.example.com"}, "a page at the domain (Origin)"),
                ({"Host": "127.0.0.1:3092", "Referer": "https://dedupearr.example.com/"}, "a page at the domain (Referer)"), ({"Host": "127.0.0.1:3092", "Origin": "null"}, "an Origin of null"),
                ({"X-Forwarded-For": ""}, "an empty proxy header"), ({"X-Forwarded-Port": "443"}, "X-Forwarded-Port"), ({"CDN-Loop": "cloudflare"}, "CDN-Loop")):
    check(f"sign-in on: loopback through a proxy on the same machine is asked ({why})", auth(Fake("127.0.0.1", hd)) is None)
check("sign-in on: the container asking for 127.0.0.1, localhost or [::1] still gets in", auth(Fake("127.0.0.1", {"Host": "127.0.0.1:3092", "Referer": "http://127.0.0.1:3092/"})) == "local"
      and auth(Fake("127.0.0.1", {"Host": "localhost:3092", "Origin": "http://localhost:3092"})) == "local" and auth(Fake("::1", {"Host": "[::1]:3092"})) == "local" and auth(Fake("::ffff:127.0.0.1", {"Host": "127.0.0.1"})) == "local")
check("loopback through such a proxy is not your own network either (settings, fixes, the first password)", not d.direct_local("127.0.0.1", {"Host": "dedupearr.example.com"}) and d.direct_local("127.0.0.1", {"Host": "127.0.0.1:3092"}) and d.direct_local("192.168.1.20", {"Host": "nas.lan:3092"}))
# 2026-12-16: a change had to be neither JSON nor from Dedupearr's own page; a text/plain POST from another site emptied the holding bin
fr = d.foreign_request; J = {"Content-Type": "application/json"}
check("a change that is not JSON is refused (text/plain, a form, no type at all)", all((fr(h_) or [0])[0] == 415 for h_ in ({"Content-Type": "text/plain"}, {"Content-Type": "application/x-www-form-urlencoded"}, {"Content-Type": "multipart/form-data; boundary=x"}, {})))
check("JSON passes, with a charset too, when no page is named (a script, a health check)", fr(J) is None and fr({"Content-Type": "Application/JSON; charset=utf-8"}) is None)
check("JSON from a page at the address the request came in on passes", fr({**J, "Host": "192.168.1.5:3092", "Origin": "http://192.168.1.5:3092"}) is None and fr({**J, "Host": "[fd00::12]:3092", "Referer": "http://[fd00::12]:3092/#files"}) is None
      and fr({**J, "Host": "dedupearr.example.com", "Origin": "https://dedupearr.example.com"}) is None and fr({**J, "Host": "dedupearr.example.com:443", "Origin": "https://dedupearr.example.com"}) is None)
for hd, why in (({"Host": "192.168.1.5:3092", "Origin": "https://evil.example"}, "another site"), ({"Host": "192.168.1.5:3092", "Origin": "http://192.168.1.5:8080"}, "another port of the same machine"),
                ({"Host": "192.168.1.5:3092", "Origin": "null"}, "Origin null"), ({"Host": "192.168.1.5:3092", "Referer": "https://evil.example/page"}, "a Referer of another site"),
                ({"Host": "192.168.1.5:3092", "Origin": "ftp://192.168.1.5:3092"}, "not a web address"), ({"Host": "192.168.1.5:3092", "Sec-Fetch-Site": "cross-site"}, "the browser says cross-site"),
                ({"Host": "dedupearr.example.com", "Origin": "https://other.example.com", "Sec-Fetch-Site": "same-site"}, "another site of the same domain")):
    check(f"JSON from a page elsewhere is refused in words ({why})", (fr({**J, **hd}) or [0])[0] == 403 and (fr({**J, **hd}) or ["", ""])[1].endswith("."), fr({**J, **hd}))
r_ = fr({**J, "Host": "127.0.0.1:3092", "Origin": "https://dedupearr.example.com"})
check("behind a proxy that rewrites Host the answer names the page's address and says what to set", r_ and re.search(r"page at https://dedupearr\.example\.com, not at", r_[1]) and "PUBLIC_URL" in r_[1], r_)
check("the address a proxy says it was asked for counts (X-Forwarded-Host, Forwarded: host=)", fr({**J, "Host": "127.0.0.1:3092", "X-Forwarded-Host": "dedupearr.example.com", "Origin": "https://dedupearr.example.com"}) is None
      and fr({**J, "Host": "127.0.0.1:3092", "Forwarded": 'for=203.0.113.4;host="dedupearr.example.com";proto=https', "Origin": "https://dedupearr.example.com"}) is None)
d.PUBLIC_URL = "https://dedupearr.example.com"; check("PUBLIC_URL counts as Dedupearr's own address", fr({**J, "Host": "127.0.0.1:3092", "Origin": "https://dedupearr.example.com"}) is None and (fr({**J, "Host": "127.0.0.1:3092", "Origin": "https://evil.example"}) or [0])[0] == 403); d.PUBLIC_URL = ""
check("the sign-in form and Sign out need no JSON, but still a page at Dedupearr's own address", fr({"Content-Type": "application/x-www-form-urlencoded", "Host": "h:3092", "Origin": "http://h:3092"}, need_json=False) is None and (fr({"Host": "h:3092", "Origin": "https://evil.example"}, need_json=False) or [0])[0] == 403)

# ---- over HTTP, as a browser behind a proxy (the header makes 127.0.0.1 count as the outside)
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close(); srv = d.serve(port, block=False); base = f"http://127.0.0.1:{port}"
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None
op = urllib.request.build_opener(NoRedirect)
def req(p, data=None, headers=None, json_body=None):
    h = {"X-Forwarded-For": "203.0.113.4", **(headers or {})}
    if json_body is not None: data = json.dumps(json_body).encode(); h["Content-Type"] = "application/json"
    try: r = op.open(urllib.request.Request(base + p, data=data, headers=h), timeout=10); return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e: return e.code, dict(e.headers), e.read()
st, h, b = req("/"); check("the page sends a stranger to the sign-in", st == 303 and h.get("Location") == "login", (st, h.get("Location")))
st, h, b = req("/api/state"); check("the API answers 401 to a stranger", st == 401 and b"sign in" in b, st)
st, h, b = req("/api/ignore", json_body={"path": "/x"}); check("a write from a stranger is refused", st == 401, st)
st, h, b = req("/health"); check("/health stays open for monitoring", st in (200, 503) and b"version" in b, st)
st, h, b = req("/login"); check("the sign-in page shows, with the tab icon", st == 200 and b'name="password"' in b and b'rel="icon"' in b, st)
st, h, b = req("/login", data=urllib.parse.urlencode({"user": "owner", "password": "wrong"}).encode()); check("a wrong password shows the page again with 401", st == 401 and b"Wrong user or password" in b, st)
st, h, b = req("/login", data=urllib.parse.urlencode({"user": "owner", "password": "correct horse battery"}).encode())
cookie = (h.get("Set-Cookie") or "").split(";")[0]; check("the right password sets an HttpOnly cookie and goes to the page", st == 303 and cookie.startswith("dedupearr_s=") and "HttpOnly" in h.get("Set-Cookie", ""), (st, h.get("Set-Cookie")))
st, h, b = req("/api/state", headers={"Cookie": cookie}); j = json.loads(b) if st == 200 else {}
check("with the cookie the page loads and knows sign-in is on", st == 200 and j.get("auth", {}).get("enabled") is True and j["auth"]["via"] == "" and j["auth"]["source"] == "env" and "router" in j["auth"]["warning"], (st, j.get("auth")))
st, h, b = req("/logout", headers={"Cookie": cookie}); check("Sign out clears the cookie", st == 303 and "Max-Age=0" in h.get("Set-Cookie", ""), h.get("Set-Cookie"))
# ---- #39 (2026-11-24): with sign-in on, Auditarr's morning call to /api/digest got 401 and the phone message lost Dedupearr's lines. DIGEST_KEY opens that one address to the key
st, h, b = req("/api/digest"); check("sign-in on, no key set: the summary is refused to a stranger", st == 401, st)
st, h, b = req("/api/digest", headers={"X-Digest-Key": ""}); check("no key set: an empty key header opens nothing", st == 401, st)
d.DIGEST_KEY = "k" * 32
st, h, b = req("/api/digest", headers={"X-Digest-Key": "k" * 32}); check("DIGEST_KEY: the right key reads the summary through sign-in", st == 200 and "lines" in json.loads(b), (st, b[:80]))
st, h, b = req("/api/digest", headers={"X-Digest-Key": "k" * 31 + "x"}); check("DIGEST_KEY: a wrong key is refused", st == 401, st)
st, h, b = req("/api/digest"); check("DIGEST_KEY: no key header is refused", st == 401, st)
for p_ in ("/api/state", "/api/about", "/api/settings", "/api/actions", "/"):
    st, h, b = req(p_, headers={"X-Digest-Key": "k" * 32}); check(f"DIGEST_KEY: the key opens nothing else ({p_})", st in (401, 303), st)
st, h, b = req("/api/ignore", json_body={"path": "/x"}, headers={"X-Digest-Key": "k" * 32}); check("DIGEST_KEY: the key cannot write", st == 401, st)
d.DIGEST_KEY = "short"; st, h, b = req("/api/digest", headers={"X-Digest-Key": "short"}); check("a key under 16 characters counts as not set", st == 401, st)
d.DIGEST_KEY = ""
# ---- the page account (About tab): no env account, the password is set from the page
d.AUTH_USER, d.AUTH_PASSWORD = "", ""
def lan(p, body, headers=None):   # a direct request from 127.0.0.1 with no proxy header = your own network
    try: r = op.open(urllib.request.Request(base + p, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **(headers or {})}), timeout=10); return r.status, dict(r.headers), json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, dict(e.headers), json.loads(e.read() or b"{}")
st, h, b = req("/api/state"); check("no account: the page is open", st == 200 and json.loads(b)["auth"]["enabled"] is False, st)
st, h, j = lan("/api/setpassword", {"user": "boss", "password": "pa ss word 1"}, {"X-Forwarded-For": "203.0.113.4"})
check("no account: the first password cannot be set through the internet", st == 403 and "own network" in j["error"] and d.account() is None, (st, j))
st, h, j = lan("/api/setpassword", {"user": "boss", "password": "short"}); check("a short password is refused", st == 400 and "8" in j["error"], j)
st, h, j = lan("/api/setpassword", {"user": "boss", "password": "pa ss word 1"})
pc = (h.get("Set-Cookie") or "").split(";")[0]; check("from your own network the first password turns sign-in on and keeps this browser signed in", st == 200 and d.account()["source"] == "page" and pc.startswith("dedupearr_s="), (st, j))
check("the password is stored hashed, never in clear", "pa ss word 1" not in open(os.path.join(os.environ["CONFIG_DIR"], "dedupearr.db"), "rb").read().decode("latin1") if os.path.exists(os.path.join(os.environ["CONFIG_DIR"], "dedupearr.db")) else True)
check("the page account signs in", d.check_password("boss", "pa ss word 1") and not d.check_password("boss", "nope"))
st, h, b = req("/api/state", headers={"Cookie": pc}); check("the cookie from setting it works through the domain too", st == 200, st)
st, h, b = req("/api/state"); check("through the domain without the cookie it asks", st == 401, st)
st, h, j = lan("/api/setpassword", {"user": "boss", "password": "another pass 2", "current": "wrong"}, {"Cookie": pc}); check("changing it needs the current password", st == 403, (st, j))
st, h, j = lan("/api/setpassword", {"user": "boss", "password": "another pass 2", "current": "pa ss word 1"}, {"Cookie": pc}); check("with the current password it changes", st == 200 and d.check_password("boss", "another pass 2"), (st, j))
st, h, b = req("/api/state", headers={"Cookie": pc}); check("the new password signs out the old cookie", st == 401, st)
st, h, j = lan("/api/local_login", {"on": True}); check("the home-network box can be ticked from the page", st == 200 and d.local_no_login(), (st, j))
st, h, b = req("/api/state"); check("ticked: the domain still asks", st == 401, st)
check("ticked: a LAN browser gets in", auth(Fake("192.168.1.20")) == "lan")
d.LOCAL_NO_LOGIN_ENV = "0"; st, h, j = lan("/api/local_login", {"on": False}, {"Cookie": "dedupearr_s=" + d.session_cookie()}); check("LOCAL_NO_LOGIN on the container wins over the page", st == 409 and not d.local_no_login(), (st, j)); d.LOCAL_NO_LOGIN_ENV = ""
d.AUTH_USER, d.AUTH_PASSWORD = "envuser", "env password 9"
check("AUTH_USER/AUTH_PASSWORD on the container replace the page password (the way back in)", d.check_password("envuser", "env password 9") and not d.check_password("boss", "another pass 2"))
st, h, j = lan("/api/setpassword", {"password": "x" * 9, "current": "env password 9"}, {"Cookie": "dedupearr_s=" + d.session_cookie()}); check("the page cannot change a container-set password", st == 409, (st, j))
d.AUTH_USER, d.AUTH_PASSWORD = "", ""
st, h, j = lan("/api/setpassword", {"off": True, "current": "another pass 2"}, {"Cookie": "dedupearr_s=" + d.session_cookie()}); check("Turn sign-in off (with the current password) opens the page again", st == 200 and d.account() is None, (st, j))
# ---- 2026-12-16, over HTTP: without an account fixes, 'Move all', 'Delete all now' and Put back were open through a proxy (the settings were
# not), and a page on another site could empty the holding bin through a browser at home with a text/plain POST of {"sure": true}
def send(p, body=None, headers=None, raw=None, method="POST"):   # exactly what is given, nothing added (urllib itself adds Host, and a form type to a body without one)
    data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
    try: r = op.open(urllib.request.Request(base + p, data=data, headers=headers or {}, method=method), timeout=10); st_, h_, b_ = r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e: st_, h_, b_ = e.code, dict(e.headers), e.read()
    try: return st_, h_, json.loads(b_)
    except ValueError: return st_, h_, b_.decode("utf-8", "replace")
def plant(name):   # a file waiting in the holding bin, the way a fix leaves it -> (its id, where it waits, its old place)
    orig = os.path.join(TMP, "data", "torrents", name); dest = d.hold_target(orig, time.time()); os.makedirs(os.path.dirname(dest), exist_ok=True); open(dest, "wb").write(b"x" * 1000); st_ = os.lstat(dest); c = d.db()
    try: hid = c.execute("INSERT INTO held(orig,held,size,dev,ino,at,kind,why) VALUES(?,?,?,?,?,?,?,?)", (orig, dest, st_.st_size, st_.st_dev, st_.st_ino, time.time(), "bin", "ORPHAN: planted by the test")).lastrowid; c.commit()
    finally: c.close()
    return hid, dest, orig
PAGE = {**J, "Origin": base}   # what the page itself sends: JSON, from the address the request comes in on
lnl0 = d.local_no_login()   # ticked earlier from the page
hid, dest, orig = plant("Planted.Show.S01E01.mkv")
st, h, j = send("/api/purge", raw=b'{"sure":true}', headers={"Content-Type": "text/plain", "Origin": "https://evil.example"})
check("no account: a text/plain POST of sure=true from another site to Delete all now is refused, and the file stays in the holding bin", st == 415 and os.path.exists(dest) and "own page" in j["error"], (st, j))
st, h, j = send("/api/purge", raw=b'{"sure":true}', headers={"Content-Type": "text/plain"}); check("text/plain is refused without an Origin too", st == 415 and os.path.exists(dest), (st, j))
st, h, j = send("/api/purge", raw=b"sure=true"); check("a plain form post (what a page elsewhere can send) is refused", st == 415 and os.path.exists(dest), (st, j))
for hd, why in (({"Origin": "https://evil.example"}, "another site"), ({"Origin": "http://127.0.0.1:1"}, "another port of this machine"), ({"Origin": "null"}, "Origin null"),
                ({"Referer": "https://evil.example/page"}, "a Referer of another site"), ({"Sec-Fetch-Site": "cross-site"}, "the browser says cross-site")):
    st, h, j = send("/api/purge", {"sure": True}, {**J, **hd}); check(f"no account: JSON to Delete all now from a page elsewhere is refused in words ({why})", st == 403 and os.path.exists(dest) and j["error"].endswith("."), (st, j))
for p_, body_, what in (("/api/purge", {"sure": True}, "holding bin can only be emptied"), ("/api/fix", {"path": orig}, "Fixes can only be run"), ("/api/fix_all", {"paths": [orig]}, "Fixes can only be run"),
                        ("/api/restore", {"id": hid}, "put back"), ("/api/ignore", {"path": orig}, "hidden"), ("/api/skip", {"folder": os.path.join(TMP, "data", "kids")}, "skipped"), ("/api/scan", {}, "scan"), ("/api/local_login", {"on": True}, "setting")):
    st, h, j = send(p_, body_, {**J, "X-Forwarded-For": "203.0.113.4"})
    check(f"no account: {p_} through a reverse proxy is refused like the settings, in words", st == 403 and "own network" in j["error"] and "Protect the page" in j["error"] and what in j["error"], (st, j))
    st, h, j = send(p_, body_, {**J, "Host": "dedupearr.example.com", "Origin": "https://dedupearr.example.com"})
    check(f"no account: {p_} through a proxy on the same machine that adds no header (127.0.0.1, the domain in Host) is refused too", st == 403 and "own network" in j["error"], (st, j))
st, h, j = send("/api/settings", {"set": {"RECYCLE_DAYS": "7"}}, {**J, "Host": "dedupearr.example.com"}); check("... and so are the settings", st == 403 and d.RECYCLE_DAYS == 30, (st, j))
check("nothing above moved, deleted, hid or switched anything", os.path.exists(dest) and not os.path.exists(orig) and d.local_no_login() == lnl0 and not d.SCANNING["on"] and d.SKIP_DIRS == [])
c_ = d.db(); check("... and nothing was hidden", not c_.execute("SELECT 1 FROM ignored").fetchone()); c_.close()
st, h, j = send("/api/restore", {"id": hid}, PAGE); check("no account: Put back from the page at home works", st == 200 and os.path.exists(orig) and not os.path.exists(dest), (st, j))
hid2, dest2, _ = plant("Planted.Show.S01E02.mkv")
st, h, j = send("/api/purge", {"sure": True, "ids": [hid2]}, PAGE); check("no account: Delete all now from the page at home works (JSON, from the address it came in on)", st == 200 and j.get("done") == 1 and not os.path.exists(dest2), (st, j))
st, h, j = send("/api/fix", {"path": "/nowhere.mkv"}, PAGE); check("no account: a fix from the page at home gets past the gate (and is answered about the file)", st == 404 and "not in the last scan" in j["error"], (st, j))
st, h, j = send("/api/fix_all", {"paths": ["/nowhere.mkv"]}, PAGE); check("no account: 'Move all' from the page at home gets past the gate (and is answered about the fix mode)", st == 403 and "switched on" in j["error"], (st, j))
st, h, j = send("/api/purge", {"sure": True, "ids": []}, {"Content-Type": "application/json; charset=utf-8"}); check("a script at home that sends JSON and names no page still works", st == 200 and "already empty" in j["note"], (st, j))
st, h, j = send("/api/ignore", raw=b'["/x"]', headers=J); check("a JSON list instead of an object is refused in words, not a crash", st == 400 and "could not read" in j["error"], (st, j))
st, h, j = send("/api/ignore", raw=b'{"path": ', headers=J); check("broken JSON is refused in words", st == 400 and "could not read" in j["error"], (st, j))
st, h, j = send("/api/ignore", raw=b"{}", headers={**J, "Content-Length": str(64 * 1024 * 1024)}); check("a body larger than anything the page sends is refused without waiting for it", st == 400, (st, j))
# with sign-in on: signed in through a domain, TRUST_PROXY_AUTH, the sign-in form and Sign out
d.AUTH_USER, d.AUTH_PASSWORD = "owner", "correct horse battery"; ck = "dedupearr_s=" + d.session_cookie(); DOM = {**J, "X-Forwarded-For": "203.0.113.4", "Origin": "https://dedupearr.example.com"}
st, h, j = send("/api/purge", {"sure": True}, {**DOM, "Host": "dedupearr.example.com"}); check("sign-in on: a change through the domain without the cookie is asked to sign in", st == 401, (st, j))
st, h, j = send("/api/purge", {"sure": True, "ids": []}, {**DOM, "Host": "dedupearr.example.com", "Cookie": ck}); check("sign-in on: signed in through the domain, a change goes through", st == 200, (st, j))
st, h, j = send("/api/purge", {"sure": True}, {**DOM, "Cookie": ck}); check("signed in, through a proxy that rewrites Host: refused, and the answer says what to set", st == 403 and "PUBLIC_URL" in j["error"] and re.search(r"page at https://dedupearr\.example\.com, not at", j["error"]), (st, j))
st, h, j = send("/api/purge", {"sure": True, "ids": []}, {**DOM, "Cookie": ck, "X-Forwarded-Host": "dedupearr.example.com"}); check("... unless the proxy says the address it was asked for", st == 200, (st, j))
d.PUBLIC_URL = "https://dedupearr.example.com"; st, h, j = send("/api/purge", {"sure": True, "ids": []}, {**DOM, "Cookie": ck}); d.PUBLIC_URL = ""; check("... or PUBLIC_URL names it", st == 200, (st, j))
st, h, j = send("/api/state", None, {"Host": "dedupearr.example.com"}, method="GET"); check("sign-in on: through a proxy on the same machine that adds no header, the API asks for a sign-in", st == 401, (st, j))
st, h, j = send("/api/state", None, {"Host": "127.0.0.1", "Referer": "https://dedupearr.example.com/"}, method="GET"); check("... also when that proxy rewrites Host (the page's address gives it away)", st == 401, (st, j))
st, h, j = send("/api/state", None, None, method="GET"); check("sign-in on: the container itself still gets in", st == 200 and j["auth"]["via"] == "local", st)
d.TRUST_PROXY_AUTH = True; st, h, j = send("/api/purge", {"sure": True, "ids": []}, {**DOM, "Host": "dedupearr.example.com", "Remote-User": "alice"}); d.TRUST_PROXY_AUTH = False
check("sign-in on, TRUST_PROXY_AUTH=1: the proxy's Remote-User may change things, as it may change the settings", st == 200, (st, j))
d.AUTH_USER, d.AUTH_PASSWORD = "", ""; d.TRUST_PROXY_AUTH = True
st, h, j = send("/api/purge", {"sure": True}, {**DOM, "Host": "dedupearr.example.com", "Remote-User": "alice"}); st2, h2, j2 = send("/api/settings", {"set": {"RECYCLE_DAYS": "7"}}, {**DOM, "Host": "dedupearr.example.com", "Remote-User": "alice"})
d.TRUST_PROXY_AUTH = False; check("no account, TRUST_PROXY_AUTH=1: through the domain the holding bin is refused exactly like the settings", st == st2 == 403 and "own network" in j["error"] and "own network" in j2["error"], (st, st2))
d.AUTH_USER, d.AUTH_PASSWORD = "owner", "correct horse battery"
form = urllib.parse.urlencode({"user": "owner", "password": "correct horse battery"}).encode()
st, h, b = send("/login", raw=form, headers={"Origin": "https://evil.example"}); check("the sign-in form posted from another site is refused, the reason is on the page and no cookie is set", st == 403 and re.search(r"page at https://evil\.example, not at", b) and "refused" in b and 'name="password"' in b and "Set-Cookie" not in h, st)
st, h, b = send("/login", raw=form, headers={"Origin": base}); check("the sign-in form posted from the sign-in page still signs in", st == 303 and h.get("Set-Cookie", "").startswith("dedupearr_s="), st)
st, h, b = send("/logout", None, {"Cookie": ck, "Referer": "https://evil.example/", "Sec-Fetch-Site": "cross-site"}, method="GET")
check("a link on another site cannot sign you out (back to the page, the cookie stays)", st == 303 and h.get("Location") == "./" and "Set-Cookie" not in h, (st, h.get("Location")))
st, h, b = send("/logout", None, {"Cookie": ck, "Referer": base + "/", "Sec-Fetch-Site": "same-origin"}, method="GET"); check("Sign out on the page itself still signs out", st == 303 and "Max-Age=0" in h.get("Set-Cookie", ""), (st, h.get("Location")))
d.AUTH_USER, d.AUTH_PASSWORD = "", ""
ui = open(os.path.join(ROOT, "ui.html")).read(); check("the page has its icon in the tab", 'rel="icon" type="image/png" href="data:image/png;base64,' in ui)
# CodeQL #11/#12 (2026-11-12): the container-settings password was compared through a plain SHA-256; it is now slow-hashed like a page-set one
import hashlib as _hl  # noqa: E402
d.AUTH_USER, d.AUTH_PASSWORD = "owner", "correct horse battery"
fp_ = d.account()["fp"]; check("the container-settings password is never kept as a quick SHA-256", fp_ != _hl.sha256(b"correct horse battery").hexdigest() and fp_ == d._pbkdf("correct horse battery", "dedupearr-env:owner"))
check("it still signs in with the right password and refuses a wrong one", d.check_password("owner", "correct horse battery") and not d.check_password("owner", "correct horse batterY"))
d.AUTH_USER, d.AUTH_PASSWORD = "", ""
srv.shutdown(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
