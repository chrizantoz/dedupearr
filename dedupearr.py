#!/usr/bin/env python3
"""Dedupearr: the truth about your storage.

For every video file under your media and download folders it says what the file IS - the real copy, a hardlink that costs
nothing, a second copy that wastes space, a download nothing in the library matches, or an old recycle-bin entry - and shows
the evidence (inode, link count, size, checksum) in one plain sentence.

Phase 1: scan and tell. Phase 2: ask the download clients (Deluge, NZBGet, qBittorrent, rTorrent, Transmission, SABnzbd) and the arrs' import history, so a
download becomes "leftover", "orphan", "seeding only", with the client's seeding state and whether your seeding rule lets it go now.
Phase 3 (PHASE below, shown on About): fixes behind a dry run, a holding bin and a 14-day undo. A file changes only when someone presses a fix
button on this app's page (or sends the same request to /api/fix) with FIX_MODE=on. The scan only reads, apart from deleting held files whose HOLD_DAYS are over and settling a move a restart cut short.

Verdict codes (never shown raw; see LABEL and sentence()):
  REAL_COPY          library file and download file are one file with two names (hardlink)       wasted 0
  LIBRARY_ONLY       one copy, in the library                                                     wasted 0
  LIBRARY_TWIN       two names inside the library share one file                                  wasted 0
  LINKED_SEED        the download-folder name of a REAL_COPY                                      wasted 0 (hidden under its library row)
  DUPLICATE_COPY     library file and download file are two files with identical content          wasted size
  DUPLICATE_HEADER   same, except the first megabyte: a header edited in place on one copy (tag)   wasted size
  LOOKALIKE          same size as a library file, different content                               wasted 0
  DOWNLOAD_UNMATCHED no library file matches this download (phase 2 decides what it is)           wasted size, "to decide"
  DOWNLOAD_OTHER_RELEASE  same, but the library holds a different release of the same title (a leftover from an upgrade, most likely)
  LEFTOVER           an arr imported this download and the library has since replaced or rewritten that file  wasted size
  ORPHAN             no client knows the file and no arr imported it                                wasted size
  SEEDING_ONLY       a client seeds it and no arr ever imported it (software, extras, kept torrents) wasted 0
  EXTRA              P1.12: an extra (opening or ending without credits, trailer, sample), a disc image or software in a download folder, with
                     nothing to say otherwise: not library material, so a quiet verdict instead of "to decide"   wasted 0
  DOWNLOADING        a client is still downloading it                                              wasted 0
  AWAITING_IMPORT    finished, and an arr has it in its queue waiting to import (or blocked)        wasted 0
Phase 3: /api/fix shows the plan for a row (relink, remove through the client, holding bin, empty an old bin). FIX_MODE=dryrun by default:
nothing is touched. With FIX_MODE=on the fixes in LIVE_KINDS run (all four today); /api/restore puts a held file back for HOLD_DAYS.
  BIN_OLD            in a recycle bin longer than RECYCLE_DAYS (counted from when it got there)    wasted size
  BIN_RECENT         in a recycle bin, within the rule                                            wasted 0
  OTHER              in a folder that is neither library, downloads nor recycle bin               wasted 0
P2.5, only with Plex connected (PLEX_URL) and only after a complete read of it:
  NOT_IN_PLEX_FOLDER a library file in no folder of any Plex library: Plex never looks there      wasted 0, needs you
  NOT_IN_PLEX        a library file inside a Plex library folder that Plex has not indexed,
                     and older than a day (Plex may not have scanned a newer one yet)             wasted 0, a quiet note
#38, folders the scan skips (SKIP_DIRS: a folder kept out of Plex on purpose, never walked, never judged, never fixed):
  SKIPPED_LINK       a download tied to a skipped folder: it has a name the scan cannot see while a skipped folder on the
                     same disk may hold it, or an arr imported it into a skipped folder. Never waste, never fixed  wasted 0
"""
import os, re, sys, json, time, shutil, sqlite3, hashlib, threading, datetime, argparse, traceback, base64, urllib.request, urllib.parse, http.cookiejar
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

APP = "Dedupearr"; TAGLINE = "the truth about your storage"; PHASE = 3   # of 4; README's "Phase N of 4" and docs/RELEASING.md follow it (tests/docs.py)
VERSION = os.environ.get("APP_VERSION", "dev"); REVISION = os.environ.get("APP_REVISION", "")
CONFIG_DIR = os.environ.get("CONFIG_DIR", "/config"); os.makedirs(CONFIG_DIR, exist_ok=True)
DB_PATH = os.path.join(CONFIG_DIR, "dedupearr.db")
HTTP_PORT = int(os.environ.get("PORT", "3092"))
def _list(name, default): return [p.strip().rstrip("/") for p in os.environ.get(name, default).split(",") if p.strip()]
SCAN_ROOTS = _list("SCAN_ROOTS", "/data")
LIBRARY_DIRS = _list("LIBRARY_DIRS", ""); DOWNLOAD_DIRS = _list("DOWNLOAD_DIRS", ""); RECYCLE_DIRS = _list("RECYCLE_DIRS", "")
LIBRARY_HINTS = [h.lower() for h in _list("LIBRARY_HINTS", "media,library,movies,movie,films,tv,shows,series,anime,plex,jellyfin")]
DOWNLOAD_HINTS = [h.lower() for h in _list("DOWNLOAD_HINTS", "torrents,torrent,downloads,download,complete,completed,incomplete,intermediate,seeding,seeds,usenet,nzb,nzbget,sabnzbd,qbittorrent,deluge")]
RECYCLE_HINTS = [h.lower() for h in _list("RECYCLE_HINTS", ".recycle,.trash,recycle,trash,.recyclebin,#recycle,@recycle,.trash-1000")]
# #38: folders the scan leaves alone (SKIP_DIRS), such as a folder kept out of Plex on purpose. Plain sentences, pinned in tests/skip_folders.py.
SAY_SKIP_FULL_PATH = "Write each folder as a full path that starts with /, for example /data/media/home-videos."
SAY_SKIP_NO_UP = "A folder may not contain .. (one level up); write the full path to it instead."
SAY_SKIP_NOT_ALL = "Skipping / would leave nothing to scan."
SAY_SKIP_OUTSIDE = "This folder is not inside any folder Dedupearr scans, so the scan never looks there anyway."
SAY_SKIP_WHOLE_ROOT = "This folder holds the whole scanned folder {root}, so nothing in it is scanned."
SAY_SKIP_MISSING = "There is no folder at this path (capitals count), so it skips nothing."
SAY_SKIP_ADDED = "Skipped {folder}: {rows} left the list. The scan no longer looks inside it, and nothing in it is ever fixed."
SAY_SKIP_REMOVED = "Scanning {folder} again: {rows} came back. The next scan looks at everything in it again."
SAY_SKIP_ALREADY = "Already skipped: {folder}. Nothing changed."
SAY_SKIP_INSIDE = "Already skipped, because it is inside {parent}. Nothing changed."
SAY_SKIP_NOT_LISTED = "Not on the skip list: {folder}. Nothing changed."
SAY_SKIP_LOCKED = "The folders to skip are set on the container, so they are changed there, not here."
SAY_SKIP_BUSY = "A scan or a long fix is running; try again when it is done, so the list and the rows stay in step."
SAY_SKIP_FIX = "That file is in a folder you skipped, so nothing was changed. Take the folder off the skip list and the next scan judges it again."
SAY_SKIP_FIX_TWIN = "The library file it would be linked to is in a folder you skipped, so nothing was changed. Take the folder off the skip list and the next scan judges both again."
SAY_SKIP_TORRENT = "Its torrent also holds files in a folder you skipped, so the torrent is left alone and nothing was changed. Remove the torrent in its client yourself if you mean to (keep its files)."
SAY_SKIP_TORRENT_ROW = "Its torrent also holds files in a folder you skipped, so Dedupearr leaves the torrent alone. Remove it in its client yourself if you mean to (keep its files)."
SAY_SKIP_HIDDEN = "This file has another name the last scan did not see, and a folder you skipped is on the same disk, so moving it may free nothing; nothing was changed. Scan again and look at the row once more."
SKIP_TIED_EV = {"torrent": "its torrent also holds files in a folder the scan skips, so the torrent is left alone", "link": "it may have another name in a folder the scan skips", "import": "it was imported into a folder the scan skips"}
SKIP_OFFER = {"NOT_IN_PLEX_FOLDER", "OTHER"}   # the rows a "Skip this folder" button is offered on: about a whole folder, not one file
def split_dirs(value):
    """'/a/Home,/b/Love, Death & Robots' -> ['/a/Home', '/b/Love, Death & Robots']: a comma starts a new folder only where a / follows it
    (every folder is a full path), so a comma inside a folder name stays where it is."""
    return [p.strip() for p in re.split(r",\s*(?=/)", str(value or "")) if p.strip()]
def norm_skip(p):
    """One folder of SKIP_DIRS, checked and tidied: a full path, no '..', no doubled, '.' or trailing slash. Raises ValueError in plain words."""
    p = str(p or "").strip()
    if not p.startswith("/"): raise ValueError(SAY_SKIP_FULL_PATH)
    if ".." in p.split("/"): raise ValueError(SAY_SKIP_NO_UP)
    p = "/" + os.path.normpath(p).lstrip("/")   # '/a//b/./c/' -> '/a/b/c'
    if p == "/": raise ValueError(SAY_SKIP_NOT_ALL)
    return p
def parse_skip(value):
    """-> (folders, problems): every valid folder once, in the order given, and '<entry>: <why>' for each entry that had to be left out."""
    out, bad = [], []
    for p in split_dirs(value):
        try: n = norm_skip(p)
        except ValueError as e: bad.append(f"{p}: {e}"); continue
        if n not in out: out.append(n)
    return out, bad
def inside(path, folder):
    """Is `path` the folder itself or anything below it? On a folder boundary (#34: /downloads is not /downloads2), as text: capitals count."""
    folder = folder.rstrip("/") or "/"
    return path == folder or path.startswith(folder if folder == "/" else folder + "/")
SKIP_DIRS = parse_skip(os.environ.get("SKIP_DIRS", ""))[0]   # refresh_globals() keeps it in step with the Settings tab
def skipped_folder(path, folders=None):
    """The skipped folder that holds this path, or '' when none does."""
    p = os.path.normpath(path) if path else ""
    return next((f for f in (SKIP_DIRS if folders is None else folders) if p and inside(p, f)), "")
def holds_skipped(key):
    """A download client's path (a torrent's file, or a usenet job's folder ending in /) inside a skipped folder, or a job folder that holds one."""
    p = key.rstrip("/")
    return bool(skipped_folder(p)) or (key.endswith("/") and any(inside(f, p) for f in SKIP_DIRS))
RECYCLE_DAYS = int(os.environ.get("RECYCLE_DAYS", "30"))
MIN_SIZE_MB = int(os.environ.get("MIN_SIZE_MB", "50"))
HASH_BUDGET_MB = int(os.environ.get("HASH_BUDGET_MB", "20000"))   # full checksums per scan; beyond it duplicates are called "very likely" from the samples
SCAN_TIME = os.environ.get("SCAN_TIME", "04:30")
SANDBOX = os.environ.get("SANDBOX", "0") == "1"   # the public demo: a fake disk, anyone may click, resets on the hour; writes are rate-limited per visitor
SANDBOX_RATE = int(os.environ.get("SANDBOX_RATE", "60"))
SANDBOX_NOTE = "This is the public demo on a fake disk: every button works and it resets on the hour. Install Dedupearr to point it at your own library."
_RATE = {}
def sandbox_rate_ok(ip, limit=None):
    """At most `limit` writes per visitor per minute on the public demo."""
    limit = limit or SANDBOX_RATE; minute = int(time.time() // 60); key = (ip, minute)
    for k in [k for k in _RATE if k[1] < minute - 1]: _RATE.pop(k, None)
    _RATE[key] = _RATE.get(key, 0) + 1; return _RATE[key] <= limit
def _env(k, d=""): return os.environ.get(k, d).strip()
ARRS = {a: {"url": _env(f"{a.upper()}_URL").rstrip("/"), "key": _env(f"{a.upper()}_APIKEY")} for a in ("sonarr", "radarr", "whisparr", "sportarr", "lidarr")}   # every Sonarr/Radarr-shaped app with a v3 history
CLIENTS = {"Deluge": {"url": _env("DELUGE_URL").rstrip("/"), "password": _env("DELUGE_PASSWORD")},
           "NZBGet": {"url": _env("NZBGET_URL").rstrip("/"), "user": _env("NZBGET_USER"), "password": _env("NZBGET_PASSWORD")},
           "qBittorrent": {"url": _env("QBIT_URL").rstrip("/"), "user": _env("QBIT_USER"), "password": _env("QBIT_PASSWORD")},
           "rTorrent": {"url": _env("RTORRENT_URL").rstrip("/"), "user": _env("RTORRENT_USER"), "password": _env("RTORRENT_PASSWORD")},   # P2.3: the XML-RPC address, e.g. http://host:8000/RPC2
           "Transmission": {"url": _env("TRANSMISSION_URL").rstrip("/"), "user": _env("TRANSMISSION_USER"), "password": _env("TRANSMISSION_PASSWORD")},   # http://host:9091 (or the full .../transmission/rpc)
           "SABnzbd": {"url": _env("SABNZBD_URL").rstrip("/"), "key": _env("SABNZBD_APIKEY")}}
USENET = {"NZBGet", "SABnzbd"}   # usenet does not seed: a finished job holds nothing
def ckind(h):
    """The kind of client a torrent or usenet job is in ('qBittorrent'). D5: 'client' is the name it is shown by, which carries the address when
    there are two of a kind; a row written before D5 has only 'client', and there it is the kind."""
    return str((h or {}).get("kind") or (h or {}).get("client") or "")
def is_usenet(ci): return bool(ci) and (ckind(ci) in USENET or ci.get("usenet") is True)
CLIENT_SOURCE = {n: "container" for n, c in CLIENTS.items() if c["url"]}   # where each address came from: container | page | the arr that listed it (P2.0)
DISCOVERED = []   # P2.0: what the arrs' Download Clients pages list, for About and the Setup page
SEED_MIN_RATIO = float(_env("SEED_MIN_RATIO", "1.0") or 1.0); SEED_MIN_DAYS = float(_env("SEED_MIN_DAYS", "14") or 14)
SEED_RULE = _env("SEED_RULE", "auto").lower()   # "auto" (default): private torrents need ratio AND days, public ones either; "both" / "either" for every torrent
CLIENT_PATH_MAP = [tuple(x.split("=", 1)) for x in _env("CLIENT_PATH_MAP").split(",") if "=" in x]   # clientpath=ourpath when a client sees the files under another path
AUDITARR_URL = _env("AUDITARR_URL").rstrip("/")   # P2.4: Auditarr's address; Dedupearr reads which files Auditarr changed and where its trash is
AUDITARR_PATH_MAP = [tuple(x.split("=", 1)) for x in _env("AUDITARR_PATH_MAP").split(",") if "=" in x]   # auditarrpath=ourpath when Auditarr sees the files under another path
AUDITARR_TRASH_NAMES = {".media-audit-trash", ".auditarr-trash"}   # Auditarr's trash folder by name, for when no address is set
AUDITARR_STATUS = {}   # {"ok": bool, "n": int, "note": str} after a scan asked; shown on About
PLEX_URL = _env("PLEX_URL").rstrip("/"); PLEX_TOKEN = _env("PLEX_TOKEN")   # P2.5: Plex's address and token; Dedupearr reads which library files Plex has indexed. The token only ever travels in a header
PLEX_PATH_MAP = [tuple(x.split("=", 1)) for x in _env("PLEX_PATH_MAP").split(",") if "=" in x]   # plexpath=ourpath when Plex sees the files under another path
PLEX_STATUS = {}   # {"ok": bool, "n": int, "libraries": int, "note": str} after a scan asked; shown on About
PLEX_GRACE_H = 24   # a library file that got to its place less than this ago is never called unindexed: Plex may simply not have scanned yet
PLEX_PAGE = 1000; PLEX_MAX_PAGES = 500   # items per request, and the most requests for one library; a library that does not end by then counts as not read
PLEX_CODES = ("NOT_IN_PLEX_FOLDER", "NOT_IN_PLEX")
CLIENT_STATUS = {}   # the name a client is shown by ("Deluge", or "qBittorrent (host:8080)" when there are two) -> {"ok", "n", "note", "kind", "cid"}; shown on About

def map_path(p, pairs):
    """theirpath=ourpath, on a folder boundary: /downloads never rewrites /downloads2 (#34)."""
    for a, b in pairs:
        a = a.rstrip("/")
        if p == a or p.startswith(a + "/"): return b.rstrip("/") + p[len(a):]
    return p
def map_client_path(p): return map_path(p, CLIENT_PATH_MAP)

# D5: a client is its kind AND its address. Two qBittorrents (or two Deluges) are two clients, each asked and each heard from on its own; one client
# found twice (set here and listed by an arr, or listed by two arrs) at the same address is one client.
def _client_addr(kind, url):
    """One client's address however it was written -> (scheme, host, port, path): lower-case scheme and host, the default port filled in, no
    trailing slash, Transmission's RPC path as its reader builds it. Never a user or password."""
    u = urllib.parse.urlsplit(str(url or "").strip()); scheme = (u.scheme or "http").lower(); host = (u.hostname or "").lower()
    try: port = u.port
    except ValueError: port = None
    path = u.path.rstrip("/")
    if kind == "Transmission" and not path.endswith("/rpc"): path += "/rpc" if path.endswith("/transmission") else "/transmission/rpc"
    return scheme, host, port or (443 if scheme == "https" else 80), path
def _host_port(h, p): return f"{'[' + h + ']' if ':' in h else h}:{p}"
def client_id(kind, url):
    """A client's identity: its kind and its address ('qBittorrent@http://host:8080')."""
    s, h, p, path = _client_addr(kind, url); return f"{kind}@{s}://{_host_port(h, p)}{path}"
def _where(kind, url, with_path=False):
    """The address in a client's name: host and port, and the path when two clients share host and port (a path every client of that kind has is left out)."""
    _, h, p, path = _client_addr(kind, url); dflt = {"rTorrent": "/RPC2", "Transmission": "/transmission/rpc"}.get(kind, "")
    return _host_port(h, p) + ((path[:-len(dflt)] if dflt and path.endswith(dflt) else path) if with_path else "")
def _loopback_host(host): return host in ("localhost", "ip6-localhost", "ip6-loopback", "::1") or host.startswith("127.")
def _inst(kind, cfg, src):
    """One client to ask: its settings with its kind, its identity (cid), where its address came from (src) and the name it is shown by (label)."""
    return dict(cfg, kind=kind, cid=client_id(kind, cfg.get("url") or ""), src=src, label=cfg.get("label") or kind)
def label_clients(cfgs):
    """The name each client is shown by: its kind when it is the only one of its kind, else the kind and its address ('qBittorrent (host:8080)')."""
    by = {}
    for cfg in cfgs: by.setdefault(cfg["kind"], {})[cfg["cid"]] = cfg
    for kind, group in by.items():
        hp = [_where(kind, g["url"]) for g in group.values()]
        for g in group.values(): g["label"] = kind if len(group) == 1 else f"{kind} ({_where(kind, g['url'], hp.count(_where(kind, g['url'])) > 1)})"
    return cfgs
def _who(kind, cfg):
    """What a reader writes on each torrent or job and on its status line: the client's name, kind and identity."""
    return {"client": cfg.get("label") or kind, "kind": kind, "cid": cfg.get("cid") or client_id(kind, cfg.get("url") or "")}

CLIENT_TIMEOUT = int(_env("CLIENT_TIMEOUT", "60") or 60)
def http_json(url, data=None, headers=None, cj=None, timeout=None, form=False):
    timeout = timeout or CLIENT_TIMEOUT
    """GET (data None) or POST JSON / form; returns the parsed JSON ({} for an empty body)."""
    body = (urllib.parse.urlencode(data).encode() if form else json.dumps(data).encode()) if data is not None else None
    h = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=body, headers=h)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj)) if cj is not None else urllib.request.build_opener()
    with opener.open(req, timeout=timeout) as r: raw = r.read().decode("utf-8", "replace")
    return json.loads(raw) if raw.strip() else {}

ACTIVE = {}   # cid -> the settings the last scan used for that client (from here, the page, or an arr's list); the fixes ask the same clients
def active_cfg(kind):
    """The settings to reach the first client of one kind: the address set here, else the first one the last scan asked, also after a restart
    (#46: a client found through an arr has no address here, and forgetting it made a fix think its torrent was gone)."""
    if CLIENTS[kind]["url"]: return CLIENTS[kind]
    return next((v for v in remembered_clients().values() if v["kind"] == kind), CLIENTS[kind])
def remembered_clients():
    """Every client the last scan asked, by identity (D5): this run's, and after a restart the plan the last scan stored (#46). The database never
    keeps a password or key, so those come from the settings here."""
    out = {cid: dict(cfg) for cid, cfg in ACTIVE.items()}
    for cid, s in _saved_plan().items():
        if cid not in out: base = CLIENTS[s["kind"]]; out[cid] = _inst(s["kind"], dict(base, url=s["url"], user=base.get("user") or s["user"]), s["src"] or "remembered")
    return out
def _saved_plan():
    """{cid: {"kind", "url", "user", "src"}} of the clients the last scan asked, as stored in the database (never a password or key). A plan stored
    before D5 named one client per kind ({kind: {"url", "user"}}) and reads the same."""
    try: c = db(); raw = kv_get(c, "client_plan"); c.close(); j = json.loads(raw) if raw else {}
    except Exception: return {}
    out = {}
    for k, v in j.items() if isinstance(j, dict) else []:
        if not isinstance(v, dict) or not isinstance(v.get("url"), str) or not v["url"]: continue
        kind = v.get("kind") if v.get("kind") in CLIENTS else k if k in CLIENTS else None
        if kind: out[client_id(kind, v["url"])] = {"kind": kind, "url": v["url"], "user": str(v.get("user") or ""), "src": str(v.get("src") or "")}
    return out
def _hold(out, key, info):
    """#44: one path, every torrent that holds it. Two torrents on one file (cross-seeding) are both kept, never one in place of the other."""
    out.setdefault(key, []).append(info)
def _no_address(cfg):
    if not (cfg or {}).get("url"): raise RuntimeError("it has no address here")   # #46: no address is no answer, never 'it holds nothing'
def deluge_session(cfg=None):
    """A signed-in call(method, params) for Deluge's web JSON."""
    cfg = cfg or active_cfg("Deluge"); cj = http.cookiejar.CookieJar(); u = cfg["url"] + "/json"; n = [0]
    def call(m, params):
        n[0] += 1; r = http_json(u, {"method": m, "params": params, "id": n[0]}, cj=cj)
        if r.get("error"): raise RuntimeError(f"{m}: {r['error'].get('message') if isinstance(r['error'], dict) else r['error']}")
        return r.get("result")
    if not call("auth.login", [cfg.get("password") or ""]): raise RuntimeError("the web password was refused")
    if not call("web.connected", []):
        hosts = call("web.get_hosts", []) or []
        if hosts: call("web.connect", [hosts[0][0]])
    return call
CLOCK_MIN_DAYS = 7
def clock_check(info, added, completed):
    """#50: a finished torrent whose reported seeding time is far below the time since it finished (or, when the client does not say, since it
    was added): most likely the client lost its counters (Deluge killed before it saved them: added 45 days ago, 1 day seeded). Only written down for
    the row and About; the seeding rule keeps using the client's number (the owner decides the rule). Returns 1 when it looks reset, else 0."""
    now = time.time(); added, completed = _num(added), _num(completed)
    since, frm = (completed, "finished") if 0 < completed <= now + 60 else (added, "added") if 0 < added <= now + 60 else (0, "")
    if not since or not info.get("finished") or info.get("usenet"): return 0
    since_d = max(0.0, now - since) / 86400; seed_d = info.get("seeding_days") or 0.0
    if since_d >= CLOCK_MIN_DAYS and seed_d < since_d / 2 and since_d - seed_d >= CLOCK_MIN_DAYS:
        info["clock"] = {"since_days": round(since_d, 1), "seeding_days": round(seed_d, 1), "from": frm}; return 1
    return 0
def read_deluge(cfg=None, timeout=None):
    cfg = cfg or active_cfg("Deluge"); _no_address(cfg); who = _who("Deluge", cfg)
    call = deluge_session(cfg)
    fields = ["name", "save_path", "state", "ratio", "seeding_time", "time_added", "completed_time", "label", "total_size", "is_finished", "progress", "files", "private"]
    ts = call("core.get_torrents_status", [{}, fields]) or {}
    out = {}; reset = 0
    for tid, t in ts.items():
        info = {**who, "name": t["name"], "state": str(t.get("state", "")).lower(), "ratio": float(t.get("ratio") or 0),
                "seeding_days": float(t.get("seeding_time") or 0) / 86400, "label": t.get("label") or "", "finished": bool(t.get("is_finished")), "id": tid,
                "private": t.get("private") if isinstance(t.get("private"), bool) else None}
        reset += clock_check(info, t.get("time_added"), t.get("completed_time"))
        for f in t.get("files") or []: _hold(out, map_client_path(os.path.join(t["save_path"], f["path"])), info)
    CLIENT_STATUS[who["client"]] = {"ok": True, "n": len(ts), "note": f"{len(ts)} torrents", "reset": reset, "kind": "Deluge", "cid": who["cid"]}; return out

def read_nzbget(cfg=None, timeout=None):
    cfg = cfg or active_cfg("NZBGet"); _no_address(cfg); who = _who("NZBGet", cfg)
    H = {"Authorization": "Basic " + base64.b64encode(f"{cfg.get('user') or ''}:{cfg.get('password') or ''}".encode()).decode()}; u = cfg["url"] + "/jsonrpc"
    hist = http_json(u, {"method": "history", "params": [False]}, H, timeout=timeout).get("result") or []
    groups = http_json(u, {"method": "listgroups", "params": [0]}, H, timeout=timeout).get("result") or []
    out = {}
    for h in hist:   # a usenet download is a folder; any file under it belongs to it (keys end with '/')
        d = map_client_path(h.get("FinalDir") or h.get("DestDir") or "")
        if d: _hold(out, d.rstrip("/") + "/", {**who, "name": h.get("Name", ""), "state": "finished" if str(h.get("Status", "")).startswith("SUCCESS") else "failed" if "FAILURE" in str(h.get("Status", "")) else str(h.get("Status", "")).lower(),
                                               "ratio": 0.0, "seeding_days": 0.0, "label": h.get("Category") or "", "finished": True, "id": h.get("NZBID"), "usenet": True})
    for g in groups:
        d = map_client_path(g.get("DestDir") or "")
        if d: _hold(out, d.rstrip("/") + "/", {**who, "name": g.get("NZBName", ""), "state": "downloading", "ratio": 0.0, "seeding_days": 0.0, "label": g.get("Category") or "", "finished": False, "id": g.get("NZBID"), "usenet": True})
    CLIENT_STATUS[who["client"]] = {"ok": True, "n": len(hist), "note": f"{len(hist)} in history, {len(groups)} downloading", "kind": "NZBGet", "cid": who["cid"]}; return out

def qbit_session(cfg=None):
    """(base url, cookie jar) of a signed-in qBittorrent session."""
    cfg = cfg or active_cfg("qBittorrent"); cj = http.cookiejar.CookieJar(); base = cfg["url"] + "/api/v2"
    req = urllib.request.Request(base + "/auth/login", data=urllib.parse.urlencode({"username": cfg.get("user") or "", "password": cfg.get("password") or ""}).encode(), headers={"Referer": cfg["url"]})
    if "Ok" not in urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj)).open(req, timeout=30).read().decode(): raise RuntimeError("the login was refused")
    return base, cj
def read_qbit(cfg=None, timeout=None):
    cfg = cfg or active_cfg("qBittorrent"); _no_address(cfg); who = _who("qBittorrent", cfg)
    base, cj = qbit_session(cfg)
    out = {}; ts = http_json(base + "/torrents/info", cj=cj) or []; reset = 0
    for t in ts:
        info = {**who, "name": t["name"], "state": str(t.get("state", "")).lower(), "ratio": float(t.get("ratio") or 0),
                "seeding_days": float(t.get("seeding_time") or 0) / 86400, "label": t.get("category") or "", "finished": float(t.get("progress") or 0) >= 1, "id": t["hash"],
                "private": next((t[k] for k in ("private", "is_private", "isPrivate") if isinstance(t.get(k), bool)), None)}
        reset += clock_check(info, t.get("added_on"), t.get("completion_on"))
        for f in http_json(base + "/torrents/files?hash=" + t["hash"], cj=cj) or []: _hold(out, map_client_path(os.path.join(t["save_path"], f["name"])), info)
    CLIENT_STATUS[who["client"]] = {"ok": True, "n": len(ts), "note": f"{len(ts)} torrents", "reset": reset, "kind": "qBittorrent", "cid": who["cid"]}; return out

def _basic(user, password): return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()} if user or password else {}
def _num(x, d=0.0):
    """A number from a client's answer, or d when it is missing, wounded or not finite."""
    try: v = float(x)
    except (TypeError, ValueError): return d
    return v if v == v and abs(v) != float("inf") else d

def xmlrpc_call(url, method, params, headers=None, timeout=None):
    """One XML-RPC call (rTorrent). Read-only callers only: d.multicall2, f.multicall, system.*. Raises on a fault."""
    import xmlrpc.client
    body = xmlrpc.client.dumps(tuple(params), method).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "text/xml", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout or CLIENT_TIMEOUT) as r: raw = r.read(64 * 1024 * 1024)
    return xmlrpc.client.loads(raw, use_builtin_types=True)[0][0]

RT_FIELDS = ["d.hash=", "d.name=", "d.directory=", "d.custom1=", "d.complete=", "d.ratio=", "d.is_private=", "d.state=", "d.is_active=", "d.timestamp.finished=", "d.left_bytes="]
def read_rtorrent(cfg=None, timeout=None):
    """P2.3: rTorrent over XML-RPC (recorded from rTorrent 0.16 on 2026-11-18). Reads only: one d.multicall2 for the torrents, one system.multicall
    for their files. Ratio comes in thousandths; rTorrent keeps no seeding time, so it is counted from the moment the torrent finished."""
    cfg = cfg or active_cfg("rTorrent"); _no_address(cfg); who = _who("rTorrent", cfg)
    H = _basic(cfg.get("user"), cfg.get("password")); call = lambda m, p: xmlrpc_call(cfg["url"], m, p, H, timeout)
    ts = [t for t in (call("d.multicall2", ["", "main", *RT_FIELDS]) or []) if isinstance(t, list) and len(t) >= len(RT_FIELDS) and isinstance(t[0], str) and t[0]]
    files = []
    for i in range(0, len(ts), 100):   # every torrent's files in one request per hundred torrents
        res = call("system.multicall", [[{"methodName": "f.multicall", "params": [t[0], "", "f.path="]} for t in ts[i:i + 100]]])
        files += res if isinstance(res, list) else []
    out = {}; now = time.time()
    for t, fr in zip(ts, files, strict=False):   # a short answer leaves the last torrents without files, never shifted
        h, name, d_, label, complete, ratio, private, started, active, fin = t[:10]
        if not isinstance(d_, str) or not d_.startswith("/"): continue
        fl = fr[0] if isinstance(fr, list) and fr and isinstance(fr[0], list) else []
        done = _num(complete) == 1; fin = _num(fin)
        state = ("seeding" if _num(active) == 1 else "paused") if done and _num(started) == 1 else "stopped" if _num(started) != 1 else "downloading"
        info = {**who, "name": str(name), "state": state, "ratio": _num(ratio) / 1000, "seeding_days": max(0.0, now - fin) / 86400 if done and fin > 0 else 0.0,
                "label": urllib.parse.unquote(label) if isinstance(label, str) else "", "finished": done, "id": h, "private": bool(private) if isinstance(private, (int, bool)) else None}
        for f in fl:
            if isinstance(f, list) and f and isinstance(f[0], str) and f[0]: _hold(out, map_client_path(os.path.join(d_, f[0])), info)
    CLIENT_STATUS[who["client"]] = {"ok": True, "n": len(ts), "note": f"{len(ts)} torrents", "kind": "rTorrent", "cid": who["cid"]}; return out

TR_STATUS = {0: "stopped", 1: "queued to check", 2: "checking", 3: "queued", 4: "downloading", 5: "queued to seed", 6: "seeding"}
def read_transmission(cfg=None, timeout=None):
    """P2.3: Transmission's RPC (recorded from Transmission 4.1 on 2026-11-18): the session-id handshake, then one torrent-get with the files.
    isFinished in Transmission means 'stopped at its seed limit', so a torrent counts as finished when nothing is left to download."""
    cfg = cfg or active_cfg("Transmission"); _no_address(cfg); who = _who("Transmission", cfg)
    u = cfg["url"] if cfg["url"].endswith("/rpc") else cfg["url"] + ("/rpc" if cfg["url"].endswith("/transmission") else "/transmission/rpc")
    H = {"Content-Type": "application/json", **_basic(cfg.get("user"), cfg.get("password"))}; sid = ""
    fields = ["hashString", "name", "downloadDir", "status", "percentDone", "leftUntilDone", "uploadRatio", "secondsSeeding", "addedDate", "doneDate", "isPrivate", "labels", "files"]
    for _ in range(2):
        req = urllib.request.Request(u, data=json.dumps({"method": "torrent-get", "arguments": {"fields": fields}}).encode(), headers={**H, "X-Transmission-Session-Id": sid})
        try:
            with urllib.request.urlopen(req, timeout=timeout or CLIENT_TIMEOUT) as r: j = json.loads(r.read().decode("utf-8", "replace") or "{}"); break
        except urllib.error.HTTPError as e:
            if e.code == 409 and e.headers.get("X-Transmission-Session-Id"): sid = e.headers["X-Transmission-Session-Id"]; continue
            if e.code == 401: raise RuntimeError("the user or password was refused") from None
            raise
    else: raise RuntimeError("it kept asking for a new session")
    if not isinstance(j, dict) or j.get("result") != "success": raise RuntimeError(f"it answered: {str(j.get('result') if isinstance(j, dict) else j)[:80]}")
    ts = [t for t in ((j.get("arguments") or {}).get("torrents") or []) if isinstance(t, dict) and isinstance(t.get("hashString"), str)]
    out = {}; reset = 0
    for t in ts:
        d_ = t.get("downloadDir")
        if not isinstance(d_, str) or not d_.startswith("/"): continue
        done = _num(t.get("percentDone")) >= 1 and _num(t.get("leftUntilDone")) == 0; labels = t.get("labels") if isinstance(t.get("labels"), list) else []
        info = {**who, "name": str(t.get("name") or ""), "state": TR_STATUS.get(t.get("status"), "unknown") if isinstance(t.get("status"), int) else "unknown",
                "ratio": max(0.0, _num(t.get("uploadRatio"))), "seeding_days": max(0.0, _num(t.get("secondsSeeding"))) / 86400, "label": str(labels[0]) if labels else "",
                "finished": done, "id": t["hashString"], "private": t.get("isPrivate") if isinstance(t.get("isPrivate"), bool) else None}
        reset += clock_check(info, t.get("addedDate"), t.get("doneDate"))
        for f in t.get("files") if isinstance(t.get("files"), list) else []:
            if isinstance(f, dict) and isinstance(f.get("name"), str) and f["name"]: _hold(out, map_client_path(os.path.join(d_, f["name"])), info)
    CLIENT_STATUS[who["client"]] = {"ok": True, "n": len(ts), "note": f"{len(ts)} torrents", "reset": reset, "kind": "Transmission", "cid": who["cid"]}; return out

SAB_DONE = {"completed": "finished", "failed": "failed"}
def read_sabnzbd(cfg=None, timeout=None):
    """P2.3: SABnzbd's API (recorded from SABnzbd 5.1 on 2026-11-18): history (finished and failed jobs, where they were stored) and the queue.
    A finished job's 'storage' is its folder, or the file itself when the job held one file; queue items have no folder yet unless the
    incomplete folder is an absolute path."""
    cfg = cfg or active_cfg("SABnzbd"); _no_address(cfg); who = _who("SABnzbd", cfg)
    api = lambda mode, extra="": http_json(f"{cfg['url']}/api?mode={mode}&output=json&apikey={urllib.parse.quote(cfg.get('key') or '')}{extra}", timeout=timeout)
    h = api("history", "&limit=5000")
    if not isinstance(h, dict) or not isinstance(h.get("history"), dict): raise RuntimeError("the API key was refused" if isinstance(h, dict) and "error" in h else "not SABnzbd's history")
    slots = [s for s in h["history"].get("slots") or [] if isinstance(s, dict)]; out = {}
    for s in slots:
        d_ = s.get("storage") or s.get("path")
        if not isinstance(d_, str) or not d_.startswith("/"): continue
        name = str(s.get("name") or ""); st = str(s.get("status") or "").lower()
        if os.path.splitext(d_)[1].lower() in VIDEO_EXT and os.path.basename(os.path.dirname(d_)) == name: d_ = os.path.dirname(d_)   # one-file job: the job's folder
        key = map_client_path(d_) if os.path.splitext(d_)[1].lower() in VIDEO_EXT else map_client_path(d_).rstrip("/") + "/"
        _hold(out, key, {**who, "usenet": True, "name": name, "state": SAB_DONE.get(st, st or "unknown"), "ratio": 0.0, "seeding_days": 0.0, "label": str(s.get("category") or ""), "finished": st in SAB_DONE, "id": s.get("nzo_id")})
    q = api("queue"); qs = [s for s in ((q.get("queue") or {}).get("slots") or []) if isinstance(s, dict)] if isinstance(q, dict) else []
    inc = ""
    if qs:
        try: inc = str((((api("get_config", "&section=misc") or {}).get("config") or {}).get("misc") or {}).get("download_dir") or "")
        except Exception: inc = ""
    for s in qs:
        if inc.startswith("/") and s.get("filename"): _hold(out, map_client_path(os.path.join(inc, str(s["filename"]))).rstrip("/") + "/", {**who, "usenet": True, "name": str(s["filename"]), "state": "downloading", "ratio": 0.0, "seeding_days": 0.0, "label": str(s.get("cat") or ""), "finished": False, "id": s.get("nzo_id")})
    CLIENT_STATUS[who["client"]] = {"ok": True, "n": len(slots), "note": f"{len(slots)} in history, {len(qs)} downloading", "kind": "SABnzbd", "cid": who["cid"]}; return out

ARR_KINDS = {"deluge": "Deluge", "nzbget": "NZBGet", "qbittorrent": "qBittorrent", "rtorrent": "rTorrent", "transmission": "Transmission", "sabnzbd": "SABnzbd"}
def read_arr_clients(down=None):
    """P2.0: each arr's Download Clients page (/api/v3/downloadclient): the kind, its address, whether it is switched on there. The arrs never hand out
    passwords or API keys (they answer '********'), so a client that needs one still needs it set here. -> [{app, kind, known, enabled, url, user, name, priority}]
    down: a list that gets the arrs that did not answer (#43: a client only that arr lists was then not asked, so nothing it holds is known)."""
    out = []
    for app, cfg in ARRS.items():
        if not cfg["url"] or not cfg["key"]: continue
        try: lst = http_json(f"{cfg['url']}/api/{api_v(app)}/downloadclient", headers={"X-Api-Key": cfg["key"]})
        except Exception as e:
            note_error(f"{app} download clients: {e}")
            if down is not None: down.append(app)
            continue
        for dc in lst if isinstance(lst, list) else []:
            if not isinstance(dc, dict): continue
            impl = str(dc.get("implementation") or ""); kind = ARR_KINDS.get(impl.lower())
            f = {x.get("name"): x.get("value") for x in (dc.get("fields") if isinstance(dc.get("fields"), list) else []) if isinstance(x, dict)}
            host = str(f.get("host") or "").strip(); port = f.get("port"); base = str(f.get("urlBase") or "").strip()
            url = ""
            if host and re.fullmatch(r"[A-Za-z0-9._:\[\]-]+", host) and isinstance(port, int) and 0 < port < 65536:
                url = f"http{'s' if f.get('useSsl') is True else ''}://{host}:{port}" + (("/" + base.strip("/")) if base.strip("/") else "")
                if kind == "rTorrent" and not base.strip("/"): url += "/RPC2"
                if kind == "Transmission": url = url.rstrip("/") + ("/rpc" if url.rstrip("/").endswith("/transmission") else "")
            out.append({"app": app, "kind": kind or (str(dc.get("implementationName") or impl) or "unknown"), "known": bool(kind), "enabled": dc.get("enable") is True, "url": url,
                        "user": str(f.get("username") or "") if isinstance(f.get("username"), str) else "", "name": str(dc.get("name") or "")[:80], "priority": dc.get("priority") if isinstance(dc.get("priority"), int) else 99})
    return out

def plan_clients(found, configured):
    """Which clients a scan asks, from the addresses set here and what the arrs list. -> (read, soft, notes)
    read: {cid: (cfg, source)} asked and reported when they fail. soft: {cid: (cfg, source)} only listed switched-off in the arrs: asked once,
    briefly; used when they answer, never reported as broken when they do not (a switched-off client is usually not running).
    D5: every address is a client of its own, so two qBittorrents (or two Deluges) are both asked; before, one address per kind was asked and a
    file only the second one held looked free. One address listed twice (set here and in an arr, or in two arrs) is asked once, the one set
    here first, then by the arr's priority. cfg carries the client's kind, identity (cid) and the name it is shown by (label)."""
    read, soft = {}, {}
    for kind, cfg in configured.items():
        if cfg.get("url"): i = _inst(kind, cfg, CLIENT_SOURCE.get(kind, "container")); read[i["cid"]] = (i, i["src"])
    for f in sorted(found, key=lambda f: (not f["enabled"], f["priority"])):
        if not f["known"] or not f["url"]: continue
        k = f["kind"]; cfg = dict(configured.get(k) or {}, url=f["url"])
        if f["user"] and not cfg.get("user"): cfg["user"] = f["user"]
        i = _inst(k, cfg, f["app"])
        if i["cid"] in read or (i["cid"] in soft and not f["enabled"]): continue
        (read if f["enabled"] else soft)[i["cid"]] = (i, f["app"])
        if f["enabled"]: soft.pop(i["cid"], None)
    label_clients([cfg for cfg, _ in [*read.values(), *soft.values()]])
    notes = [f"{f['app'].capitalize()} also uses {f['kind']}, which Dedupearr cannot read yet." for f in found if not f["known"]]   # a switched-off one gets its note after it was asked
    n_of = lambda k: sum(1 for cfg, _ in read.values() if cfg["kind"] == k)  # noqa: E731
    notes += [f"{f['app'].capitalize()} lists {f['kind']} without an address Dedupearr can use, so Dedupearr takes it to be " + (f"the {f['kind']} it reads." if n_of(f["kind"]) == 1 else f"one of the {n_of(f['kind'])} {f['kind']} clients it reads.")
              for f in found if f["known"] and f["enabled"] and not f["url"] and n_of(f["kind"])]   # D5: it may be another one; nothing says which, so it is said
    return read, soft, list(dict.fromkeys(notes))
def ask_each(plan):
    """Ask each planned client once. plan: [(cid, cfg, source, must)]. -> {cid: its answer, or the error it gave}. One only listed switched off waits briefly."""
    got = {}
    for cid, cfg, _, must in plan:
        try: got[cid] = READERS[cfg["kind"]](cfg, None if must else min(CLIENT_TIMEOUT, 10))
        except Exception as e: got[cid] = e
    return got
def same_client(plan, got):
    """D5: two addresses that are one client. -> {cid: a sentence for About} for the second of each pair, which is then not counted as a client of
    its own. One client set here by one name and listed by an arr by another (an address here, a container name there) answers both times with the
    same torrents. An arr's entry at a loopback address (localhost: only the arr's own container reaches it) that does not answer, beside a client
    of the same kind, port and path set here that does, is taken to be that client. Clients that answer differently are always two."""
    out = {}; first = {}
    for cid, cfg, src, _ in plan:
        ans = got.get(cid)
        if not isinstance(ans, dict) or not ans: continue   # an empty answer says nothing about which client it is
        sig = (cfg["kind"], frozenset((p, str(h.get("id"))) for p, lst in ans.items() for h in lst if isinstance(h, dict)))
        if sig not in first: first[sig] = cfg; continue
        a = first[sig]; out[cid] = f"{src.capitalize()} lists {cfg['kind']} at {_where(cfg['kind'], cfg['url'], True)}, which answers with the same torrents as the {a['kind']} at {_where(a['kind'], a['url'], True)}, so both are one client."
    for cid, cfg, src, _ in plan:
        if cid in out or not isinstance(got.get(cid), Exception) or src not in ARRS: continue
        _, host, port, path = _client_addr(cfg["kind"], cfg["url"])
        if not _loopback_host(host): continue
        a = next((f for c2, f, s2, _ in plan if c2 != cid and c2 not in out and f["kind"] == cfg["kind"] and s2 not in ARRS and isinstance(got.get(c2), dict) and _client_addr(f["kind"], f["url"])[2:] == (port, path)), None)
        if a: out[cid] = f"{src.capitalize()} lists {cfg['kind']} at {_where(cfg['kind'], cfg['url'], True)}, an address only {src.capitalize()}'s own container can reach, so Dedupearr takes it to be the {a['kind']} at {_where(a['kind'], a['url'], True)} (same port)."
    return out
def relabel(plan, got, same):
    """D5: once it is known which clients answered and which addresses were one client, a kind left with one client is shown by its plain name again.
    Renames the status lines the readers wrote and the client named on each torrent of the answers."""
    for cid, cfg, _, _ in plan:
        if cid in same: CLIENT_STATUS.pop(cfg["label"], None)
    keep = [cfg for cid, cfg, _, must in plan if cid not in same and (must or isinstance(got.get(cid), dict))]
    old = {cfg["cid"]: cfg["label"] for cfg in keep}; label_clients(keep)
    for cfg in keep:
        if old[cfg["cid"]] == cfg["label"]: continue
        if old[cfg["cid"]] in CLIENT_STATUS: CLIENT_STATUS[cfg["label"]] = CLIENT_STATUS.pop(old[cfg["cid"]])
        for lst in (got.get(cfg["cid"]) or {}).values() if isinstance(got.get(cfg["cid"]), dict) else []:
            for h in lst: h["client"] = cfg["label"]

def api_v(app): return "v1" if app == "lidarr" else "v3"

# ------------------------------------------------------------------------------------------------------------ categories
CATEGORIES = [("tv", "TV shows"), ("anime", "Anime"), ("movies", "Movies"), ("adult", "Adult"), ("sports", "Sports"), ("music", "Music"), ("other", "Other")]
CAT_LABEL = dict(CATEGORIES)
APP_CATEGORY = {"sonarr": "tv", "radarr": "movies", "whisparr": "adult", "sportarr": "sports", "lidarr": "music"}
CAT_WORDS = [("anime", {"anime"}), ("adult", {"xxx", "adult", "whisparr", "porn", "nsfw"}), ("sports", {"sport", "sports", "sportarr"}),
             ("music", {"music", "lidarr"}), ("tv", {"tv", "series", "shows", "sonarr", "television", "episodes"}),
             ("movies", {"movie", "movies", "film", "films", "radarr", "cinema"})]

TWIN_IS_EVIDENCE = {"REAL_COPY", "LINKED_SEED", "LIBRARY_TWIN", "DUPLICATE_COPY", "DUPLICATE_HEADER", "DOWNLOAD_OTHER_RELEASE", "LEFTOVER"}   # a lookalike's twin is only a size coincidence

def words_category(text):
    """A category from words in folder names or a client label ('tv-sonarr', 'Anime', 'xxx'); None when nothing matches."""
    toks = set(re.split(r"[^a-z0-9]+", (text or "").lower()))
    for cat, words in CAT_WORDS:
        if toks & words: return cat
    return None

def read_arr_roots():
    """Each arr's library folders (its root folders) and Sonarr's anime series folders: the most reliable answer to 'what kind of file is this'."""
    roots, anime, by_app = [], [], {}   # by_app: only an arr that answered, with its own root folders (classify() remembers them)
    for app, cfg in ARRS.items():
        if not cfg["url"] or not cfg["key"]: continue
        H = {"X-Api-Key": cfg["key"]}
        try:
            mine = []
            for rf in http_json(f"{cfg['url']}/api/{api_v(app)}/rootfolder", headers=H) or []:
                pth = map_client_path(str(rf.get("path") or "")).rstrip("/")
                if pth: roots.append((pth, "anime" if words_category(os.path.basename(pth)) == "anime" else APP_CATEGORY[app])); mine.append(pth)
            by_app[app] = mine
            if app == "sonarr":
                for se in http_json(f"{cfg['url']}/api/v3/series", headers=H) or []:
                    if str(se.get("seriesType", "")).lower() == "anime" and se.get("path"): anime.append(map_client_path(str(se["path"])).rstrip("/"))
        except Exception as e: note_error(f"{app} folders: {e}")
    roots.sort(key=lambda r: -len(r[0]))
    return {"roots": roots, "anime": anime, "roots_by_app": by_app}

def category_of(path, ctx, twin=None, ci=None, ai=None):
    """What kind of media a file is, from the strongest evidence available:
    the arr's anime flag, the arr root folder it sits in, the library file it belongs to, the arr that imported it, the client's label, then folder names."""
    roots, anime = (ctx or {}).get("roots", []), (ctx or {}).get("anime", [])
    def by_arr(p):
        if not p: return None
        if any(p.startswith(a + "/") for a in anime): return "anime"
        for r, cat in roots:
            if p.startswith(r + "/"): return cat
        return None
    for p in (path, twin, (ai or {}).get("imported")):
        cat = by_arr(p)
        if cat: return cat
    if ai and ai.get("app") in APP_CATEGORY:
        lab = words_category((ci or {}).get("label"))
        return "anime" if lab == "anime" else APP_CATEGORY[ai["app"]]
    cat = words_category((ci or {}).get("label"))
    if cat: return cat
    for p in (twin, path):   # folders from the top down: 'completed/tv' decides before a release name that happens to say FLAC or Sports
        for seg in (os.path.dirname(p).split("/") if p else []):
            cat = words_category(seg)
            if cat: return cat
    return "other"

def read_arr_imports():
    """What each arr imported from where: dropped path (the download) -> imported path (the library file), newest first."""
    out = {}; LAYOUT.clear()
    for app, cfg in ARRS.items():
        if not cfg["url"] or not cfg["key"]: continue
        H = {"X-Api-Key": cfg["key"]}; n = 0; page = 1; tops = {}
        try:
            while page <= 40:
                r = http_json(f"{cfg['url']}/api/{api_v(app)}/history?page={page}&pageSize=500&eventType=3&sortKey=date&sortDirection=descending", headers=H)
                recs = r.get("records") or []
                for rec in recs:
                    d = rec.get("data") or {}; dropped = map_client_path(d.get("droppedPath") or "")
                    if dropped and dropped not in out: out[dropped] = {"app": app, "imported": d.get("importedPath") or "", "when": str(rec.get("date", ""))[:10], "title": rec.get("sourceTitle", ""), "did": str(rec.get("downloadId") or "")}
                    if isinstance(d.get("droppedPath"), str) and isinstance(d.get("importedPath"), str):   # P4.1: the first folder of each side, as the arr sees them
                        k = (_top(d["droppedPath"]), _top(d["importedPath"])); tops[k] = tops.get(k, 0) + 1
                n += len(recs)
                if len(recs) < 500: break
                page += 1
            CLIENT_STATUS[app.capitalize()] = {"ok": True, "n": n, "note": f"{n} imports in its history"}
            if tops: (dl, lib), k = max(tops.items(), key=lambda kv: kv[1]); LAYOUT[app] = {"from": dl, "to": lib, "n": k, "all": sum(tops.values())}
        except Exception as e: CLIENT_STATUS[app.capitalize()] = {"ok": False, "n": 0, "note": str(e)[:160]}; note_error(f"{app}: {e}")
    return out

LAYOUT = {}   # P4.1: app -> the folders it imports from and to, from its own history (the shared-mount test reads it)
def _top(p):
    parts = [x for x in str(p).replace("\\", "/").split("/") if x]
    return "/" + parts[0] if parts and str(p).startswith("/") else (parts[0] if parts else "")
IMPORT_WAIT = {"importPending": "waiting to import it", "importing": "importing it right now", "importBlocked": "cannot import it on its own"}
def read_arr_queue():
    """#20: what each arr is about to import. outputPath (the finished download, mapped) -> {app, state, why, title}. Only waiting/importing/blocked items."""
    out = {}
    for app, cfg in ARRS.items():
        if not cfg["url"] or not cfg["key"]: continue
        try:
            r = http_json(f"{cfg['url']}/api/{api_v(app)}/queue?page=1&pageSize=500&includeUnknownSeriesItems=true&includeUnknownMovieItems=true", headers={"X-Api-Key": cfg["key"]})
            for rec in (r.get("records") or []) if isinstance(r, dict) else []:
                st = rec.get("trackedDownloadState") or ""; op = map_client_path(rec.get("outputPath") or "")
                if st not in IMPORT_WAIT or not op: continue
                msgs = [m for sm in (rec.get("statusMessages") or []) for m in (sm.get("messages") or [])]
                out[op.rstrip("/")] = {"app": app, "state": "importBlocked" if st == "importPending" and rec.get("trackedDownloadStatus") == "warning" and msgs else st, "why": (msgs[0] if msgs else "")[:160], "title": rec.get("title") or ""}
        except Exception as e: note_error(f"{app} queue: {e}")
    return out
def queue_for(path, queue):
    d = path.rstrip("/")
    while len(d) > 1:
        if d in queue: return queue[d]
        d = os.path.dirname(d)
    return None

def map_auditarr_path(p): return map_path(p, AUDITARR_PATH_MAP)
def read_auditarr():
    """Auditarr's own list (its /api/changed): the files it changed, with when and what in plain words, and where its trash is.
    -> {"files": {path: (ts, what)}, "trash": [folder]}. An Auditarr that does not answer leaves both empty and is reported on About."""
    out = {"files": {}, "trash": []}
    if not AUDITARR_URL: AUDITARR_STATUS.clear(); return out
    try:
        j = http_json(AUDITARR_URL + "/api/changed")
        if not isinstance(j, dict) or not isinstance(j.get("files"), list): raise ValueError("not Auditarr's list of changed files (an older Auditarr, or a sign-in page)")
        for row in j["files"]:
            if isinstance(row, list) and len(row) == 3 and isinstance(row[0], str): out["files"][map_auditarr_path(row[0])] = (float(row[1] or 0), re.sub(r"[^\w ,.'-]", " ", str(row[2]))[:80])
        if isinstance(j.get("trash_dir"), str) and j["trash_dir"].startswith("/"): out["trash"] = [map_auditarr_path(j["trash_dir"]).rstrip("/")]
        AUDITARR_STATUS.clear(); AUDITARR_STATUS.update(ok=True, n=len(out["files"]), note=f"{len(out['files'])} files it changed are known")
    except Exception as e:
        AUDITARR_STATUS.clear(); AUDITARR_STATUS.update(ok=False, n=0, note=str(e)[:160]); note_error(f"Auditarr: {e}")
    return out
def in_auditarr_trash(path, trash=()):
    return any(path.startswith(t + "/") for t in trash) or any(part in AUDITARR_TRASH_NAMES for part in path.split("/")[:-1])
def auditarr_status():
    if AUDITARR_STATUS or not AUDITARR_URL: return AUDITARR_STATUS
    try:
        c = db(); saved = kv_get(c, "auditarr_status"); c.close()
        if saved: AUDITARR_STATUS.update(json.loads(saved))
    except Exception: pass
    return AUDITARR_STATUS

# ------------------------------------------------------------------------------------------------------------------- Plex (P2.5)
# Which library files Plex has indexed. Read-only: two kinds of GET, the token in a header, never in the address or a log line.
# The rule for the whole reader: a list with a hole in it is no list. One library that fails, one page that comes back short, one item
# without its file, and nothing is said about Plex that night; a file is only called "not in Plex" from a complete answer.
def _plex_slashes(p): return p.replace("\\", "/") if re.match(r"[A-Za-z]:\\|\\\\", p) else p   # a Plex on Windows says C:\Media\Film.mkv
def map_plex_path(p):
    p = _plex_slashes(p)
    for a, b in PLEX_PATH_MAP:
        a = _plex_slashes(a).rstrip("/")
        if p == a or p.startswith(a + "/"): return b.rstrip("/") + p[len(a):]   # on a folder boundary: /media never rewrites /media2
    return p
def plex_get(path, start=None, timeout=None):
    """One GET to Plex, JSON asked for by header. -> its MediaContainer. With start, one page of PLEX_PAGE items from there."""
    h = {"Accept": "application/json"}
    if PLEX_TOKEN: h["X-Plex-Token"] = PLEX_TOKEN
    if start is not None: h["X-Plex-Container-Start"] = str(start); h["X-Plex-Container-Size"] = str(PLEX_PAGE)
    j = http_json(PLEX_URL + path, headers=h, timeout=timeout); mc = j.get("MediaContainer") if isinstance(j, dict) else None
    if not isinstance(mc, dict): raise ValueError("something answered at its address, but not Plex (another app, or a sign-in page)")
    return mc
def _plex_count(mc, name="size"): return mc[name] if isinstance(mc.get(name), int) and not isinstance(mc.get(name), bool) else None
def plex_sections(timeout=None):
    """Plex's libraries: [{"key", "type", "title", "folders": [as Dedupearr sees them]}], by title so the order Plex lists them in never matters."""
    mc = plex_get("/library/sections", timeout=timeout); dirs = mc.get("Directory", []); out = []
    if not isinstance(dirs, list) or _plex_count(mc) not in (None, len(dirs)): raise ValueError("its list of libraries came back incomplete")
    for s in dirs:
        locs = s.get("Location") if isinstance(s, dict) else None
        if not isinstance(locs, list) or not locs or not all(isinstance(l, dict) and isinstance(l.get("path"), str) and l["path"] for l in locs) or not isinstance(s.get("type"), str) or not isinstance(s.get("key"), (str, int)) or isinstance(s["key"], bool) or s["key"] == "":
            raise ValueError("one of its libraries came back without its type or its folders")
        out.append({"key": str(s["key"]), "type": s["type"], "title": re.sub(r"[^\w ,.'&()-]", " ", str(s.get("title") or "")).strip()[:60] or f"number {s['key']}", "folders": sorted({map_plex_path(l["path"]).rstrip("/") or "/" for l in locs})})
    return sorted(out, key=lambda s: (s["title"], s["key"]))
def plex_files(sec, timeout=None):
    """Every file one film or show library has indexed (films: type 1; shows: their episodes, type 4), page by page.
    Raises when a page is not Plex's, is short, or the pages do not add up to the total Plex gave: never a partial list."""
    files = set(); start = 0; where = f"/library/sections/{urllib.parse.quote(sec['key'], safe='')}/all?type={1 if sec['type'] == 'movie' else 4}"
    for _ in range(PLEX_MAX_PAGES):
        mc = plex_get(where, start, timeout); md = mc.get("Metadata", []); total = _plex_count(mc, "totalSize")
        if not isinstance(md, list) or _plex_count(mc) not in (None, len(md)): raise ValueError(f"the list of its library {sec['title']} came back incomplete")
        for m in md:
            media = m.get("Media") if isinstance(m, dict) else None
            parts = [pt for me in media for pt in (me.get("Part") if isinstance(me, dict) and isinstance(me.get("Part"), list) and me["Part"] else [None])] if isinstance(media, list) and media else [None]
            if not all(isinstance(pt, dict) and isinstance(pt.get("file"), str) and pt["file"] for pt in parts): raise ValueError(f"an item of its library {sec['title']} came back without its file")
            files.update(map_plex_path(pt["file"]) for pt in parts)
        start += len(md)
        if (start >= total) if total is not None else (len(md) < PLEX_PAGE):
            if total is not None and start != total: raise ValueError(f"the list of its library {sec['title']} did not add up ({start} of {total} items)")
            return files
        if not md: raise ValueError(f"the list of its library {sec['title']} stopped early ({start} of {total} items)")
    raise ValueError(f"its library {sec['title']} has more than {PLEX_MAX_PAGES * PLEX_PAGE:,} items, so its list was not read to the end")
def plex_error(e):
    """What went wrong, in words, and never with the token in it."""
    if isinstance(e, urllib.error.HTTPError): t = "it refused the token (set the Plex token again)" if e.code in (401, 403) else f"it answered with an error ({e.code})"
    elif isinstance(e, json.JSONDecodeError): t = "something answered at its address, but not Plex (another app, or a sign-in page)"
    else: t = str(e)[:300] or type(e).__name__
    return t.replace(PLEX_TOKEN, "(the token)") if PLEX_TOKEN else t
def read_plex(timeout=None):
    """What Plex knows, or None when there is nothing safe to compare with (no address, a failed or partial read, no folder in common).
    -> {"folders": [(folder, library title)] of the film and show libraries, longest first, "unread": the same for music, photo and other
    libraries (their folders count as Plex's, their files are not read), "files": every file Plex has indexed, as Dedupearr sees the path}."""
    if not PLEX_URL: PLEX_STATUS.clear(); return None
    try:
        secs = plex_sections(timeout); folders = []; unread = []; files = set(); skipped = []; libs = 0
        for s in secs:
            if s["type"] not in ("movie", "show"): skipped.append(s["title"]); unread += [(f, s["title"]) for f in s["folders"]]; continue   # music and photo libraries: not video the arrs manage
            files |= plex_files(s, timeout); libs += 1; folders += [(f, s["title"]) for f in s["folders"]]
        key = lambda ft: (-len(ft[0]), ft[0], ft[1]); folders.sort(key=key); unread.sort(key=key)
        skip = f"; {len(skipped)} music, photo or other librar{'y' if len(skipped) == 1 else 'ies'} skipped ({', '.join(skipped)[:120]})" if skipped else ""
        note = f"{libs} librar{'y' if libs == 1 else 'ies'}, {len(files):,} file{'' if len(files) == 1 else 's'} indexed{skip}"
        if folders and not any(os.path.isdir(f) for f, _ in folders):   # a path map that is missing or wrong would call the whole library invisible
            raise ValueError(f"it answered, but none of its library folders ({', '.join(f[:60] for f, _ in sorted(folders, key=lambda ft: ft[0])[:3])}) is a folder Dedupearr can see; if Plex sees your files under another path, set PLEX_PATH_MAP (plexpath=ourpath)")
        PLEX_STATUS.clear(); PLEX_STATUS.update(ok=True, n=len(files), libraries=libs, note=note if folders else note + "; it has no film or show library, so nothing is compared")
        return {"folders": folders, "unread": unread, "files": files} if folders else None
    except Exception as e:
        PLEX_STATUS.clear(); PLEX_STATUS.update(ok=False, n=0, libraries=0, note=plex_error(e)); note_error(f"Plex: {plex_error(e)}")
    return None
def plex_status():
    if PLEX_STATUS or not PLEX_URL: return PLEX_STATUS
    try:
        c = db(); saved = kv_get(c, "plex_status"); c.close()
        if saved: PLEX_STATUS.update(json.loads(saved))
    except Exception: pass
    return PLEX_STATUS

def gather_context(scanned=frozenset()):
    """Ask every configured client and arr once per scan. A client that fails is reported on About, and while any client is not heard from,
    no file in the download folders counts as free: no client saying anything about a file means 'not known', never 'nothing holds it' (#43).
    scanned: the paths this scan recorded, so a client's paths are checked against what Dedupearr sees (#45)."""
    clients = {}; arr_down = []; found = read_arr_clients(arr_down); read, soft, notes = plan_clients(found, CLIENTS)
    DISCOVERED.clear(); DISCOVERED.extend(found); ACTIVE.clear(); unknown = []; unseen_files = {}; unseen_dirs = {}
    for k in [k for k, v in CLIENT_STATUS.items() if k in READERS or (isinstance(v, dict) and v.get("kind") in READERS)]: CLIENT_STATUS.pop(k)   # the last scan's client lines; the arrs' stay
    plan = [(cid, cfg, src, cid in read) for cid, (cfg, src) in [*read.items(), *soft.items()]]   # D5: every client, not one per kind
    answers = ask_each(plan); same = same_client(plan, answers); relabel(plan, answers, same)
    for cid, cfg, src, must in plan:
        name, got = cfg["label"], answers[cid]
        if cid in same: notes.append(same[cid]); continue
        if isinstance(got, Exception):
            if not must:   # switched off in the arr and not answering: that is what switched off usually means, not a fault
                CLIENT_STATUS.pop(name, None); notes.append(f"{name} is switched off in {src.capitalize()} and did not answer at its address, so it is not read."); continue
            ACTIVE[cid] = cfg; multi = sum(1 for _, f, _, _ in plan if f["kind"] == cfg["kind"]) > 1
            hint = (f" (its address came from {src.capitalize()}'s settings, which never share passwords or API keys: set them here" + (f"; the one {cfg['kind']} password set here is used for every {cfg['kind']}" if multi else "") + ")") if src in ARRS and cfg["kind"] in NEEDS_SECRET else ""
            CLIENT_STATUS[name] = {"ok": False, "n": 0, "note": (str(got)[:160] + hint)[:300], "kind": cfg["kind"], "cid": cid}; note_error(f"{name}: {got}")
            unknown.append((f"{name} could not be read in the last scan", f"{name} was not read")); continue
        ACTIVE[cid] = cfg; CLIENT_STATUS[name]["source"] = src
        if not must: CLIENT_STATUS[name]["note"] += f"; switched off in {src.capitalize()}, but still running, so its files are explained"
        seen, unseen = path_check(got, scanned)
        if got and not seen:   # #45: it answered, but in folders Dedupearr cannot see: a CLIENT_PATH_MAP that is missing or wrong. Every file of it would look free
            what = f"{CLIENT_STATUS[name].get('n', 0)} {'jobs' if cfg['kind'] in USENET else 'torrents'}"
            CLIENT_STATUS[name].update(ok=False, answered=True, note=f"none of its folders ({', '.join(sorted({_folder(k)[:60] for k in unseen})[:3])}) is a folder Dedupearr can see, so none of its {what} can be matched to a file here; if {name} sees your files under another path, set CLIENT_PATH_MAP (clientpath=ourpath)"[:400])
            note_error(f"{name}: none of its folders is a folder Dedupearr can see; set CLIENT_PATH_MAP")
            unknown.append((f"{name} answered, but none of its folders is one Dedupearr can see (if {name} sees your files under another path, set the client path map on the container)", f"{name}'s folders not matched")); continue
        if unseen:   # some of its folders are not seen here: a file of the same name in the download folders may be one of them under another path
            CLIENT_STATUS[name].update(warn=True, note=CLIENT_STATUS[name]["note"] + f"; {len(unseen)} of its {'folders' if cfg['kind'] in USENET else 'files'} sit in folders Dedupearr cannot see ({', '.join(sorted({_folder(k)[:60] for k in unseen})[:2])}), so a file of the same name here is not called free; if that is your download folder under another path, set CLIENT_PATH_MAP")
            for k in unseen: (unseen_dirs if k.endswith("/") else unseen_files).setdefault(os.path.basename(k.rstrip("/")), name)
        for p, lst in got.items(): clients.setdefault(p, []).extend(lst)
    unknown += unread_clients(found, read) + [(f"{a.capitalize()} did not say which download clients it uses", f"{a.capitalize()} was not asked") for a in arr_down]
    if not ACTIVE: unknown.append(("no download client is connected (connect yours, or the arr that uses it)", "no client connected"))
    DISCOVERY_NOTES[:] = notes
    ctx = {"clients": clients, "unknown": unknown, "unseen_files": unseen_files, "unseen_dirs": unseen_dirs, "imports": read_arr_imports(), "queue": read_arr_queue(), **read_arr_roots(), "auditarr": read_auditarr(), "plex": read_plex()}
    try:   # remembered across restarts, so the page and About stay consistent until the next scan asks again
        c = db(); kv_set(c, "client_status", json.dumps(CLIENT_STATUS)); kv_set(c, "auditarr_status", json.dumps(AUDITARR_STATUS)); kv_set(c, "plex_status", json.dumps(PLEX_STATUS))
        kv_set(c, "discovery", json.dumps({"notes": notes, "found": [{k: v for k, v in f.items() if k != "user"} for f in found]})); kv_set(c, "arr_layout", json.dumps(LAYOUT))
        kv_set(c, "client_plan", json.dumps({cid: {"kind": v["kind"], "url": v.get("url") or "", "user": v.get("user") or "", "src": v.get("src") or ""} for cid, v in ACTIVE.items()}))   # #46, D5: every client by identity; addresses only, never a password or key
        kv_set(c, "clients_unknown", json.dumps(unknown)); c.close()
    except Exception as e: log(f"could not remember the client status: {e}")
    return ctx
def _folder(key): return key.rstrip("/") if key.endswith("/") else os.path.dirname(key)
def path_check(got, scanned=frozenset()):
    """#45: which of a client's paths Dedupearr can see. -> (how many it sees, [the ones it cannot]). A path is seen when the scan recorded it, or
    its folder or the folder above is a folder here, inside the scanned folders (a finished pack whose folder is gone still sits in a download folder
    that exists). A path anywhere else is what a missing or wrong CLIENT_PATH_MAP looks like: the client says /downloads, Dedupearr has /data."""
    seen = 0; unseen = []; isdir = {}; roots = [r.rstrip("/") for r in SCAN_ROOTS if r.rstrip("/")]
    def there(d):
        if d not in isdir: isdir[d] = any(d == r or d.startswith(r + "/") for r in roots) and os.path.isdir(d)
        return isdir[d]
    for key in got:
        f = _folder(key)
        if key in scanned or there(f) or there(os.path.dirname(f)): seen += 1
        else: unseen.append(key)
    return seen, unseen
def unread_clients(found, read):
    """#43: clients an arr has switched on that this scan could not ask: a kind Dedupearr cannot read, or one whose address the arr's list does not give
    while no client of that kind is read (with one read, plan_clients says it is taken to be that one). Either may hold any file in the download
    folders. -> [(why, short)]"""
    out = []; kinds = {cfg["kind"] for cfg, _ in read.values()}
    for f in found:
        if not f["enabled"]: continue
        if not f["known"]: out.append((f"{f['app'].capitalize()} also uses {f['kind']}, which Dedupearr cannot read yet (switch it off in {f['app'].capitalize()} if you no longer use it)", f"{f['kind']} cannot be read"))
        elif not f["url"] and f["kind"] not in kinds: out.append((f"{f['app'].capitalize()} uses {f['kind']}, but its address could not be taken from {f['app'].capitalize()}'s settings (set it on the Setup tab)", f"{f['kind']} has no address"))
    return list(dict.fromkeys(out))

READERS = {"Deluge": read_deluge, "NZBGet": read_nzbget, "qBittorrent": read_qbit, "rTorrent": read_rtorrent, "Transmission": read_transmission, "SABnzbd": read_sabnzbd}
NEEDS_SECRET = {"Deluge", "NZBGet", "qBittorrent", "SABnzbd"}   # these never answer without the password or key the arrs keep to themselves
DISCOVERY_NOTES = []   # plain sentences about clients the arrs list that are not read (switched off, or a kind Dedupearr cannot read)

def discovery():
    """What the arrs list and the notes about it, from this run or remembered from the last scan. -> {"notes": [...], "found": [...]}"""
    if DISCOVERED or DISCOVERY_NOTES: return {"notes": list(DISCOVERY_NOTES), "found": [{k: v for k, v in f.items() if k != "user"} for f in DISCOVERED]}
    try:
        c = db(); saved = kv_get(c, "discovery"); c.close(); j = json.loads(saved) if saved else {}
        return {"notes": [str(n) for n in j.get("notes") or []], "found": [f for f in j.get("found") or [] if isinstance(f, dict)]}
    except Exception: return {"notes": [], "found": []}
def clients_unknown():
    """#43: why the last scan could not call any download free, as [(why, short)]; [] when every client answered."""
    try:
        c = db(); j = json.loads(kv_get(c, "clients_unknown") or "[]"); c.close()
        return [(str(w), str(s)) for w, s in j] if isinstance(j, list) and all(isinstance(x, list) and len(x) == 2 for x in j) else []
    except Exception: return []
def client_status():
    if CLIENT_STATUS: return CLIENT_STATUS
    try:
        c = db(); saved = kv_get(c, "client_status"); c.close()
        if saved: CLIENT_STATUS.update(json.loads(saved))
    except Exception: pass
    return CLIENT_STATUS

def client_holders(path, clients):
    """#44: every torrent or usenet job that holds this file: the torrents that name it and the usenet jobs whose folder it sits in. [] when none does."""
    out = list(clients.get(path) or []); d = path
    while len(d) > 1:
        d = os.path.dirname(d); out += clients.get(d + "/") or []
    return out
def client_for(path, clients): return holding_longest(client_holders(path, clients))
def holding_longest(holders):
    """Of the torrents that share one file, the one that keeps it longest, so the row names what it waits for: one still downloading, then one
    still seeding, a private one before one that does not say and a public one. None when nothing holds it."""
    if not holders: return None
    return min(holders, key=lambda h: (bool(h.get("finished")), seeding_done(h), {True: 0, None: 1, False: 2}.get(h.get("private") if isinstance(h.get("private"), bool) else None), str(h.get("client")), str(h.get("id"))))
def unseen_match(path, unseen_files, unseen_dirs):
    """#45: the client that lists a file of this name (or a usenet folder of this name) in a folder Dedupearr cannot see, or ''. It may be this file under another path."""
    return unseen_files.get(os.path.basename(path)) or next((unseen_dirs[s] for s in path.split("/")[:-1] if s in unseen_dirs), "")
def unknown_for(path, ctx):
    """#43-#45: why nobody can say whether this download is free, as [(why, short)]; [] when every client answered, can be matched, and none of them
    may know it under another name."""
    out = list(ctx.get("unknown") or [])
    if (n := unseen_match(path, ctx.get("unseen_files") or {}, ctx.get("unseen_dirs") or {})):
        out.append((f"{n} lists a file of this name in a folder Dedupearr cannot see, which may be this file under another path (if {n} sees your downloads under another path, set the client path map on the container)", f"{n} may hold it under another path"))
    return out

def seeding_done(ci):
    """The client finished the file and your seeding rule is met. None (no holder given) is never 'done': whether nothing holds a file is decided
    from a complete answer of every client, not here (#43)."""
    if ci is None: return False
    if not ci.get("finished"): return False
    if is_usenet(ci): return True
    r_ok, d_ok = ci.get("ratio", 0) >= SEED_MIN_RATIO, ci.get("seeding_days", 0) >= SEED_MIN_DAYS
    return (r_ok or d_ok) if rule_for(ci) == "either" else (r_ok and d_ok)

def rule_for(ci):
    """The seeding rule for this torrent: 'both' or 'either'. With SEED_RULE=auto (2026-11-13, owner: "some are private but most are public")
    a private torrent needs ratio AND days; a public one either; a client that does not say is treated as private (the safe side)."""
    if SEED_RULE in ("both", "either"): return SEED_RULE
    return "either" if (ci or {}).get("private") is False else "both"

def seed_wait(ci):
    """Short words for the row while a torrent still seeds: when it can go. '' when it can go now or nothing seeds it."""
    if not ci or is_usenet(ci) or seeding_done(ci): return ""
    if not ci.get("finished"): return "Still downloading"
    days_left = max(0.0, SEED_MIN_DAYS - (ci.get("seeding_days") or 0)); ratio_left = (ci.get("ratio") or 0) < SEED_MIN_RATIO
    d_txt = "tomorrow" if days_left <= 1 else f"in about {round(days_left)} days"
    if rule_for(ci) == "either": return f"Still seeding · can go {d_txt}" + (f", or sooner at ratio {SEED_MIN_RATIO:g}" if ratio_left else "")
    if days_left <= 0: return f"Still seeding (private) · can go once ratio reaches {SEED_MIN_RATIO:g}"
    return f"Still seeding{' (private)' if ci.get('private') else ''} · can go {d_txt}" + (f" if ratio has reached {SEED_MIN_RATIO:g}" if ratio_left else "")

def client_text(ci):
    if ci is None: return "not in any download client"
    if is_usenet(ci): return f"{ci['client']}: {ci['state']}" + (f" ({ci['label']})" if ci.get("label") else "")
    return f"{ci['client']}: {ci['state']}, ratio {ci['ratio']:.2f}, {ci['seeding_days']:.0f} days" + (f", label {ci['label']}" if ci.get("label") else "")

FIX_MODE = (_env("FIX_MODE", "dryrun") or "dryrun").lower()   # off | dryrun | on. Phase 3: every fix shows its steps first; nothing changes until you turn it on
HOLDING_DIR = _env("HOLDING_DIR") or (SCAN_ROOTS[0].rstrip("/") + "/.dedupearr-holding"); HOLD_DAYS = int(_env("HOLD_DAYS", "14") or 14)
VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".ts", ".m2ts", ".wmv", ".webm", ".mpg", ".mpeg", ".flv", ".iso"}
SAMPLE = 1024 * 1024
LOG = []; ERRORS = []   # ERRORS: what went wrong, for the About page ("Recent errors") and the health line
def log(msg):
    line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"; LOG.append(line); del LOG[:-400]; print(line, flush=True)
def note_error(msg):
    ERRORS.append({"at": time.time(), "text": str(msg)[:300]}); del ERRORS[:-200]; log(msg)
def errors_recent(hours=24):
    cut = time.time() - hours * 3600; return [e for e in ERRORS if e["at"] >= cut]

# ----------------------------------------------------------------------------------------------------------------------- db
def db():
    c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False); c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS file(path TEXT PRIMARY KEY, dev INTEGER, ino INTEGER, nlink INTEGER, size INTEGER, mtime REAL, kind TEXT, seen REAL, arrived REAL);
    CREATE TABLE IF NOT EXISTS fingerprint(dev INTEGER, ino INTEGER, size INTEGER, mtime REAL, sample TEXT, full TEXT, PRIMARY KEY(dev, ino, size, mtime));
    CREATE TABLE IF NOT EXISTS verdict(path TEXT PRIMARY KEY, code TEXT, title TEXT, kind TEXT, size INTEGER, wasted INTEGER, twin TEXT, evidence TEXT,
        first_seen REAL, last_seen REAL);
    CREATE TABLE IF NOT EXISTS run(id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL, finished REAL, files INTEGER, bytes INTEGER, wasted INTEGER, note TEXT);
    CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS ignored(path TEXT PRIMARY KEY, at REAL);
    CREATE TABLE IF NOT EXISTS action(ts REAL, mode TEXT, kind TEXT, path TEXT, detail TEXT, result TEXT, undo TEXT);
    CREATE TABLE IF NOT EXISTS held(id INTEGER PRIMARY KEY AUTOINCREMENT, orig TEXT, held TEXT, size INTEGER, dev INTEGER, ino INTEGER, at REAL, kind TEXT, why TEXT,
        restored REAL, purged REAL, note TEXT);
    CREATE TABLE IF NOT EXISTS merged(path TEXT PRIMARY KEY, twin TEXT, dev INTEGER, ino INTEGER, at REAL, held_id INTEGER);
    CREATE TABLE IF NOT EXISTS skipped_row(path TEXT PRIMARY KEY, folder TEXT, at REAL, verdict TEXT, file TEXT);
    """)
    if "arrived" not in {r[1] for r in c.execute("PRAGMA table_info(file)")}: c.execute("ALTER TABLE file ADD COLUMN arrived REAL")   # #48: when the file got to where it is
    hcols = {r[1] for r in c.execute("PRAGMA table_info(held)")}
    if "link_ino" not in hcols: c.execute("ALTER TABLE held ADD COLUMN link_ino INTEGER")   # P3.3: the hardlink a relink left at the old place
    if "torrent" not in hcols: c.execute("ALTER TABLE held ADD COLUMN torrent TEXT")   # D5: the torrent removed with the file, and the one client it was removed from
    if "magnet" not in hcols: c.execute("ALTER TABLE held ADD COLUMN magnet TEXT")   # #24: the magnet link of the torrent the file came from, offered by Put back (never added to a client by Dedupearr)
    if "state" not in hcols: c.execute("ALTER TABLE held ADD COLUMN state TEXT")   # #47: 'moving' while a move is under way (written before the file moves), 'lost' when a cut-short move found the file at neither place; NULL = done
    if "mtime" not in hcols: c.execute("ALTER TABLE held ADD COLUMN mtime REAL")   # QA round 4, LOW-2: the file's modified time when it was held; with the size it is how a 'lost' row finds its file again after the disk's number changed (rows from before have none and are never taken back by themselves)
    cols = {r[1] for r in c.execute("PRAGMA table_info(verdict)")}
    for col, typ in (("client", "TEXT"), ("removable", "INTEGER"), ("category", "TEXT"), ("queue", "TEXT"), ("auditarr", "TEXT"), ("holders", "TEXT"), ("unknown", "TEXT"), ("split", "TEXT"),
                     ("skipped", "TEXT"), ("skip_dir", "TEXT"), ("apart", "TEXT")):   # holders: #44, unknown: #43, split: #49, skipped and skip_dir: #38
        if col not in cols: c.execute(f"ALTER TABLE verdict ADD COLUMN {col} {typ}")
    return c

def kv_get(c, k, d=None):
    r = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone(); return r[0] if r else d
def kv_set(c, k, v): c.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)", (k, v)); c.commit()

# -------------------------------------------------------------------------------------------------------------- classify
KNOWN_LIBRARY = {"arr": [], "plex": []}   # folders an arr (its root folders) or Plex (its library folders) named as library, as of the last scan that heard from them
def _hint_marked(word): return bool(word) and not word[0].isalnum()   # .trash, #recycle, @Recycle: a system folder's name, never a title
def classify(path):
    """library | download | recycle | other.
    1. A folder somebody named decides: LIBRARY_DIRS and each arr's root folders (library), DOWNLOAD_DIRS, RECYCLE_DIRS. When several hold the
       file, the deepest one wins, and a tie goes to library. So nothing below an arr's root folder is a download or a bin because of a name.
    2. Else a recycle-bin name that starts with a dot or a sign (.recycle, .trash, #recycle), anywhere in the path: no title has such a name.
    3. Else the folder names are read from the top down and the first one on a hint list decides: /data/torrents/tv is downloads,
       /data/media/tv/Trash is a show called Trash. A hint word inside one of Plex's library folders never makes a download or a bin."""
    low = path.lower(); best = (-1, "")
    for kind, dirs in (("library", [*LIBRARY_DIRS, *KNOWN_LIBRARY["arr"]]), ("download", DOWNLOAD_DIRS), ("recycle", RECYCLE_DIRS)):
        for d in dirs:
            dl = d.lower().rstrip("/")
            if dl and (low.startswith(dl + "/") or low == dl) and len(dl) > best[0]: best = (len(dl), kind)
    if best[1]: return best[1]
    parts = [p.lower() for p in path.split("/")[:-1]]
    if any(p in RECYCLE_HINTS and _hint_marked(p) for p in parts): return "recycle"
    plex = min((len(f.rstrip("/").split("/")) for f in KNOWN_LIBRARY["plex"] if inside(path, f)), default=None)   # how many names lead to Plex's library folder
    for i, p in enumerate(parts):
        kind = "recycle" if p in RECYCLE_HINTS else "download" if p in DOWNLOAD_HINTS else "library" if p in LIBRARY_HINTS else None
        if kind: return "library" if plex is not None and i >= plex else kind
    return "other"
def remember_library(c, ctx):
    """The folders the arrs and Plex name as library, kept for classify(). An arr or a Plex that did not answer this time keeps the folders it
    named last time (a show must not turn into a recycle bin on the night its arr is down); one that is no longer connected is forgotten."""
    try: old = json.loads(kv_get(c, "library_named") or "{}")
    except ValueError: old = {}
    old = old if isinstance(old, dict) else {}; was = old.get("arr") if isinstance(old.get("arr"), dict) else {}
    arr = {a: [str(p) for p in ps] for a, ps in was.items() if a in ARRS and ARRS[a]["url"] and isinstance(ps, list)}
    arr.update((ctx or {}).get("roots_by_app") or {})
    px = (ctx or {}).get("plex")
    plex = [f for f, _ in [*px["folders"], *px.get("unread", [])]] if px else [str(f) for f in (old.get("plex") if isinstance(old.get("plex"), list) else [])] if PLEX_URL else []
    kv_set(c, "library_named", json.dumps({"arr": arr, "plex": plex}))
    KNOWN_LIBRARY.update(arr=sorted({p.rstrip("/") for ps in arr.values() for p in ps if p.strip("/")}), plex=sorted({f.rstrip("/") or "/" for f in plex if f}))

_QUALITY = re.compile(r"\b(480p|576p|720p|1080p|2160p|4k|uhd|web[- ]?dl|webrip|bluray|blu-ray|bdrip|remux|hdtv|dvdrip|x264|x265|h\.?264|h\.?265|hevc|av1|hdr10?\+?|dv|dolby|atmos|dts|aac|ac3|ddp?5?\.?1|amzn|nf|dsnp|hmax|atvp|proper|repack|complete|multi|dual)\b.*$", re.I)
def friendly_title(path):
    """'Dune.Part.Two.2024.2160p.UHD.BluRay.x265-GRP.mkv' -> 'Dune Part Two 2024'; keeps SxxEyy."""
    name = os.path.splitext(os.path.basename(path))[0]
    name = re.sub(r"\{[^}]*\}|\[[^\]]*\]", " ", name)   # arr-style tags: {tmdb-123}, {edition-…}, [Bluray-1080p][x264]
    name = re.sub(r"[._]+", " ", name).strip()
    name = " ".join(_QUALITY.sub("", name).split())
    m = re.search(r" - ?-?[A-Za-z0-9]{2,12}$", name)   # a trailing release group after a dash: '- -playHD', '- GRP' (no nested repeats: CodeQL py/redos)
    if m: name = name[:m.start()]
    name = name.rstrip(" -")
    name = re.sub(r"\s*-\s*$", "", name)
    return re.sub(r"\s{2,}", " ", name) or os.path.basename(path)

_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
def title_key(path):
    """A loose identity for 'same title': normalised words before the year (movies) or before SxxEyy (episodes), plus that year or episode.
    'Scary.Movie.2026.1080p.BluRay.x264-EniaHD.mkv' and 'Scary Movie (2026) {tmdb-1273221} - {edition-Theatrical Cut} [Bluray-1080p]-playHD.mkv' -> 'scary movie 2026'.
    An episode's words leave the year out, so 'Bleach (2004) - S17E46' and 'Bleach.S17E46' are one show; the years it named ride along after
    an '@' ('bleach s17e46@2004') for same_title to compare. Episode numbers are written whole and alike: S1E4 and S01E04 are 's01e04'.
    None when the name has no year and no episode, or nothing before them to know the title by."""
    name = os.path.splitext(os.path.basename(path))[0]
    words = lambda t: re.sub(r"[^a-z0-9]+", " ", t.lower())
    norm = lambda t: " ".join(_YEAR.sub(" ", words(t)).split())
    m = re.search(r"\bs(\d{1,2})[ ._-]?e(\d{1,3})\b", name, re.I); ep = m and f"s{int(m.group(1)):02d}e{int(m.group(2)):02d}"
    if not m:
        m = re.search(r"(?<![a-z])e(\d{2,3})\b", name, re.I); ep = m and f"e?{int(m.group(1)):02d}"   # anime style '- E04': a number without a season
    if m:
        t = name[:m.start()]; years = ",".join(sorted(set(_YEAR.findall(words(t)))))
        if not norm(t) and not years: return None   # 'S01E01.mkv' alone names no show; the folder may (judge asks it next)
        return norm(t) + " " + ep + ("@" + years if years else "")
    m = _YEAR.search(name)
    if m and m.start() > 0 and norm(name[:m.start()]): return norm(name[:m.start()]) + " " + m.group(0)   # a movie keeps its year: Heat 1995 is not Heat 2024
    return None

def _episode(ident):
    """'s01e04' -> (1, 4); 'e?04' (no season) -> (None, 4); a film's year -> None."""
    m = re.fullmatch(r"s(\d+)e(\d+)|e\?(\d+)", ident)
    return None if not m else (int(m.group(1)), int(m.group(2))) if m.group(1) else (None, int(m.group(3)))
def same_title(a, b):
    """Do two title keys name one film or one episode? The same words, then the same year (a film) or the same episode. When both names of an
    episode carry the show's year, the years must agree: Doctor Who 1963 is not Doctor Who 2005, though 'Bleach.S17E46' (no year) is still
    'Bleach (2004) - S17E46'. Episode numbers are compared whole, never by their last digits, and a number without a season ('E04', anime)
    stands for season 1 only: it is S01E04, never S01E104 or S05E04 (2026-12-16: both matched, and the verdict offers to remove the download)."""
    if not a or not b: return False
    if a == b: return True
    ta, ia = a.rsplit(" ", 1); tb, ib = b.rsplit(" ", 1)
    if ta != tb: return False
    ea, _, ya = ia.partition("@"); eb, _, yb = ib.partition("@")
    if ya and yb and not set(ya.split(",")) & set(yb.split(",")): return False   # both name the show's year, and no year is in both
    pa, pb = _episode(ea), _episode(eb)
    if not pa or not pb: return ea == eb   # films: the same year
    season = lambda p: 1 if p[0] is None else p[0]   # absolute numbering starts with season 1
    return pa[1] == pb[1] and season(pa) == season(pb)

_EXTRA_NAME = re.compile(r"(?i)(?<![a-z])(nc ?op|nc ?ed|creditless|clean ?(opening|ending)|trailers?|teasers?|samples?|featurettes?|behind[ ._-]the[ ._-]scenes|deleted[ ._-]scenes?|making[ ._-]of|bd[ ._-]?menus?)(?![a-z])")
_EXTRA_DIRS = {"extras", "extra", "featurettes", "trailers", "samples", "sample", "behind the scenes", "deleted scenes", "interviews", "bonus", "creditless", "menus", "nc"}
_SOFTWARE_DIRS = {"software", "apps", "applications", "programs", "games", "pc games", "roms"}
def extra_kind(path):
    """P1.12: what a download is when it is not library material, in a few words; '' when it looks like an episode or a film.
    'Show - NCOP 01 [BD].mkv' -> 'an opening or ending without credits'; 'x.iso' -> 'a disc image'; a file under 'software/' -> 'software or a game'."""
    name = os.path.basename(path); segs = [x.lower() for x in path.split("/")[:-1]]
    m = _EXTRA_NAME.search(os.path.splitext(name)[0])
    if m and re.match(r"(?i)nc|creditless|clean", m.group(1)): return "an opening or ending without credits"
    if os.path.splitext(name)[1].lower() == ".iso": return "a disc image"
    if any(x in _SOFTWARE_DIRS for x in segs): return "software or a game"
    if m and re.search(r"(?i)\bs\d{1,2}[ ._-]?e\d{1,3}\b", name): m = None   # an episode whose title says 'Trailer' or 'Free Samples' is an episode
    if m or any(x in _EXTRA_DIRS for x in segs): return "an extra (a trailer, sample, menu or bonus clip)"
    return ""

def human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1000 or unit == "PB": return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}".replace(".0 ", " ")
        n /= 1000

# ------------------------------------------------------------------------------------------------------------ fingerprint
def sample_hash(path, size):
    """Three blake2b hashes, 'first:middle:last' megabyte: cheap, catches almost every non-duplicate, and tells a file whose
    header was edited in place (a language tag, a title) from a file with different content."""
    out = []
    with open(path, "rb", buffering=0) as f:
        for off in (0, max(0, size // 2 - SAMPLE // 2), max(0, size - SAMPLE)):
            f.seek(off); out.append(hashlib.blake2b(f.read(SAMPLE), digest_size=12).hexdigest())
    return ":".join(out)

def full_hash(path):
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb", buffering=0) as f:
        while True:
            b = f.read(8 * 1024 * 1024)
            if not b: break
            h.update(b)
    return h.hexdigest()

def fingerprint(c, row, want_full, budget):
    """Returns (sample, full_or_None, budget_left). Cached by (dev, ino, size, mtime), so a file is hashed once in its life."""
    key = (row["dev"], row["ino"], row["size"], row["mtime"])
    r = c.execute("SELECT sample, full FROM fingerprint WHERE dev=? AND ino=? AND size=? AND mtime=?", key).fetchone()
    sample, full = (r["sample"], r["full"]) if r else (None, None)
    try:
        if sample is None: sample = sample_hash(row["path"], row["size"])
        if want_full and full is None and row["size"] <= budget: full = full_hash(row["path"]); budget -= row["size"]
    except OSError as e:
        note_error(f"could not read {row['path']}: {e}"); return None, None, budget
    c.execute("INSERT OR REPLACE INTO fingerprint(dev,ino,size,mtime,sample,full) VALUES(?,?,?,?,?,?)", key + (sample, full))
    return sample, full, budget

# ------------------------------------------------------------------------------------------------------------------- scan
SCANNING = {"on": False, "started": 0, "phase": "", "files": 0}
def walk(roots):
    skip = set(SKIP_DIRS); hold = os.path.normpath(HOLDING_DIR)
    for root in roots:
        if (f := skipped_folder(root)): log(f"scan root {root} is inside the skipped folder {f}, so it is not scanned"); continue   # #38: decided by name, before the disk is asked
        if not os.path.isdir(root): note_error(f"scan root is not a folder: {root}"); continue
        stack = [root]
        while stack:
            d = stack.pop()
            try: it = os.scandir(d)
            except OSError as e: note_error(f"cannot list {d}: {e}"); continue
            with it:
                for e in it:
                    try:
                        if e.is_symlink(): continue
                        if e.is_dir(follow_symlinks=False):
                            n = os.path.normpath(e.path)
                            if n != hold and n not in skip: stack.append(e.path)   # the holding bin is not part of the library; a skipped folder (#38) is never entered
                            continue
                        if not e.is_file(follow_symlinks=False): continue
                        if os.path.splitext(e.name)[1].lower() not in VIDEO_EXT: continue
                        st = e.stat(follow_symlinks=False)
                        if st.st_size < MIN_SIZE_MB * 1024 * 1024: continue
                        yield e.path, st
                    except OSError as e2: note_error(f"cannot stat {e.path}: {e2}")

def arrived(path, st):
    """#48: when a file got to where it is, for the recycle-bin rule and (D7) Plex's day of grace. A move into a bin keeps the file's own modified date
    (a file last changed a year ago and binned yesterday would count as a year in the bin), and so does an import into the library (moved or hardlinked),
    but both change the inode's change time (ctime) on Linux file systems, and nothing can set ctime back. So the later of the two counts. Anything that
    touches the file afterwards (a permissions fix, a new hardlink) starts the count again: later, never earlier."""
    return max(st.st_mtime, st.st_ctime)

def scan(c=None, now=None):
    """One pass: record every video file, group names that share an inode, find identical copies, judge recycle bins."""
    own = c is None; c = c or db(); now = now or time.time()
    if SCANNING["on"]: return None
    if FIXING["path"]: log("scan skipped: a fix is still comparing two big files"); return None
    SCANNING.update(on=True, started=now, phase="listing files", files=0)
    try:
        started = now; n = 0; total = 0
        apply_skip(c, now)   # #38: a skip list changed on the container closes (or brings back) its rows before the walk, so they are remembered for Undo
        try: purge_holding(c, now, wait=PURGE_WAIT)   # QA round 8, LOW-5: one purge at a time; a Delete all now still running is waited for
        except PurgeBusy: log(f"holding bin: 'Delete all now' was still emptying the holding bin after {PURGE_WAIT} s, so this scan deleted nothing; the next scan does")
        c.execute("DELETE FROM file")
        for path, st in walk(SCAN_ROOTS):
            c.execute("INSERT OR REPLACE INTO file(path,dev,ino,nlink,size,mtime,kind,seen,arrived) VALUES(?,?,?,?,?,?,?,?,?)",
                      (path, st.st_dev, st.st_ino, st.st_nlink, st.st_size, st.st_mtime, classify(path), now, arrived(path, st)))
            n += 1; total += st.st_size; SCANNING["files"] = n
            if n % 500 == 0: c.commit()
        c.commit(); SCANNING["phase"] = "asking the download clients and the arrs"
        ctx = gather_context(frozenset(r[0] for r in c.execute("SELECT path FROM file"))); SCANNING["phase"] = "judging"
        remember_library(c, ctx)   # what the arrs and Plex call library is known only now, so each file's kind is decided once more
        for path, kind in [(r["path"], r["kind"]) for r in c.execute("SELECT path, kind FROM file")]:
            if (k := classify(path)) != kind: c.execute("UPDATE file SET kind=? WHERE path=?", (k, path))
        c.commit()
        wasted = judge(c, now, ctx)
        kv_set(c, "hidden_library", json.dumps(hidden_library(c)))   # #29: hidden folders judged as library, for About
        c.execute("INSERT INTO run(started,finished,files,bytes,wasted,note) VALUES(?,?,?,?,?,?)", (started, time.time(), n, total, wasted, "ok"))
        c.commit(); log(f"scan done: {n} files, {human(total)}, {human(wasted)} that can come back")
        return {"files": n, "bytes": total, "wasted": wasted}
    except Exception as e:
        note_error("scan failed: " + "".join(traceback.format_exception_only(type(e), e)).strip())
        c.execute("INSERT INTO run(started,finished,files,bytes,wasted,note) VALUES(?,?,?,?,?,?)", (now, time.time(), 0, 0, 0, "failed: " + str(e)[:200])); c.commit()
        raise
    finally:
        SCANNING.update(on=False, phase="")
        if own: c.close()

def judge(c, now, ctx=None):
    ctx = ctx or {"clients": {}, "imports": {}, "unknown": [("no download client was asked", "no client asked")]}; clients, imports = ctx["clients"], ctx["imports"]; queue = ctx.get("queue") or {}
    clients_ok = not ctx.get("unknown")   # every client answered and can be matched: only then can 'no client knows it' mean 'nothing holds it' (#43)
    extra = {}   # path -> (client info or None, removable, every holder, why it is not known)
    extra_q = {}   # path -> what the arr's queue says (#20)
    rows = [dict(r) for r in c.execute("SELECT * FROM file")]
    aud = ctx.get("auditarr") or {"files": {}, "trash": []}; atrash = set(); extra_a = {}   # P2.4: what Auditarr changed, and its trash (a recycle bin Auditarr empties itself)
    for r in rows:
        if in_auditarr_trash(r["path"], aud["trash"]):
            atrash.add(r["path"])
            if r["kind"] != "recycle": r["kind"] = "recycle"; c.execute("UPDATE file SET kind='recycle' WHERE path=?", (r["path"],))
    def by_auditarr(path):
        a = aud["files"].get(path)
        return {"what": a[1], "when": datetime.datetime.fromtimestamp(a[0]).strftime("%Y-%m-%d")} if a else None
    groups = {}
    for r in rows: groups.setdefault((r["dev"], r["ino"]), []).append(r)
    # #38: skipping a folder must never make a file elsewhere look free. A download with a name this scan did not see, while a skipped folder on the
    # same disk may hold that name, is tied to it; so is one an arr imported into a skipped folder, and a torrent that also holds files in one.
    sdev = skip_devs(); tied = {}; skip_hids = set()
    for k, lst in (clients.items() if SKIP_DIRS else ()):
        if holds_skipped(k): skip_hids |= {_hid(h) for h in lst if isinstance(h, dict)}
    verdicts = {}   # path -> (code, kind, size, wasted, twin, evidence)
    lib_by_size = {}; lib_by_title = {}
    for r in rows:
        if r["kind"] == "library":
            lib_by_size.setdefault(r["size"], []).append(r)
            k = title_key(r["path"])
            if k: lib_by_title.setdefault(k.rsplit(" ", 1)[0], []).append((k, r))
    # P1.12: a download whose path and name match nothing can still be tied to its library file by what the arr wrote down when it imported it:
    # the download id (the torrent's hash). Only when the arr leaves no doubt which file: the same file name as the one it imported, or a torrent
    # of one file with one import. The match explains the row; whether the file can go is still the clients' answer, as for a name match.
    by_did = {}; via = {}; dl_paths = {r["path"] for r in rows if r["kind"] == "download"}; held_n = {}
    for dp, a in imports.items():
        if a.get("did") and a.get("imported") and dp not in dl_paths: by_did.setdefault(a["did"].lower(), []).append((dp, a))   # an import whose own download path is on this scan belongs to that row
    def arr_match(path, hs):
        recs = [(h, dp, a) for h in hs for dp, a in by_did.get(str(h.get("id") or "").lower(), [])]
        if not recs: return None
        pick = [x for x in recs if os.path.basename(x[1]) == os.path.basename(path)]; named = bool(pick)
        if not pick:
            if not held_n:
                for x in rows:
                    for h in (client_holders(x["path"], clients) if x["kind"] == "download" else ()): held_n[_hid(h)] = held_n.get(_hid(h), 0) + 1
            pick = [x for x in recs if held_n.get(_hid(x[0])) == 1]
        if len({a["imported"] for _, _, a in pick}) != 1: return None   # two candidates, or none that is surely this file: no guess
        a = pick[0][2]
        if not (skipped_folder(a["imported"]) or os.path.exists(a["imported"])): return None   # the arr's record points at a file that is gone: it ties this download to nothing
        return {**a, "via": "the same download id" + (" and file name" if named else "")}
    # 1. groups of names that share one inode
    for (dev, ino), members in groups.items():
        kinds = {m["kind"] for m in members}
        if "library" in kinds and "download" in kinds:
            lib = next(m for m in members if m["kind"] == "library")
            ev = f"inode {ino}, link count {lib['nlink']}, {len(members)} names on this scan"
            for m in members:
                hs = client_holders(m["path"], clients) if m["kind"] == "download" else []; ci = holding_longest(hs)
                if ci: extra[m["path"]] = (ci, False, hs, [])
                if m is lib: verdicts[m["path"]] = ("REAL_COPY", m["kind"], m["size"], 0, [x["path"] for x in members if x is not lib][0], ev)
                elif m["kind"] == "download": verdicts[m["path"]] = ("LINKED_SEED", m["kind"], m["size"], 0, lib["path"], ev + ("; " + client_text(ci) if ci or clients_ok else ""))
        elif kinds == {"library"} and len(members) > 1:
            for m in members: verdicts[m["path"]] = ("LIBRARY_TWIN", "library", m["size"], 0, [x["path"] for x in members if x is not m][0], f"inode {ino}, link count {m['nlink']}")
    # 2. downloads not linked to the library: identical copy, lookalike or unmatched
    budget = HASH_BUDGET_MB * 1024 * 1024
    for r in rows:
        if r["path"] in verdicts or r["kind"] != "download": continue
        if sdev and r["dev"] in sdev and r["nlink"] > len(groups[(r["dev"], r["ino"])]):   # #38: its other names may sit in a skipped folder: removing this one would free nothing
            hs = client_holders(r["path"], clients); ci = holding_longest(hs)
            ev = f"inode {r['ino']}, link count {r['nlink']}, {len(groups[(r['dev'], r['ino'])])} of its names on this scan; a folder the scan skips is on the same disk and may hold the others"
            if hs: ev += "; " + " | ".join(client_text(h) for h in hs[:6])
            extra[r["path"]] = (ci, False, hs, unknown_for(r["path"], ctx)); tied[r["path"]] = {"how": "link"}
            verdicts[r["path"]] = ("SKIPPED_LINK", "download", r["size"], 0, None, ev); continue
        candidates = sorted((l for l in lib_by_size.get(r["size"], []) if (l["dev"], l["ino"]) != (r["dev"], r["ino"])), key=lambda l: l["path"])   # by name, so the answer never depends on the order the disk lists folders
        code, twin, ev = "DOWNLOAD_UNMATCHED", None, f"inode {r['ino']}, link count {r['nlink']}, no library file of {human(r['size'])}"
        if candidates:
            s1, f1, budget = fingerprint(c, r, True, budget)
            for l in candidates:
                s2, f2, budget = fingerprint(c, l, True, budget)
                if s1 is None or s2 is None: continue
                if s1 == s2 and (f1 is None or f2 is None or f1 == f2):
                    how = "checksums identical" if f1 and f2 else "samples identical (full checksum skipped: over this scan's hashing budget)"
                    code, twin, ev = "DUPLICATE_COPY", l["path"], f"inodes {r['ino']} and {l['ino']}, link count {r['nlink']} and {l['nlink']}, same size {human(r['size'])}, {how}"
                    break
                if r["size"] > 3 * SAMPLE and s1.split(":")[1:] == s2.split(":")[1:]:   # middle and end identical, only the first megabyte differs: a header edited in place
                    code, twin, ev = "DUPLICATE_HEADER", l["path"], f"inodes {r['ino']} and {l['ino']}, same size {human(r['size'])}, middle and end identical, only the first megabyte differs (a tag or title was edited on one copy)"
                    if (a := by_auditarr(l["path"])): extra_a[r["path"]] = a; ev += f"; Auditarr changed the library copy on {a['when']} (it {a['what']})"
                    break
                code, twin, ev = "LOOKALIKE", l["path"], f"same size as {friendly_title(l['path'])} ({human(r['size'])}) but the content differs"
        if code == "DOWNLOAD_UNMATCHED":   # nothing identical, but is there a different release of the same title?
            k = title_key(r["path"]) or title_key(os.path.dirname(r["path"]) + ".x")
            for k2, l in lib_by_title.get((k or " ").rsplit(" ", 1)[0], []):
                if same_title(k, k2):
                    code, twin, ev = "DOWNLOAD_OTHER_RELEASE", l["path"], f"inode {r['ino']}, link count {r['nlink']}, {human(r['size'])}; the library has a different release of the same title ({human(l['size'])}, inode {l['ino']})"; break
        hs = client_holders(r["path"], clients); ci = holding_longest(hs); ai = imports.get(r["path"])   # #44: every torrent on the file; the row names the one that keeps it longest
        unk = unknown_for(r["path"], ctx)   # #43: why nobody can say whether it is free, or [] when every client answered
        if any(m["path"] in atrash for m in groups.get((r["dev"], r["ino"]), [])): ev += "; the library copy it was linked to now sits in Auditarr's trash"
        if not ai and code in ("DOWNLOAD_UNMATCHED", "LOOKALIKE") and hs and all(h.get("finished") for h in hs) and (ai := arr_match(r["path"], hs)): via[r["path"]] = ai
        if code in ("DOWNLOAD_UNMATCHED", "DOWNLOAD_OTHER_RELEASE", "LOOKALIKE"):   # a lookalike is only a size coincidence: the client and the arr say what the file really is
            if ai and ai.get("imported") and (sf := skipped_folder(ai["imported"])):   # #38: imported into a skipped folder: that file is never looked at, so nothing is claimed about it
                code, twin = "SKIPPED_LINK", ai["imported"]; tied[r["path"]] = {"how": "import"}
                ev = f"inode {r['ino']}, link count {r['nlink']}, {human(r['size'])}; {ai['app'].capitalize()} imported it on {ai['when']} to {ai['imported']}, which is in the skipped folder {sf}, so the two are not compared"
            elif ai and ai.get("imported"):
                gone = not os.path.exists(ai["imported"])
                if code == "LOOKALIKE": twin, ev = None, f"inode {r['ino']}, link count {r['nlink']}, {human(r['size'])}"   # a lookalike is a size coincidence: the arr says which library file this was, never a stranger of the same size
                code, twin = "LEFTOVER", twin or ai["imported"]
                ev += f"; {ai['app'].capitalize()} imported it on {ai['when']} to {ai['imported']}" + (", and that file has since been replaced" if gone else ", which has since been rewritten (different content now)")
                if not gone and (a := by_auditarr(ai["imported"])): extra_a[r["path"]] = a; twin = ai["imported"]; ev += f"; Auditarr rewrote it on {a['when']} (it {a['what']})"
            elif (aq := queue_for(r["path"], queue)) and code in ("DOWNLOAD_UNMATCHED", "LOOKALIKE"):   # #20: finished, and the arr is about to import it (or is stuck)
                code, twin = "AWAITING_IMPORT", None; ev += f"; {aq['app'].capitalize()} is {IMPORT_WAIT[aq['state']]}" + (f": {aq['why']}" if aq["why"] else ""); extra_q[r["path"]] = aq
            elif ci and not ci.get("finished") and code in ("DOWNLOAD_UNMATCHED", "LOOKALIKE"):   # #20: still coming in; neither seeding nor waste yet
                code, twin = "DOWNLOADING", None; ev += "; still downloading"
            elif not unk and ci is None and any(a["url"] for a in ARRS.values()): code = "ORPHAN"; ev += "; no download client knows this file and no arr imported it"
            elif is_usenet(ci) and ci.get("finished") and code in ("DOWNLOAD_UNMATCHED", "LOOKALIKE") and any(a["url"] for a in ARRS.values()):   # a finished (or failed) usenet job nobody imported holds space for nothing: to decide, never "seeding only"
                if code == "LOOKALIKE": code, twin, ev = "DOWNLOAD_UNMATCHED", None, f"inode {r['ino']}, link count {r['nlink']}, same size as a library file but different content"
                ev += "; no arr ever imported it, and usenet does not seed"
            elif ci and code in ("DOWNLOAD_UNMATCHED", "LOOKALIKE") and any(a["url"] for a in ARRS.values()): code = "SEEDING_ONLY"; ev += "; no arr ever imported it"
            if code == "DOWNLOAD_UNMATCHED" and not (is_usenet(ci) and ci.get("finished")) and (xk := extra_kind(r["path"])):   # P1.12: not library material; a finished usenet job stays a decision (it holds space for nothing)
                code = "EXTRA"; ev += f"; the name says it is {xk}, not something an arr imports"
        if ai and ai.get("via"): ev += f"; matched through {ai['app'].capitalize()}'s import history ({ai['via']}), not by name or path"
        if hs: ev += "; " + " | ".join(client_text(h) for h in sorted(hs, key=lambda h: h is not ci)[:6]) + (f" (and {len(hs) - 6} more)" if len(hs) > 6 else "")
        elif not unk: ev += "; " + client_text(None)
        if unk: ev += f"; not known whether {'another' if hs else 'a'} download client holds it: " + "; ".join(w for w, _ in unk)
        extra[r["path"]] = (ci, code != "SKIPPED_LINK" and not unk and all(seeding_done(h) for h in hs), hs, unk)   # free only when every client answered and every holder is past the rule
        if code != "SKIPPED_LINK" and any(_hid(h) in skip_hids for h in hs): tied[r["path"]] = {"how": "torrent", "client": str((ci or {}).get("client") or "")}   # #38: its torrent also holds files in a skipped folder
        verdicts[r["path"]] = (code, "download", r["size"], r["size"] if code in ("DUPLICATE_COPY", "DUPLICATE_HEADER", "DOWNLOAD_UNMATCHED", "DOWNLOAD_OTHER_RELEASE", "LEFTOVER", "ORPHAN") else 0, twin, ev)
    # 3. everything else. P2.5: with a complete answer from Plex, a library file Plex cannot show is named. Only a file that would otherwise be
    # "Only copy" gets a Plex verdict; a real copy or a library twin keeps its verdict and gains the Plex fact as evidence. Downloads, bins and
    # unsorted folders are never judged by Plex.
    px = ctx.get("plex") or None
    px_libs = ", ".join(f"{t} at {f}" for f, t in sorted(px["folders"], key=lambda ft: (ft[1], ft[0]))[:6]) + (f" and {len(px['folders']) - 6} more" if len(px["folders"]) > 6 else "") if px else ""
    def plex_fact(r):
        """(a Plex verdict or None, words for the evidence or '') for one library file."""
        if not px or any(m["path"] in px["files"] for m in groups[(r["dev"], r["ino"])]): return None, ""   # Plex shows it, under this name or another name of the same file
        inside = lambda fs: next(((f, t) for f, t in fs if f == "/" or r["path"].startswith(f + "/")), None); hit = inside(px["folders"])
        if hit is None:
            if (un := inside(px["unread"])): return None, f"inside {un[0]}, a folder of Plex's library {un[1]}, which is not a film or show library, so Dedupearr does not ask Plex about it"
            return "NOT_IN_PLEX_FOLDER", f"no Plex library looks in this folder; Plex's film and show libraries are {px_libs}. If one of them is this folder under another path, set PLEX_PATH_MAP (plexpath=ourpath)"
        if now - max(r["mtime"], r.get("arrived") or 0) < PLEX_GRACE_H * 3600:   # D7: since it got here, like the bin (an import keeps the file's own date); not known = its own date, never earlier
            return None, f"inside {hit[0]}, a folder of Plex's library {hit[1]}; Plex has not indexed it yet, and it got here under {PLEX_GRACE_H} hours ago, so Plex may not have scanned since"
        return "NOT_IN_PLEX", f"inside {hit[0]}, a folder of Plex's library {hit[1]}, but Plex has not indexed this file"
    for r in rows:
        if r["path"] in verdicts:
            if r["kind"] == "library" and (pwords := plex_fact(r)[1]): v = verdicts[r["path"]]; verdicts[r["path"]] = v[:5] + (v[5] + "; " + pwords,)   # already something more specific: the verdict stays
            continue
        if r["kind"] == "library": pcode, pwords = plex_fact(r); verdicts[r["path"]] = (pcode or "LIBRARY_ONLY", "library", r["size"], 0, None, f"inode {r['ino']}, link count {r['nlink']}" + ("; " + pwords if pwords else ""))
        elif r["path"] in atrash: verdicts[r["path"]] = ("AUDITARR_BIN", "recycle", r["size"], 0, None, "inside Auditarr's trash folder; Auditarr deletes it for good after its own keep time, or puts it back")
        elif r["kind"] == "recycle":
            days = int((now - (r.get("arrived") or now)) // 86400)   # #48: since it got into the bin, never from the file's own date; not known = just now
            old = days > RECYCLE_DAYS
            verdicts[r["path"]] = ("BIN_OLD" if old else "BIN_RECENT", "recycle", r["size"], r["size"] if old else 0, None, f"in the bin for {days} days (counted from when it got there, not from the file's own date), rule is {RECYCLE_DAYS}")
        else: verdicts[r["path"]] = ("OTHER", "other", r["size"], 0, None, "folder name gives no hint whether this is library, downloads or a recycle bin; add it to LIBRARY_DIRS, DOWNLOAD_DIRS or RECYCLE_DIRS")
    skipdir = skip_offer(verdicts, px)   # #38: the folder a "Skip this folder" button on the row would skip
    # write back, keeping first_seen
    seen = set(verdicts); merged = {r["path"]: dict(r) for r in c.execute("SELECT * FROM merged")}; mounts = _mounts(); dev_of = {r["path"]: r["dev"] for r in rows}
    for path, (code, kind, size, wasted, twin, ev) in verdicts.items():
        ci, rem, hs, unk = extra.get(path, (None, True, [], [])); cat = category_of(path, ctx, twin if code in TWIN_IS_EVIDENCE else None, ci, imports.get(path) or via.get(path))
        sp = merged.get(path) if code == "DUPLICATE_COPY" else None; sp = sp if sp and sp["twin"] == twin else None   # #49: a pair Dedupearr merged that is two files again
        if sp: ev += f"; Dedupearr merged this pair on {datetime.datetime.fromtimestamp(sp['at']):%Y-%m-%d} (one file, inode {sp['ino']}), and it is two files again"
        if path in tied and code in FIXABLE: ev += f"; {SKIP_TIED_EV[tied[path]['how']]}"
        ap = apart_of(path, twin, mounts) if code == "DUPLICATE_COPY" else None   # P4.2: one title, two disks of an Unraid user share
        if ap: ev += f"; on the Unraid user share this download is on {ap['here']} and the library file on {ap['twin']}"
        elif code == "DUPLICATE_COPY" and twin and None not in (da := dev_of.get(path), db_ := dev_of.get(twin)) and da != db_:   # two disks anywhere: no hardlink can join them
            ap = {"disks": True}; ev += f"; this download and the library file are on two different disks (device {da} and device {db_})"
        c.execute("""INSERT INTO verdict(path,code,title,kind,size,wasted,twin,evidence,first_seen,last_seen,client,removable,category,queue,auditarr,holders,unknown,split,skipped,skip_dir,apart) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                     ON CONFLICT(path) DO UPDATE SET code=excluded.code,title=excluded.title,kind=excluded.kind,size=excluded.size,wasted=excluded.wasted,
                     twin=excluded.twin,evidence=excluded.evidence,last_seen=excluded.last_seen,client=excluded.client,removable=excluded.removable,category=excluded.category,queue=excluded.queue,auditarr=excluded.auditarr,
                     holders=excluded.holders,unknown=excluded.unknown,split=excluded.split,skipped=excluded.skipped,skip_dir=excluded.skip_dir,apart=excluded.apart""",
                  (path, code, friendly_title(path), kind, size, wasted, twin, ev, now, now, json.dumps(ci) if ci else None, 1 if rem else 0, cat, json.dumps(extra_q[path]) if path in extra_q else None, json.dumps(extra_a[path]) if path in extra_a else None,
                   json.dumps(hs) if len(hs) > 1 else None, json.dumps({"why": "; ".join(w for w, _ in unk), "short": unk[0][1] + (" and more" if len(unk) > 1 else "")}) if unk else None,
                   json.dumps({"at": sp["at"], "ino": sp["ino"]}) if sp else None, json.dumps(tied[path]) if path in tied else None, skipdir.get(path), json.dumps(ap) if ap else None))
    for r in c.execute("SELECT path FROM verdict").fetchall():
        if r["path"] not in seen: c.execute("DELETE FROM verdict WHERE path=?", (r["path"],))
    c.commit()
    return sum(v[3] for v in verdicts.values())

# ---------------------------------------------------------------------------------------------------------- plain words
LABEL = {"REAL_COPY": "Real copy", "LIBRARY_ONLY": "Only copy", "LIBRARY_TWIN": "Two names, one file", "LINKED_SEED": "Seeding name",
         "DUPLICATE_COPY": "Stored twice", "DUPLICATE_HEADER": "Stored twice, header differs", "LOOKALIKE": "Looks alike", "DOWNLOAD_UNMATCHED": "Download without a match", "DOWNLOAD_OTHER_RELEASE": "Different release in library",
         "LEFTOVER": "Leftover from an upgrade", "ORPHAN": "Orphan", "SEEDING_ONLY": "Seeding only", "DOWNLOADING": "Still downloading", "AWAITING_IMPORT": "Waiting for import",
         "EXTRA": "Extra, not library",
         "BIN_OLD": "Old recycle-bin file", "BIN_RECENT": "In the recycle bin", "AUDITARR_BIN": "In Auditarr's trash", "OTHER": "Unsorted folder",
         "NOT_IN_PLEX_FOLDER": "Outside Plex's folders", "NOT_IN_PLEX": "Plex does not show it", "SKIPPED_LINK": "Tied to a skipped folder"}
# P2.5: "Outside Plex's folders" needs you, because it is never one file: a whole folder is invisible in Plex until a person adds it to a Plex
# library (or says, with Ignore, that it is meant to be). "Plex does not show it" does not: one unmatched name or one trailer is a note to read
# when you wonder where a film went, not a decision, and counting each one would bury the files that do cost space. Neither is waste.
NEEDS_YOU = {"DUPLICATE_COPY", "DUPLICATE_HEADER", "DOWNLOAD_UNMATCHED", "DOWNLOAD_OTHER_RELEASE", "LEFTOVER", "ORPHAN", "BIN_OLD", "OTHER", "NOT_IN_PLEX_FOLDER"}
def _j(v, k):
    """A JSON column of a verdict row, whether the row is fresh from the database (text) or already read (dict or list)."""
    x = v.get(k)
    if isinstance(x, (dict, list)) or not x: return x or None
    try: return json.loads(x)
    except ValueError: return None
def _hid(h): return (str(h.get("cid") or h.get("client")), str(h.get("id")))   # one torrent or usenet job, across clients; D5: the same torrent in two qBittorrents is two
def seed_sentence(ci, can_go=True):
    """What one holder says. can_go=False when something else decides too (another torrent on the file, a client not heard from)."""
    if ci is None: return "Nothing holds it, so it can go now."
    if is_usenet(ci): return "It came from usenet, so there is no seeding to wait for" + ("; it can go now." if can_go else ".")
    if seeding_done(ci): return f"{ci['client']} has seeded it to ratio {ci['ratio']:.1f} over {ci['seeding_days']:.0f} days, past your rule" + (", so it can go now." if can_go else ".")
    kind = "" if SEED_RULE in ("both", "either") else (" (a private torrent)" if ci.get("private") else " (a public torrent)" if ci.get("private") is False else " (the client does not say whether it is private, so the safe rule)")
    return f"{ci['client']} is still seeding it (ratio {ci['ratio']:.2f}, {ci['seeding_days']:.0f} days); your rule{kind} keeps it until ratio {SEED_MIN_RATIO:g} {'or' if rule_for(ci) == 'either' else 'and'} {SEED_MIN_DAYS:g} days."
def unknown_sentence(unk, held=False):
    """#43: why nobody can say whether a download is free, and what that means for it."""
    why = unk.get("why") if isinstance(unk, dict) else "; ".join(w for w, _ in unk)
    return f"Whether {'another' if held else 'a'} download client still needs it is not known: {why}. Nothing is offered for it until a scan hears from every client."
def shared_sentence(hs):
    """#44: a file several torrents share cannot go through one torrent's removal."""
    names = sorted({str(h.get("client")) for h in hs}); where = " and ".join(names)
    return f"{len({_hid(h) for h in hs})} torrents share this file (cross-seeding), and Dedupearr removes one torrent at a time, so the file stays where they expect it. Remove them in {where} (keep their files) and the next scan offers the move."
def clock_sentence(hs):
    """#50: a torrent on this file whose client's seeding count is far below its age. Said, never acted on: the rule still uses the client's number."""
    hit = [h for h in hs or [] if isinstance(h, dict) and isinstance(h.get("clock"), dict)]
    if not hit: return ""
    h = hit[0]; k = h["clock"]; since, seed = _num(k.get("since_days")), _num(k.get("seeding_days")); who = str(h.get("client") or "The client")
    more = f" (and for {len(hit) - 1} more torrent{'s' if len(hit) > 2 else ''} on this file)" if len(hit) > 1 else ""
    return (f"{who}'s seeding clock looks reset{more}: the torrent {'finished' if k.get('from') == 'finished' else 'was added'} {since:.0f} days ago, but {who} reports "
            f"{seed:.0f} day{'' if round(seed) == 1 else 's'} of seeding. A client stopped without saving loses this count, and a paused or queued torrent counts less too; your seeding rule still goes by {who}'s number.")
def holders_sentence(hs, unk=None):
    """What the clients say about one file: every torrent on it counts (#44), and a client that was not heard from leaves it unknown (#43).
    A seeding clock that looks reset is said at the end (#50)."""
    said = _holders_sentence(hs, unk); clock = clock_sentence(hs)
    return said + (" " + clock if clock and clock not in said else "")
def _holders_sentence(hs, unk=None):
    ci = holding_longest(hs); others = len({_hid(h) for h in hs}) - 1 if hs else 0
    if unk: return (seed_sentence(ci, can_go=False) + " " if ci else "") + unknown_sentence(unk, bool(hs))
    if others <= 0: return seed_sentence(ci)
    more = f"{others} other torrent{'s' if others != 1 else ''} share{'' if others != 1 else 's'} this file (cross-seeding)"
    if all(seeding_done(h) for h in hs): return seed_sentence(ci, can_go=False) + f" {more} and {'are' if others != 1 else 'is'} past your rule too, so it can go now."
    return seed_sentence(ci) + f" {more}; it can go only once every one of them is past your rule."
def _location(path):
    """P4.2: the pool or disk of an Unraid user share that holds this file, as the share itself answers it (read-only), or None."""
    try: loc = os.getxattr(path, "system.LOCATION").decode("utf-8", "replace").strip("\x00 \n")
    except (OSError, AttributeError): return None
    return loc if re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", loc) else None
def pool_of(path, mounts=None):
    """P4.2: 'cache', 'disk3', ... for a file on an Unraid user share (filesystem shfs); None everywhere else and whenever it is not known."""
    m = _mount_of(path, _mounts() if mounts is None else mounts)
    return _location(path) if m and m["fs"].split(".")[-1] == "shfs" else None
def apart_of(path, twin, mounts=None):
    """P4.2: {"here", "twin"} when both files are known to sit on two different disks of one Unraid user share, where no hardlink can join them; else None."""
    a = pool_of(path, mounts) if twin else None; b = pool_of(twin, mounts) if a else None
    return {"here": a, "twin": b} if a and b and a != b else None
def _array_disk(name): return bool(re.fullmatch(r"disk\d+", str(name or "")))
def apart_sentence(ap):
    if ap.get("disks"): return ("The library file and this download are on two different disks, and one file cannot have a name on two disks, so no fix is offered. "
                                "They stay two files until one of them is moved to the other's disk; the next scan after that offers to make them one file.")
    said = f"On your Unraid share the library file is on {ap.get('twin') or 'one disk'} and this download on {ap.get('here') or 'another'}, and one file cannot have a name on two disks, so no fix is offered. "
    if _array_disk(ap.get("here")) and _array_disk(ap.get("twin")):   # #14: the mover empties a pool onto the array; it never brings two array disks together
        return said + "Both are array disks, and the mover does not move files from one array disk to another, so the two stay apart until one of them is moved to the other's disk on the server. The next scan after that offers to make them one file."
    return said + "When both are on the same disk (usually after the mover has run), the next scan offers to make them one file."
def unraid_lines(c, rows, mounts):
    """P4.2 (#14), read-only, for the Setup tab: on an Unraid user share, does the share say which pool or disk holds a file, and how many
    stored-twice pairs sit on two disks right now. A few scanned files are asked; on any other filesystem nothing is asked and nothing is said."""
    asked = 0; names = set(); left = {"library": 12, "download": 12}
    for r in rows:
        if not left.get(r["kind"]): continue
        m = _mount_of(r["path"], mounts)
        if not m or m["fs"].split(".")[-1] != "shfs": continue
        left[r["kind"]] -= 1; asked += 1
        if (loc := pool_of(r["path"], mounts)): names.add(loc)
    if not asked: return []
    if not names:
        return [{"level": "warn", "text": "This is an Unraid user share, but here it does not tell Dedupearr which pool or disk holds a file, so a library file and a download on two different disks look like any other pair. "
                 "Making such a pair one file does not work, and Dedupearr then puts the copy back in its place."}]
    n = c.execute("SELECT COUNT(*) FROM verdict WHERE code='DUPLICATE_COPY' AND apart IS NOT NULL").fetchone()[0]
    return [{"level": "ok", "text": f"This is an Unraid user share, and it tells Dedupearr which pool or disk holds each file (seen here: {', '.join(sorted(names)[:4])}). A library file and a download on two different disks cannot be one file; their row says so and offers no fix. "
             + (f"Right now {n} pair{'s' if n != 1 else ''} stored twice sit{'' if n != 1 else 's'} on two disks." if n else "No pair stored twice sits on two disks right now.")}]
def split_sentence(sp):
    """#49: a pair Dedupearr merged into one file that is two files again (a disk balancer, or a mover that copies instead of moving)."""
    when = f"{datetime.datetime.fromtimestamp(sp['at']):%Y-%m-%d}" if isinstance(sp, dict) and isinstance(sp.get("at"), (int, float)) else "an earlier day"
    return f"Merged on {when}, came apart again - something on the server copies files between disks; merging again won't stick until that stops."
def sentence(v):
    """The row's sentence. Whatever the verdict, a torrent on the file whose seeding clock looks reset is said once at the end (#50)."""
    said = _sentence(v); hs = _j(v, "holders") or ([_j(v, "client")] if _j(v, "client") else []); clock = clock_sentence(hs)
    return said + (" " + clock if clock and clock not in said else "")
def _sentence(v):
    code, size, twin = v["code"], human(v["size"]), v.get("twin")
    t = friendly_title(twin) if twin else ""
    ci = _j(v, "client"); hs = _j(v, "holders") or ([ci] if ci else []); unk = _j(v, "unknown") if v.get("kind", "download") == "download" else None
    tail = (" " + holders_sentence(hs, unk)) if (ci or unk or v.get("clients_known")) else ""
    au = v.get("auditarr") if isinstance(v.get("auditarr"), dict) else (json.loads(v["auditarr"]) if v.get("auditarr") else None)
    if code == "AUDITARR_BIN": return "In Auditarr's trash. Auditarr deletes it for good when its own keep time runs out, or puts it back if a re-download fails. Dedupearr leaves it alone and does not count it as library."
    if code == "LEFTOVER" and au: return f"A leftover: this download was imported into the library, and Auditarr has since rewritten the library file {t} (it {au['what']} on {au['when']}). The library keeps the rewritten file, so this download is only still needed for seeding. {size} to get back.{tail}"
    if code == "DUPLICATE_HEADER" and au: return f"Stored twice: the library file {t} and this download are the same video, except the first part of the file differs, because Auditarr changed the library copy (it {au['what']} on {au['when']}). Relinking would not be safe, because the torrent would put the old header back; the download is only still needed for seeding and can go once that is done. {size} to get back.{tail}"
    if code == "LEFTOVER": return f"A leftover from an upgrade: this download was imported into the library and the library has since moved on ({t} is what it keeps now). {size} to get back.{tail}"
    if code == "ORPHAN": return f"An orphan: no download client knows this file and no arr imported it. {size} to get back. Nothing holds it, so it can go now."
    if code == "DOWNLOADING": return f"Still downloading in {ci['client'] if ci else 'your download client'}. Nothing to judge yet; it is looked at again once it finishes."
    if code == "AWAITING_IMPORT":
        aq = v.get("queue") if isinstance(v.get("queue"), dict) else (json.loads(v["queue"]) if v.get("queue") else {}); app = (aq.get("app") or "your arr").capitalize()
        if aq.get("state") == "importBlocked": return f"Finished, but {app} cannot import it on its own" + (f" ({aq['why'].rstrip('.')})" if aq.get("why") else "") + f". Open {app}'s Activity queue and import it by hand or remove it there; Dedupearr leaves it alone."
        return f"Finished, and {app} is {IMPORT_WAIT.get(aq.get('state'), 'about to import it')}. Nothing to do; once it is in the library this download is judged like any other."
    if code == "SEEDING_ONLY": return f"Kept for seeding: {ci['client'] if ci else 'your client'} is seeding it and nothing in the library came from it" + (f" (it is {xk})" if (xk := extra_kind(v.get('path') or '')) else "") + ". Not counted as waste; it goes when you remove the torrent."
    if code == "EXTRA": return f"Not library material: the name says it is {extra_kind(v.get('path') or '') or 'an extra'}. The arrs never import such files, so it is neither waste nor something to decide. Keep it, or remove it in your download client when you no longer want it."
    if code == "REAL_COPY": return "One file with two names: the library and the download folder share it, so seeding costs no extra space."
    if code == "LINKED_SEED": return f"This is the download-folder name of the library file {t}. Same file, no extra space."
    if code == "LIBRARY_ONLY": return "One copy, in the library. Nothing to do."
    if code == "NOT_IN_PLEX_FOLDER": return ("In your library, but in a folder no Plex library looks in, so Plex never shows it. Add this folder to a Plex library, or move the file into a folder Plex already has, and it appears. No space is wasted; "
                                             + ("press Ignore if this folder is meant to stay out of Plex." if not v.get("skip_dir") else "if this folder is meant to stay out of Plex, add it to the folders to skip on the container." if group_locked("SKIP_DIRS") else "press Skip this folder if it is meant to stay out of Plex."))
    if code == "SKIPPED_LINK" and twin: return f"An arr imported this download into a folder you skipped (as {t}), so Dedupearr does not compare the two. It is not counted as waste and nothing is offered for it. Take the folder off the skip list and the next scan judges it again."
    if code == "SKIPPED_LINK": return "This download has another name the scan does not see, most likely in a folder you skipped, so removing it would free no space. It is not counted as waste and nothing is offered for it. Take the folder off the skip list and the next scan judges it again."
    if code == "NOT_IN_PLEX":
        xk = extra_kind(v.get("path") or ""); xk = xk if xk.startswith(("an extra", "an opening")) else ""   # only what Plex files under its film or show
        return ("In a folder Plex looks in, but Plex does not show this file. " + (f"The name says it is {xk}, which Plex does not list on its own, so that is expected. " if xk else "Usually Plex cannot match the name, or has not scanned since the file arrived. ")
                + "Rename it the way Plex expects, or run a library scan in Plex; once Plex lists it, this note goes away. No space is wasted.")
    if code == "LIBRARY_TWIN": return f"Two names inside the library share one file ({t} is the other). No space wasted."
    if code == "DUPLICATE_COPY" and isinstance(ap := _j(v, "apart"), dict): return f"Stored twice: the library file {t} and this download are two separate files with identical content, {size} each. {apart_sentence(ap)}{tail}"
    if code == "DUPLICATE_COPY": return f"Stored twice: the library file {t} and this download are two separate files with identical content. Making them one file again would free {size}." + ((" " + split_sentence(sp)) if (sp := _j(v, "split")) else "") + tail
    if code == "DUPLICATE_HEADER": return f"Stored twice: the library file {t} and this download are the same video, except the first part of the file differs. That usually means a tag or title was edited on one copy (Auditarr does this when it fixes audio languages). Relinking would not be safe, because the torrent would put the old header back; once seeding is done the download can go. {size} to get back.{tail}"
    if code == "LOOKALIKE": return f"Same size as {t} but different content, so not a duplicate. Worth a look if you expected one copy."
    if code == "DOWNLOAD_UNMATCHED" and is_usenet(ci) and ci.get("finished"):
        how = "marked it failed" if ci.get("state") == "failed" else "finished it" if ci.get("state") == "finished" else "lists it as " + str(ci.get("state") or "done").replace("/", ", ")
        if unk: return f"A usenet download nothing in the library matches and no arr imported: {ci['client']} {how}. Usenet does not seed; import it if you want it. {size} to decide on. {unknown_sentence(unk, True)}"
        return f"A usenet download nothing in the library matches and no arr imported: {ci['client']} {how}. Usenet does not seed, so nothing holds it; import it if you want it, otherwise it can go. {size} to decide on."
    if code == "DOWNLOAD_UNMATCHED" and unk: return f"Nothing in the library matches this download. It may be a leftover from an upgrade, an orphan, or something still seeding. {size} to decide on. {unknown_sentence(unk, bool(hs))}"
    if code == "DOWNLOAD_UNMATCHED": return f"Nothing in the library matches this download. It may be a leftover from an upgrade, an orphan, or something still seeding. Connect Sonarr or Radarr on the Setup tab and the next scan tells which. {size} to decide on."
    if code == "DOWNLOAD_OTHER_RELEASE": return f"Nothing identical in the library, but it holds a different release of the same title: {t}. If that one is the keeper, this download is a leftover from an upgrade and can go once seeding is done. {size} to get back.{tail}"
    if code == "BIN_OLD": return f"In a recycle bin longer than your {RECYCLE_DAYS}-day rule. Emptying it would free {size}."
    if code == "BIN_RECENT": return f"In a recycle bin, within your {RECYCLE_DAYS}-day rule. It will show up here when the rule runs out."
    return "Not inside a folder I recognise as library, downloads or a recycle bin. Name the folder in the settings and it will be judged on the next scan." + (" Or press Skip this folder to leave it alone." if v.get("skip_dir") and not group_locked("SKIP_DIRS") else "")

# -------------------------------------------------------------------------------------------------------------- fixes (phase 3)
FIXABLE = {"DUPLICATE_COPY": "relink", "DUPLICATE_HEADER": "remove", "DOWNLOAD_OTHER_RELEASE": "remove", "LEFTOVER": "remove", "ORPHAN": "bin", "BIN_OLD": "empty"}
def no_remove_call(ci):
    """A torrent in a client Dedupearr can read but cannot tell to forget a torrent (rTorrent, Transmission): moving its file would break the torrent."""
    return bool(ci) and not is_usenet(ci) and ckind(ci) not in REMOVE_READERS
def no_remove_sentence(ci):
    return f"Dedupearr can read {ci['client']} but cannot remove torrents from it yet, so this file stays where {ci['client']} expects it. Remove the torrent in {ci['client']} (keep its files) and the next scan offers the move."
def plan_fix(v):
    """The exact steps a fix would take for this file, in plain words, before anything is touched. Returns (kind, steps, frees) or (None, [reason], 0)."""
    code = v["code"]; ci = _j(v, "client"); hs = _j(v, "holders") or ([ci] if ci else [])
    kind = FIXABLE.get(code)
    if not kind: return None, ["Nothing to fix here: this file is fine or needs no change."], 0
    if (no := skip_refusal(v["path"], v.get("twin") if kind == "relink" else None)): return None, [no], 0   # #38: a skipped folder is never the source or the target of a fix
    if kind == "remove" and (_j(v, "skipped") or {}).get("how") == "torrent": return None, [SAY_SKIP_TORRENT_ROW], 0
    if (unk := _j(v, "unknown")) and v.get("kind", "download") == "download": return None, [unknown_sentence(unk, bool(hs))], 0   # #43: not known is not free; no fix, not even a plan
    if kind == "relink" and isinstance(ap := _j(v, "apart"), dict): return None, [apart_sentence(ap)], 0   # P4.2: never a fix across two disks
    if kind == "relink" and ci and not ci.get("finished"): return None, ["The client is still downloading this file, so it is left alone."], 0   # a relink keeps the client seeding, so it does not wait for the seeding rule
    if not v.get("removable", True) and kind == "remove": return None, [holders_sentence(hs)], 0
    if kind == "remove" and len({_hid(h) for h in hs}) > 1: return None, [shared_sentence(hs)], 0   # #44: removing one torrent would leave the other without its file
    if kind == "remove" and no_remove_call(ci): return None, [no_remove_sentence(ci)], 0   # P2.3: a torrent this app cannot remove keeps its file where the client expects it
    hold = f"{HOLDING_DIR}/{os.path.basename(v['path'])}"
    if kind == "relink": steps = ([split_sentence(_j(v, "split"))] if _j(v, "split") else []) + ["Compare both files byte for byte right before the change (a big file takes a few minutes).", f"Move this copy into the holding bin at {hold} (nothing is deleted).", f"Create a hardlink from the library file {friendly_title(v['twin'] or '')} at this download's name, so the client keeps seeding the same bytes.",
                                 "Confirm both names are now one file; if anything fails, put the copy back.", f"Keep the moved copy for {HOLD_DAYS} days, then delete it, unless you press Undo."]
    elif kind == "remove": steps = ([f"Ask {ci['client']} once more whether the torrent '{ci['name']}' is still past your seeding rule, then remove it there without deleting its files." if ci and not is_usenet(ci) else (f"It came from usenet and nothing seeds it; {ci['client']}'s history is left as it is." if ci else "No client holds this file, so there is nothing to tell a client.")]
                                    + [f"Move the file into the holding bin at {hold} (nothing is deleted).", f"Keep it for {HOLD_DAYS} days, then delete it, unless you press Undo."])
    elif kind == "bin": steps = [f"Move the file into the holding bin at {hold} (nothing is deleted).", f"Keep it for {HOLD_DAYS} days, then delete it, unless you press Undo."]
    else: steps = [f"The file has sat in its recycle bin longer than your {RECYCLE_DAYS}-day rule.", f"Move it into the holding bin at {hold} (nothing is deleted yet).", f"Keep it for {HOLD_DAYS} days, then delete it, unless you press Undo."]   # P3.4: no fix deletes directly, not even from a recycle bin
    return kind, steps, v.get("wasted") or 0

def record_action(c, mode, kind, path, detail, result, undo=None):
    c.execute("INSERT INTO action(ts,mode,kind,path,detail,result,undo) VALUES(?,?,?,?,?,?,?)", (time.time(), mode, kind, path, detail[:500], result[:500], json.dumps(undo) if undo else None)); c.commit()

# #31: every helper a fix uses that touches the disk: stat, open, move, link, unlink, lock, delete. The fix, hold, relink, remove, Put back and
# Delete all now requests hand each of them only a path that was first looked up in the scan's record (a file or verdict row, or the holding bin's
# own held row) and taken from that row; tests/disk_paths.py walks every caller from those requests and fails otherwise, or when one is missing here
DISK_HELPERS = ("os.stat", "os.lstat", "os.open", "os.close", "open", "os.rename", "os.link", "os.remove", "os.rmdir", "os.mkdir", "os.makedirs", "os.listdir",
                "os.path.exists", "os.path.lexists", "os.path.getsize", "os.path.isdir", "os.path.realpath", "os.getxattr",
                "lock_take", "lock_drop", "lock_holder", "_lock_marker", "_lock_read", "same_bytes", "tidy_holding")
# ------------------------------------------------------------------- the lock shared with Auditarr (P3.5): one marker per file, in a folder both apps can see
LOCK_DIR = _env("LOCK_DIR") or (SCAN_ROOTS[0].rstrip("/") + "/.fix-locks"); LOCK_STALE_H = float(_env("LOCK_STALE_H", "6") or 6); LOCK_APP = "Dedupearr"
_LOCKS = {}; _LOCKS_GUARD = threading.Lock()   # marker -> [the thread that holds it, how many times it took it]
class FileBusy(RuntimeError): pass
SAY_IN_FLIGHT = "This file is already being moved by an earlier press, so nothing was changed by this one; wait a moment for that one to finish"
IN_FLIGHT = {}; _FLIGHT_GUARD = threading.Lock()   # path -> [the thread that is changing the file right now, how many times it claimed it]
def flight_take(paths):
    """Claim every one of these files for this thread, or none: a second press on a file whose fix is under way is refused (raises FileBusy)
    before it looks at the disk. The same thread may claim a file again (a fix that calls the holding bin). Works with no lock folder too.
    Returns what to hand to flight_drop."""
    me = threading.get_ident(); paths = list(dict.fromkeys(paths))
    with _FLIGHT_GUARD:
        if any(IN_FLIGHT[p][0] != me for p in paths if p in IN_FLIGHT): raise FileBusy(SAY_IN_FLIGHT)
        for p in paths: IN_FLIGHT.setdefault(p, [me, 0])[1] += 1
    return paths
def flight_drop(paths):
    with _FLIGHT_GUARD:
        for p in paths or ():
            h = IN_FLIGHT.get(p)
            if h:
                h[1] -= 1
                if h[1] <= 0: IN_FLIGHT.pop(p, None)
def _lock_marker(path):
    """The marker is named after the file's number on the disk (its inode), not its name: two names of one file share one lock, and the two
    apps need not see the media under the same folder names."""
    try: return os.path.join(LOCK_DIR, f"{os.stat(path).st_ino}.lock")
    except (OSError, TypeError): return None
def _lock_read(marker):
    """(what the marker says, its age in seconds), or (None, 0) when there is no marker. A marker still being written reads as {}."""
    try: age = time.time() - os.stat(marker).st_mtime
    except OSError: return None, 0
    try:
        with open(marker) as fh: info = json.load(fh)
    except (OSError, ValueError): info = {}
    return (info if isinstance(info, dict) else {}), age
def _lock_theirs(info, age): return info is not None and age <= LOCK_STALE_H * 3600 and info.get("app") != LOCK_APP
def _lock_sentence(info): return f"{info.get('app') or 'Another app'} is working on this file right now ({info.get('what') or 'changing it'}), so nothing was changed; try again in a few minutes"
def lock_holder(path):
    """A sentence naming the other app that is changing this file right now, or '' when nobody is."""
    marker = _lock_marker(path)
    if not marker: return ""
    info, age = _lock_read(marker)
    return _lock_sentence(info) if _lock_theirs(info, age) else ""
def lock_take(path, what):
    """Mark the file as being changed by this app. Returns a token for lock_drop; raises FileBusy when the other app holds it.
    No lock folder (or a read-only one) means no lock: the fix runs as it did before."""
    marker = _lock_marker(path)
    if not marker: return None
    me = threading.get_ident()
    with _LOCKS_GUARD:
        if (h := _LOCKS.get(marker)):   # held by this app already: the same thread may take it again, another thread may not
            if h[0] != me: raise FileBusy(SAY_IN_FLIGHT)
            h[1] += 1; return marker
        for _ in (0, 1):
            try:
                if not os.path.isdir(LOCK_DIR): os.mkdir(LOCK_DIR)
                fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                info, age = _lock_read(marker)
                if _lock_theirs(info, age): raise FileBusy(_lock_sentence(info)) from None
                try: os.remove(marker)   # older than LOCK_STALE_H hours, or left behind by this app before a restart
                except OSError: pass
                continue
            except OSError: return None
            with os.fdopen(fd, "w") as fh: json.dump(dict(app=LOCK_APP, what=what, path=path, since=time.time()), fh)
            _LOCKS[marker] = [me, 1]; return marker
    raise FileBusy("Another app took this file at the same moment, so nothing was changed; try again in a minute")
def lock_drop(marker):
    if not marker: return
    with _LOCKS_GUARD:
        h = _LOCKS.get(marker)
        if h and h[1] > 1: h[1] -= 1; return
        _LOCKS.pop(marker, None)
        try: os.remove(marker)
        except OSError: pass
def lock_sweep():
    """At start-up: markers this app left behind when it was stopped mean nothing any more."""
    try: names = os.listdir(LOCK_DIR)
    except OSError: return 0
    n = 0
    for name in names:
        m = os.path.join(LOCK_DIR, name); info, age = _lock_read(m)
        if name.endswith(".lock") and info is not None and (info.get("app") == LOCK_APP or age > LOCK_STALE_H * 3600):
            try: os.remove(m); n += 1
            except OSError: pass
    return n
# ------------------------------------------------------------------------------------------------------- holding bin (P3.1)
SAY_WRITTEN = "the file was written to since the last scan, so nothing was moved; scan again and look at the row once more"
SAY_BIN_OTHER_DISK = "the holding bin is on another disk than the file, so moving would mean copying; nothing was moved. Set HOLDING_DIR inside the same share."
SAY_BIN_OTHER_MOUNT = ("the holding bin and the file are in two folders that were given to Dedupearr separately, and a file cannot go from one to the other without being copied; "
                       "nothing was moved. Give Dedupearr one folder that holds both, or set HOLDING_DIR inside the folder the file is in.")
SAY_PLACE_TAKEN = "a file now sits where the folder of its old place was, so it was not put back; nothing was moved. Move that file away first."
READ_ONLY_NOTE = "Dedupearr can only read your media folder (it is mounted read-only), so nothing was moved. To let fixes move files, mount the share read-write; dry runs work either way."
def hold_target(path, now):
    """Where a file waits in the holding bin: HOLDING_DIR/<day>/<its full path>, so two files with one name never collide and the way back is plain to see."""
    return os.path.join(HOLDING_DIR, time.strftime("%Y-%m-%d", time.localtime(now)), os.path.normpath(path).lstrip(os.sep))
def under_roots(path):
    n = os.path.normpath(path); return any(n.startswith(os.path.normpath(r) + os.sep) for r in SCAN_ROOTS) and not n.startswith(os.path.normpath(HOLDING_DIR) + os.sep)
SAY_LINKED = "a folder on the way to that file is now a link to another place, so nothing was moved; scan again and look at the row once more"
def plain_way(path, top=None):
    """Is this name still what it says once every link is followed? True only when the path lies below `top` (default: the scanned folder that
    holds it) and, resolved, is that same name below the resolved top: no folder on the way, and not the name itself, is a symbolic link, so
    the disk call that follows touches nothing outside the scanned folders or the holding bin. Asked right before each move, link and delete,
    as client_file() does for a torrent's other files; the scan never follows a link, but a folder can be swapped for one afterwards."""
    if not isinstance(path, str) or not path: return False
    if top is None: top = max((r for r in (x.rstrip("/") for x in SCAN_ROOTS) if r and path.startswith(r + "/")), key=len, default=None)
    top = (top or "").rstrip("/")
    if not top or not path.startswith(top + "/"): return False
    try: return os.path.realpath(path) == os.path.join(os.path.realpath(top), os.path.relpath(path, top))
    except (OSError, ValueError): return False
def held_top(orig, held):
    """The holding bin a held file went into, read off its own record (HOLDING_DIR may have been set to another folder since): held is
    <bin>/<day>/<the file's full old path>."""
    tail = os.sep + os.path.normpath(orig).lstrip(os.sep)
    return os.path.dirname(held[:-len(tail)]) if held.endswith(tail) and os.path.dirname(held[:-len(tail)]) not in ("", os.sep) else os.path.normpath(HOLDING_DIR)
def hold_file(c, path, kind, why, now=None, link_to=None):
    """Move one file into the holding bin after checking it is still the file the scan judged. Returns (code, obj). Nothing is ever deleted here.
    Refused while Auditarr is changing the same file. link_to (a relink): the library file takes the file's name in the same step."""
    if not under_roots(path): return 400, {"error": "that file is outside the folders Dedupearr scans"}
    if (no := skip_refusal(path, link_to)): return 409, {"error": no}   # #38: by name, before the lock looks at the disk (#30)
    f = c.execute("SELECT path FROM file WHERE path=?", (path,)).fetchone()   # the lock looks at the disk too, so it only ever gets a path the scan recorded (CodeQL #13)
    if not f: return 409, {"error": "the last scan has no record of that file, so nothing was moved; scan again and look at the row once more"}
    path = f["path"]; mine = tok = None; now = now or time.time()
    spot = bin_spot_take(os.path.dirname(hold_target(path, now)))   # QA round 6, LOW-3: the folder this move makes in the bin is not tidied away by another press
    try:   # QA round 8: the spot first, so a press that waits behind a slow tidy holds neither Auditarr's lock nor the in-flight claim meanwhile
        try: mine = flight_take([path]); tok = lock_take(path, "moving it to the holding bin")
        except FileBusy as e: return 409, {"error": str(e)}
        return _hold_file(c, path, kind, why, now, link_to)
    finally: lock_drop(tok); flight_drop(mine); bin_spot_drop(spot)   # QA round 7, LOW-2: the spot last, and dropping it never waits for a slow tidy, so neither keeps Auditarr's lock or the in-flight claim
MOVING = set()   # #47: held rows whose move this process is making right now; reconcile_holding never settles them under its feet
BIN_SPOTS = []; BIN_SPOTS_LOCK = threading.Lock()   # QA round 6, LOW-3: (folder in the holding bin, thread) for each move under way, from before its folder is made until its file is in it
_SPOTS_GUARD = threading.Lock()   # QA round 7, LOW-2: BIN_SPOTS_LOCK is held by a tidy through all its disk calls and by a press taking its spot; the list itself is read and changed under this short guard
def bin_spot_take(spot):
    spot = os.path.normpath(spot)   # QA round 7, LOW-1: tidy_holding compares normalised names; a HOLDING_DIR like /data//holding would never match otherwise
    with BIN_SPOTS_LOCK, _SPOTS_GUARD: BIN_SPOTS.append((spot, threading.get_ident()))   # never between a tidy's look and its rmdir
    return spot
def bin_spot_drop(spot):
    spot = os.path.normpath(spot)
    with _SPOTS_GUARD:   # QA round 7, LOW-2: never waits for a slow tidy; a spot dropped while one runs only lets it remove a folder this press no longer needs
        if (spot, threading.get_ident()) in BIN_SPOTS: BIN_SPOTS.remove((spot, threading.get_ident()))
def relink_tmp(orig, hid): return os.path.join(os.path.dirname(orig), f".dedupearr-relink-{hid}.tmp")   # the library's spare name, beside the download, for one step
def _hold_file(c, path, kind, why, now=None, link_to=None):
    now = now or time.time()
    if not under_roots(path): return 400, {"error": "that file is outside the folders Dedupearr scans"}
    f = c.execute("SELECT path, dev, ino, size, mtime FROM file WHERE path=?", (path,)).fetchone()   # only a file the scan itself recorded, and from here on the recorded path (CodeQL #3-#8)
    if not f: return 409, {"error": "the last scan has no record of that file, so nothing was moved; scan again and look at the row once more"}
    path = f["path"]
    if not plain_way(path) or (link_to and not plain_way(link_to)): return 409, {"error": SAY_LINKED}   # a folder swapped for a link since the scan: the file behind it is not the scan's
    try: st = os.lstat(path)
    except FileNotFoundError: return 409, {"error": "the file is no longer there; the next scan drops the row"}
    if not stat_regular(st): return 400, {"error": "that is not a plain file, so it is left alone"}
    if (st.st_dev, st.st_ino, st.st_size) != (f["dev"], f["ino"], f["size"]): return 409, {"error": "the file changed since the last scan, so nothing was moved; scan again and look at the row once more"}
    if st.st_mtime != f["mtime"]: return 409, {"error": SAY_WRITTEN}   # the same file number and size, but written to since: not the bytes the scan judged
    if SKIP_DIRS and st.st_nlink > c.execute("SELECT COUNT(*) FROM file WHERE dev=? AND ino=?", (st.st_dev, st.st_ino)).fetchone()[0] and st.st_dev in skip_devs():
        return 409, {"error": SAY_SKIP_HIDDEN}   # #38: a name the scan cannot see, perhaps in a skipped folder: what is true now, not last night
    dest = hold_target(path, now)
    if not plain_way(dest, HOLDING_DIR): return 409, {"error": "a folder inside the holding bin is a link to another place, so nothing was moved; remove that link and try again"}   # before any folder is made there
    if os.path.lexists(dest): return 409, {"error": "the holding bin already holds a file at that place; nothing was moved"}
    spot = os.path.dirname(dest)
    def no(code, msg): tidy_holding(spot); return code, {"error": msg}   # a move that is refused leaves no empty folders behind in the bin
    try:
        lt = os.lstat(link_to) if link_to else None
        top = spot
        while not os.path.lexists(top) and os.path.dirname(top) != top: top = os.path.dirname(top)   # the deepest folder on the way that is there already
        if os.stat(top).st_dev != st.st_dev: return 409, {"error": SAY_BIN_OTHER_DISK}   # asked before any folder is made in the bin
        os.makedirs(spot, exist_ok=True)
        if os.stat(spot).st_dev != st.st_dev: return no(409, SAY_BIN_OTHER_DISK)
        if not (plain_way(path) and plain_way(dest, HOLDING_DIR) and (not link_to or plain_way(link_to))): return no(409, SAY_LINKED)   # once more, right before the move
    except OSError as e:
        tidy_holding(spot)
        if e.errno in (30, 13, 1): return 409, {"error": READ_ONLY_NOTE}   # EROFS, EACCES, EPERM
        return 500, {"error": f"the move failed, nothing was changed: {e.strerror or e}"}
    # #47: the record is written before the file moves, marked 'moving'. A process that dies, or a database that is busy, between the move and
    # its record can then never leave a file in the bin that nothing records (no Put back, never deleted): reconcile_holding finishes or undoes the step
    row = {"orig": path, "held": dest, "dev": st.st_dev, "ino": st.st_ino, "link_ino": lt.st_ino if lt else None, "kind": kind, "at": now, "made": set()}   # made: the steps on the disk this call itself took
    try:
        if c.execute("SELECT 1 FROM held WHERE held=? AND restored IS NULL AND purged IS NULL AND (state IS NULL OR state='moving')", (dest,)).fetchone():   # another move, done or under way, owns that place in the bin
            return 409, {"error": "the holding bin already holds a file at that place; nothing was moved"}   # that move's folders: left as they are
        row["id"] = c.execute("INSERT INTO held(orig,held,size,dev,ino,at,kind,why,state,link_ino,mtime) VALUES(?,?,?,?,?,?,?,?,'moving',?,?)", (path, dest, st.st_size, st.st_dev, st.st_ino, now, kind, why[:300], row["link_ino"], st.st_mtime)).lastrowid
        MOVING.add(row["id"]); c.commit()   # marked as ours before anyone else can see the record, so a scan beside this never settles a move under way
    except sqlite3.Error as e: MOVING.discard(row.get("id")); _rollback(c); return no(503, f"the database is busy ({e}), so nothing was moved; try again in a minute")
    hid = row["id"]
    try:
        try:
            if link_to:   # link-then-rename (#47): the copy first gets a second name in the bin, then the library file takes the download's name in one step, so the name is never missing
                os.link(path, dest); row["made"].add("dest"); os.link(link_to, relink_tmp(path, hid)); os.rename(relink_tmp(path, hid), path)
            else: os.rename(path, dest); row["made"].add("dest")
        except OSError as e:
            res = _settle(c, row, finish=False)   # put back the half that happened: the file stays at its place, no extra name left in the bin
            if link_to and res == "undone" and e.errno in (30, 13, 1): return 409, {"error": READ_ONLY_NOTE}   # a download folder that cannot be written to: said as for every other kind of fix
            if link_to: return (409 if res == "undone" and e.errno == 18 else 500), {"error": ("The two files sit on different disks of the pool, and one file cannot have a name on two disks." if e.errno == 18 else f"The hardlink could not be made ({e.strerror or e}).") + (" The copy is back in its place; nothing was changed." if res == "undone" else " Part of it could not be put back; it is written on the About tab.")}
            if e.errno in (30, 13, 1): return 409, {"error": READ_ONLY_NOTE}   # EROFS, EACCES, EPERM
            if e.errno == 18 and res == "undone": return 409, {"error": SAY_BIN_OTHER_MOUNT}   # EXDEV although both showed one disk: two mounts of it (two -v of one share)
            return 500, {"error": f"the move failed, nothing was changed: {e.strerror or e}"}
        try: c.execute("UPDATE held SET state=NULL WHERE id=?", (hid,)); c.execute("DELETE FROM verdict WHERE path=?", (path,)); c.execute("DELETE FROM file WHERE path=?", (path,)); c.commit()
        except sqlite3.Error as e:   # the move happened but cannot be recorded as done: undo it, so nothing changed that the page does not know
            _rollback(c); res = _settle(c, row, finish=False)
            return 503, {"error": f"the database is busy ({e}), so the move was undone" + ("; nothing was changed. Try again in a minute." if res == "undone" else ". It is finished or undone on the next scan.")}
    finally: MOVING.discard(hid)
    record_action(c, "on", kind, path, why, f"moved to the holding bin; kept {HOLD_DAYS} days, Put back undoes it", {"held_id": hid})
    return 200, {"ok": True, "dry_run": False, "held_id": hid, "dest": dest, "frees": st.st_size, "frees_h": human(st.st_size),
                 "note": f"Moved to the holding bin. {human(st.st_size)} comes back after {HOLD_DAYS} days; Put back (Actions tab) undoes it until then."}
def stat_regular(st):
    import stat as _st; return _st.S_ISREG(st.st_mode)
def _rollback(c):
    try: c.rollback()
    except Exception: pass
def _settle(c, r, finish=True, say=True):
    """#47: a held row still marked 'moving'. Looks at the disk and either finishes the record (finish=True and the move is complete) or puts
    everything back the way it was: the file at its old name, no extra name left in the bin. A download name is never left missing, and the last name
    of a library file is never replaced. Returns 'done', 'undone' or 'lost'."""
    def ino(p):
        try: x = os.lstat(p)
        except OSError: return None
        return x.st_ino if stat_regular(x) and x.st_dev == r["dev"] else None
    orig, dest, copy, link = r["orig"], r["held"], r["ino"], r["link_ino"]; tmp = relink_tmp(orig, r["id"])
    if not (plain_way(orig) and plain_way(dest, held_top(orig, dest))):   # one of the two places is reached through a link now: nothing there is touched, the record stays
        note_error(f"holding bin: a move cut short was left alone for {orig}: a folder on the way to it or to its place in the bin is a link to another place"); return "lost"
    # QA round 6: a finished record's days in the bin count from now, as for a lost row found again: while it was 'moving' it was not in the
    # holding bin's list and nobody could put it back, so it is never deleted the day it first shows there
    done = ("UPDATE held SET state=NULL, note=?, at=? WHERE id=?", ("a move cut short (a restart or a busy database) was finished afterwards", max(r.get("at") or 0, time.time()), r["id"])); gone = ("DELETE FROM held WHERE id=?", (r["id"],))
    made = r.get("made")   # None: a record found after a restart, with only the disk and the other records to go by
    try: other = c.execute("SELECT 1 FROM held WHERE held=? AND id!=? AND restored IS NULL AND purged IS NULL AND (state IS NULL OR (state='moving' AND id<?))", (dest, r["id"], r["id"])).fetchone()
    except sqlite3.Error as e: _rollback(c); log(f"holding bin: could not look up who owns a place in the bin ({e}); the next start looks again"); return "lost"
    try:
        if link and ino(tmp) == link: os.remove(tmp)   # the library's spare name a relink made and had not used
        at_o, at_d = ino(orig), ino(dest)
        if (made is not None and "dest" not in made) or other: res, sql = "undone", gone   # the name in the bin is another move's, not this one's: this move never happened, so there is nothing of its own to undo
        elif at_d == copy and at_o == copy: os.remove(dest); res, sql = "undone", gone   # a second name of a file that never left its place
        elif at_d == copy and at_o is None:
            if finish and not link: res, sql = "done", done   # moved: only the record was missing
            else: os.rename(dest, orig); res, sql = "undone", gone   # back to its old name; a download name is never left missing
        elif at_d == copy and link and at_o == link:
            if finish or os.lstat(orig).st_nlink < 2: res, sql = "done", done   # relinked (or the library has no other name left: the copy stays in the bin, recorded)
            else: os.rename(dest, orig); res, sql = "undone", gone   # the copy takes its name back from the library's second name
        elif at_d == copy: res, sql = "done", done   # something new sits at the old name: the copy stays in the bin, recorded, and Put back waits for that place
        elif at_o == copy: res, sql = "undone", gone   # it never moved
        else: res, sql = "lost", ("UPDATE held SET state='lost', note=? WHERE id=?", ("a move cut short found the file at neither place, so it was left alone", r["id"]))
        if res == "undone": tidy_holding(os.path.dirname(dest))   # no empty folders left in the bin by a move that did not happen
    except OSError as e: note_error(f"holding bin: a move cut short could not be settled for {orig}: {e}"); return "lost"
    try: c.execute(*sql); (c.execute("DELETE FROM verdict WHERE path=?", (orig,)), c.execute("DELETE FROM file WHERE path=?", (orig,))) if res == "done" else None; c.commit()
    except sqlite3.Error as e: _rollback(c); log(f"holding bin: could not record how a cut-short move ended ({e}); the next start looks again")
    if res == "lost" and say: note_error(f"holding bin: a move cut short found {orig} at neither place; nothing was deleted")
    return res
SAY_LOST = {   # QA round 4, LOW-2: why a row marked 'lost' stays so; kept on the row and said on the About tab
    "old": "the record is from before Dedupearr wrote down a file's size and date, so it cannot tell whether the file is the one it was moving",
    "link": "a folder on the way to one of the two places is a link to another place",
    "both": "the same file has a name at both places",
    "other": "another record holds that place in the holding bin",
    "none": "no file with the recorded size and date is at either place",
    "read": "one of the two places could not be read"}
def _lost_again(c, r):
    """QA round 4, LOW-2: a held row marked 'lost' (a move cut short, and the file was at neither place by its file number, which is what a disk
    whose number changed over a restart looks like). Looked at again on every scan. The file at the held place with the recorded size and
    modified time is taken as the held file, and the row is a normal held row again; where the disk's number is still the recorded one, the
    file number must match too. The same file at its old place instead: the move never happened and the record is closed. Anything else stays
    'lost' with the reason on the row. No file is moved or deleted here. Returns ('done' | 'undone' | 'lost', reason)."""
    orig, dest = r["orig"], r["held"]
    def keep(why):
        try:
            if r["note"] != SAY_LOST[why]: c.execute("UPDATE held SET note=? WHERE id=? AND state='lost'", (SAY_LOST[why], r["id"])); c.commit()
        except sqlite3.Error: _rollback(c)
        return "lost", why
    if r["mtime"] is None or r["size"] is None: return keep("old")
    if not (plain_way(orig) and plain_way(dest, held_top(orig, dest))): return keep("link")
    def look(p):
        """-> the file's lstat when it is the recorded file by size, modified time and (on the recorded disk) file number; None when nothing is there; False otherwise."""
        try: x = os.lstat(p)
        except FileNotFoundError: return None
        if not stat_regular(x) or (x.st_size, x.st_mtime) != (r["size"], r["mtime"]): return False
        if x.st_dev == r["dev"] and x.st_ino != r["ino"]: return False   # the disk's number is the recorded one, so the file number has to be too
        return x
    try:
        at_d, at_o = look(dest), look(orig)
        if at_d and at_o and (at_d.st_dev, at_d.st_ino) == (at_o.st_dev, at_o.st_ino): return keep("both")
        if at_d:
            if c.execute("SELECT 1 FROM held WHERE held=? AND id!=? AND restored IS NULL AND purged IS NULL AND (state IS NULL OR state='moving')", (dest, r["id"])).fetchone(): return keep("other")
            same_disk = at_d.st_dev == r["dev"]   # on another disk number the file number of a relink's library file means nothing any more: Put back then never replaces what sits at the old place
            # its days in the bin count from now: while it was 'lost' nobody could see it or put it back, so the wait a person is promised starts when it is back on the page
            c.execute("UPDATE held SET state=NULL, dev=?, ino=?, link_ino=?, note=?, at=? WHERE id=? AND state='lost'", (at_d.st_dev, at_d.st_ino, r["link_ino"] if same_disk else None, "a move cut short was found again in the holding bin by its size and date", max(r["at"] or 0, time.time()), r["id"]))
            if at_o is None: c.execute("DELETE FROM verdict WHERE path=?", (orig,)); c.execute("DELETE FROM file WHERE path=?", (orig,))
            c.commit(); return "done", ""
        if at_o and at_d is None:
            c.execute("DELETE FROM held WHERE id=? AND state='lost'", (r["id"],)); c.commit(); tidy_holding(os.path.dirname(dest)); return "undone", ""   # it never moved
        return keep("none")
    except OSError: return keep("read")
    except sqlite3.Error as e: _rollback(c); log(f"holding bin: could not record what was found for a move cut short ({e}); the next scan looks again"); return "lost", "read"
def lost_moves(c):
    """The held rows still marked 'lost', for the About tab: each with its two places and what a person can do. Never purged, never deleted."""
    out = []
    for r in c.execute("SELECT * FROM held WHERE state='lost' AND restored IS NULL AND purged IS NULL ORDER BY at").fetchall():
        why = r["note"] if r["note"] in SAY_LOST.values() else SAY_LOST["none"]
        out.append({"id": r["id"], "orig": r["orig"], "held": r["held"], "size": r["size"], "at": r["at"],
                    "text": f"A move into the holding bin was cut short and Dedupearr left the file alone: {why}. Its old place: {r['orig']}. Its place in the holding bin: {r['held']}. "
                            "Look at both places. A file you find in the holding bin is yours to move back to its old place or to delete by hand; Dedupearr never deletes it, never counts its days and cannot put it back for you."})
    return out
SAY_UNSURE = ("left alone: its file number in the holding bin changed while it waited, and its record is from before Dedupearr wrote down a file's date, "
              "so Dedupearr cannot tell for sure that it is the file that went in; the About tab says what you can do")
def held_here(c, r, st):
    """QA round 7: is the file at a held row's place in the holding bin (st: its lstat) still the file that went in? 'same': its file number and
    size are the recorded ones. 'moved': its file number changed while it waited (the mover taking the bin between the cache and the array, or
    a remount, can do that) and its size and modified time are the recorded ones; the row takes the new numbers, so the next look is by file
    number again. 'unsure': the size fits and the file number does not, on a row from before the date was written down; Put back may go on
    (the file is at its own place in the bin), the purge never deletes it. 'other': anything else, never touched."""
    if not stat_regular(st) or st.st_size != r["size"]: return "other"
    if st.st_ino == r["ino"]: return "same"
    if r["mtime"] is None: return "unsure"
    if st.st_mtime != r["mtime"]: return "other"
    try:   # on another disk number the file number of a relink's library file means nothing any more: Put back then never replaces what sits at the old place
        cur = c.execute("UPDATE held SET dev=?, ino=?, link_ino=? WHERE id=? AND ino=?", (st.st_dev, st.st_ino, r["link_ino"] if st.st_dev == r["dev"] else None, r["id"], r["ino"]))
        if cur.rowcount == 1: c.execute("INSERT INTO kv(k,v) VALUES(?, '1') ON CONFLICT(k) DO UPDATE SET v=CAST(v AS INTEGER)+1", (REMATCHED_KEY,))   # NEX-1184, condition 3: counted with the row's change, in one step
        c.commit()
        if cur.rowcount == 1: log(f"holding bin: {r['held']} was matched again by its size and date; its disk and file number changed while it waited, from {r['dev']}/{r['ino']} to {st.st_dev}/{st.st_ino}")   # NEX-1184, condition 3
    except sqlite3.Error as e: _rollback(c); log(f"holding bin: could not write down the new disk and file number of {r['held']} (from {r['dev']}/{r['ino']} to {st.st_dev}/{st.st_ino}): {e}; the next look matches it again")
    return "moved"
REMATCHED_KEY = "held_rematched"   # NEX-1184, condition 3: how many held files were matched again by size and date after their file number changed (kv, kept over restarts)
def rematched_held(c):
    """NEX-1184, condition 3: the About tab's line for the held files matched again by their size and date, or None while there are none."""
    try: n = int(kv_get(c, REMATCHED_KEY) or 0)
    except (TypeError, ValueError): n = 0
    if n <= 0: return None
    return {"level": "ok", "text": f"{n} {'file' if n == 1 else 'files'} in the holding bin {'was' if n == 1 else 'were'} known again by {'its' if n == 1 else 'their'} size and date after {'its' if n == 1 else 'their'} file number changed while {'it' if n == 1 else 'they'} waited "
                                   "(on Unraid the mover or a remount can do that). Each is written in the log with its old and new numbers."}
def unsure_held(c):
    """QA round 7: the held rows the purge left alone because their file could not be told for sure (held_here: 'unsure'), for the About tab."""
    return [{"id": r["id"], "orig": r["orig"], "held": r["held"],
             "text": "A file in the holding bin needs a look. Dedupearr keeps it, both when its days run out and when you press Delete all now: its file number changed while it waited (the mover or a remount can do that), "   # QA round 8, LOW-4: Delete all now leaves it too
                     f"and its record is from before Dedupearr wrote down a file's date, so Dedupearr cannot tell for sure that it is the file that went in. Its place in the holding bin: {r['held']}. Its old place: {r['orig']}. "
                     "Put back (Actions tab) still returns it while its size is the one written down; or look at it and delete it by hand."}
            for r in c.execute("SELECT * FROM held WHERE restored IS NULL AND purged IS NULL AND state IS NULL AND note=? ORDER BY at", (SAY_UNSURE,)).fetchall()]
def reconcile_holding(c):
    """#47: on start and before each scan, settle every move that was cut short between writing its record and marking it done."""
    out = {}; fresh = set()   # fresh: the records this call itself looked at as 'moving'
    SAID = {"done": "the file is in the holding bin; Put back returns it", "undone": "the file is back at its old place", "lost": "the file could not be found for sure; left alone"}
    for r in c.execute("SELECT * FROM held WHERE state='moving'").fetchall():
        if r["id"] in MOVING: continue   # this process is making that move right now
        info, age = _lock_read(os.path.join(LOCK_DIR, f"{r['ino']}.lock"))
        if info is not None and info.get("app") == LOCK_APP and age <= LOCK_STALE_H * 3600: continue   # another run of this app holds the file: its move is under way (a restart sweeps these first)
        now_ = c.execute("SELECT state FROM held WHERE id=?", (r["id"],)).fetchone()
        if not now_ or now_["state"] != "moving": continue   # finished or settled since the list was read
        res = _settle(c, dict(r), say=False); fresh.add(r["id"])
        if res != "lost": out[res] = out.get(res, 0) + 1; record_action(c, "on", "settle", r["orig"], "a move into the holding bin was cut short", SAID[res])
    for r in c.execute("SELECT * FROM held WHERE state='lost' AND restored IS NULL AND purged IS NULL").fetchall():   # QA round 4, LOW-2: looked at again on every scan, never deleted
        if r["id"] in MOVING: continue
        res, why = _lost_again(c, r)
        if res == "lost" and r["id"] not in fresh: continue   # said when it was first found; from then on it is listed on the About tab
        out[res] = out.get(res, 0) + 1
        if res == "lost": note_error(f"holding bin: a move cut short was left alone for {r['orig']}: {SAY_LOST[why]}; nothing was deleted, and it is listed on the About tab")
        record_action(c, "on", "settle", r["orig"], "a move into the holding bin was cut short", SAID[res])
    for r in c.execute("SELECT * FROM held WHERE state='moving'").fetchall():   # still 'moving' after a look: a link on the way, or a disk or database that did not answer; the next scan looks again
        if r["id"] in fresh: out["lost"] = out.get("lost", 0) + 1; record_action(c, "on", "settle", r["orig"], "a move into the holding bin was cut short", SAID["lost"])
    if out: log("holding bin: moves cut short settled: " + ", ".join(f"{n} {k}" for k, n in out.items()))
    return out
def restore_held(c, hid):
    """Put a held file back where it was. Refuses when its old place is taken or the file in the bin is not the one that went in,
    or while Auditarr is changing the file that sits at its old place (after a relink that is the library file)."""
    r = c.execute("SELECT orig FROM held WHERE id=?", (hid,)).fetchone(); mine = tok = None
    try: mine = flight_take([r["orig"]]) if r else None; tok = lock_take(r["orig"], "putting a file back from the holding bin") if r else None
    except FileBusy as e: flight_drop(mine); return 409, {"error": str(e)}
    try: return _restore_held(c, hid)
    finally: lock_drop(tok); flight_drop(mine)
def _restore_held(c, hid):
    r = c.execute("SELECT * FROM held WHERE id=?", (hid,)).fetchone()
    if not r: return 404, {"error": "nothing like that in the holding bin"}
    if r["restored"]: return 409, {"error": "already put back"}
    if r["purged"]: return 409, {"error": f"its {HOLD_DAYS} days ran out and it was deleted; it cannot come back"}
    if r["state"] == "lost": return 409, {"error": "its move into the holding bin was cut short and Dedupearr could not find the file for sure, so nothing was moved; the About tab says where to look"}
    if r["state"]: return 409, {"error": "its move into the holding bin was cut short and is settled on the next scan; nothing was moved"}   # #47
    if not any(r["orig"].startswith(x.rstrip("/") + "/") for x in SCAN_ROOTS if x.rstrip("/")): return 409, {"error": "its old place is outside the folders Dedupearr scans now, so it was not put back; nothing was moved"}
    if not plain_way(r["orig"]): return 409, {"error": "a folder on the way to its old place is now a link to another place, so it was not put back; nothing was moved"}
    try: fd, name = bin_dir_open(held_top(r["orig"], r["held"]), r["held"])   # QA round 8, LOW-1: Put back looks at and moves the file through this folder
    except FileNotFoundError: return 409, {"error": "the file is no longer in the holding bin (someone moved it by hand)"}
    except (OSError, ValueError) as e:
        if isinstance(e, ValueError) or e.errno == 20: return 409, {"error": "a folder inside the holding bin is a link to another place, so the file was left where it is; nothing was moved"}   # ENOTDIR
        return 500, {"error": f"putting it back failed, nothing was changed: {e.strerror or e}"}
    try: out = _put_back(c, r, fd, name)
    finally: os.close(fd)
    if out[0] != 200: return out
    match = out[1]
    c.execute("UPDATE held SET restored=? WHERE id=?", (time.time(), hid)); c.execute("DELETE FROM merged WHERE held_id=?", (hid,)); c.commit(); tidy_holding(os.path.dirname(r["held"]))   # #49: undone on purpose is not 'came apart'
    unsure = ("Its file number in the holding bin had changed while it waited (the mover or a remount can do that), and its record is from before Dedupearr wrote down a file's date, "
              "so it was known by its size and its place in the holding bin only. ") if match == "unsure" else ""
    record_action(c, "on", "undo", r["orig"], f"put back from the holding bin (held {datetime.datetime.fromtimestamp(r['at']):%Y-%m-%d %H:%M})", "back in its old place; " + ("known by its size and its place in the holding bin only; " if unsure else "") + "the next scan judges it again")
    return 200, {"ok": True, "note": "Put back in its old place. " + unsure + "The next scan judges it again.", **({"magnet": r["magnet"]} if r["magnet"] else {})}   # #24: the page still offers the link once the row has left the bin
SAY_SOMETHING_NEW = "something new already sits at its old place, so nothing was moved; move that away first"
SAY_SAME_FILE = ("the file in the holding bin and the file at its old place are one and the same file with two names (a tool that hardlinks duplicates can do that), "
                 "so there is nothing to put back; nothing was moved and it stays listed here. Deleting its name in the holding bin does not delete the file at its old place.")
NO_HARDLINKS = (18, 1, 38, 95, 31)   # EXDEV, EPERM, ENOSYS, EOPNOTSUPP, EMLINK: this share makes no hard links (an Unraid share can be set so)
def _put_back_failed(e):
    if e.errno in (17, 20): return 409, {"error": SAY_PLACE_TAKEN}   # EEXIST, ENOTDIR: a folder on the way to its old place is a file now
    return (409, {"error": READ_ONLY_NOTE}) if e.errno in (30, 13, 1) else (500, {"error": f"putting it back failed, nothing was changed: {e.strerror or e}"})
def _put_back(c, r, fd, name):
    """Put back's look and move, once the file's folder in the holding bin is open (fd, from bin_dir_open). Returns (200, held_here's match) when the
    file is at its old place and no longer in the bin, else (code, obj) to answer with. QA round 8: the file is linked to its old place and then
    its name in the bin removed, so a file that comes to the old place after the look is never replaced (LOW-2); a share without hard links
    moves it as before, right after one more look. A file that is one and the same as the one at its old place is never called put back (LOW-3)."""
    try: st = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError: return 409, {"error": "the file is no longer in the holding bin (someone moved it by hand)"}
    match = held_here(c, r, st)   # QA round 7: the file number alone no longer decides; 'unsure' is the recorded size at the recorded place inside the bin (bin_dir_open above)
    if match == "other": return 409, {"error": "the file in the holding bin is not the one that went in, so it is left alone"}
    if match != "same" and st.st_dev != r["dev"]: r = dict(r, link_ino=None)   # another disk number: a relink's library file is no longer known by its number, so what sits at the old place is never replaced (held_here wrote the same on the row)
    so = None
    if os.path.lexists(r["orig"]):
        so = os.lstat(r["orig"])   # a relink left a hardlink to the library file here; it may be replaced only while the library still holds the same file under another name
        if (so.st_dev, so.st_ino) == (st.st_dev, st.st_ino): return 409, {"error": SAY_SAME_FILE}   # QA round 8, LOW-3: two names of one file; a rename between them does nothing
        if not (r["kind"] == "relink" and r["link_ino"] and stat_regular(so) and (so.st_ino, so.st_size) == (r["link_ino"], r["size"]) and so.st_nlink >= 2):
            return 409, {"error": SAY_SOMETHING_NEW}
    try: os.makedirs(os.path.dirname(r["orig"]), exist_ok=True)
    except OSError as e: return _put_back_failed(e)
    try:
        if so is not None:   # a relink: the library's second name is replaced on purpose, in one step, so a client never finds the name missing
            now_o = os.lstat(r["orig"])
            if (now_o.st_dev, now_o.st_ino) != (so.st_dev, so.st_ino): return 409, {"error": SAY_SOMETHING_NEW}   # QA round 8, LOW-2: changed since the look above
            os.rename(name, r["orig"], src_dir_fd=fd)
        else:
            try: os.link(name, r["orig"], src_dir_fd=fd, follow_symlinks=False)   # QA round 8, LOW-2: a link never replaces what came to the old place since the look above
            except FileExistsError: return 409, {"error": SAY_SOMETHING_NEW}
            except OSError as e:
                if e.errno not in NO_HARDLINKS: raise
                if os.path.lexists(r["orig"]): return 409, {"error": SAY_SOMETHING_NEW}   # no hard links here: moved as before, right after one more look
                os.rename(name, r["orig"], src_dir_fd=fd)
            else:
                try: os.remove(name, dir_fd=fd)   # the file's name in the bin; it keeps the one at its old place
                except FileNotFoundError: pass
                except OSError as e:   # the file has a name at both places now: the new one is taken away again, so nothing changed
                    try:
                        x = os.lstat(r["orig"])
                        if (x.st_dev, x.st_ino) == (st.st_dev, st.st_ino): os.remove(r["orig"])
                    except OSError as e2:
                        note_error(f"holding bin: putting back {r['orig']} left one file with a name at its old place and one in the holding bin ({e}; {e2}); nothing was deleted")
                        return 500, {"error": "putting it back stopped half way: the file has a name at its old place and one in the holding bin (one file, not a copy); nothing was deleted, and it is written on the About tab"}
                    return _put_back_failed(e)
    except OSError as e: return _put_back_failed(e)
    try:   # QA round 8, LOW-3: still in the bin, as the same file as at its old place, means the rename did nothing
        b2, o2 = os.stat(name, dir_fd=fd, follow_symlinks=False), os.lstat(r["orig"])
        if (b2.st_dev, b2.st_ino) == (o2.st_dev, o2.st_ino): return 409, {"error": SAY_SAME_FILE}
    except OSError: pass
    return 200, match
def scan_rows(c, path):
    """What the last scan wrote down about one file (its file record and its verdict), read right before a fix moves it."""
    return {t: dict(r) for t, r in (("file", c.execute("SELECT * FROM file WHERE path=?", (path,)).fetchone()), ("verdict", c.execute("SELECT * FROM verdict WHERE path=?", (path,)).fetchone())) if r}
def put_back_now(c, hid, was):
    """A fix that could not finish puts its file straight back. Once the file is at its old place again, and is still the file the scan saw,
    its row returns to the page as it was (`was`, from scan_rows), so the fix can be pressed again without a new scan; every check of the fix
    runs again on that press. Anything else is left for the next scan. Returns restore_held's answer."""
    code, obj = restore_held(c, hid); f = was.get("file")
    if code != 200 or not f: return code, obj
    try: st = os.lstat(f["path"]); same = stat_regular(st) and (st.st_dev, st.st_ino, st.st_size, st.st_mtime) == (f["dev"], f["ino"], f["size"], f["mtime"])
    except OSError: same = False
    if not same: return code, obj
    try:
        for t in ("file", "verdict"):
            if (r := was.get(t)): c.execute(f"INSERT OR IGNORE INTO {t}({','.join(r)}) VALUES({','.join('?' * len(r))})", list(r.values()))   # t and the column names are the table's own
        c.commit()
    except sqlite3.Error as e: _rollback(c); log(f"holding bin: {f['path']} was put back, but its row could not be written again ({e}); the next scan lists it")
    return code, obj
def tidy_holding(d):
    """Remove empty folders the holding bin made, never the bin itself. Never through a link (QA round 6, LOW-2): each folder on the way down
    from the bin is opened without following one, so a folder inside the bin swapped for a link to another place stops the tidy there and
    nothing outside the bin is removed. Never a folder that a move under way in another press is about to put its file in (LOW-3)."""
    top = os.path.normpath(HOLDING_DIR); d = os.path.normpath(d) if d else ""; me = threading.get_ident()
    with BIN_SPOTS_LOCK:
        while d.startswith(top + os.sep):
            with _SPOTS_GUARD:   # QA round 7, LOW-2: the list itself under its own short guard, so a press that is done can drop its spot meanwhile
                if any(t != me and (s == d or s.startswith(d + os.sep)) for s, t in BIN_SPOTS): return   # LOW-3: that press made it, or is about to use it
            names = os.path.relpath(d, top).split(os.sep)
            try:
                fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    for name in names[:-1]: nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd); os.close(fd); fd = nxt   # a link on the way: refused here
                    os.rmdir(names[-1], dir_fd=fd)   # rmdir never follows a link in the last name either
                finally: os.close(fd)
            except OSError: return
            d = os.path.dirname(d)
BIN_WALK = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW   # QA round 8, LOW-1: how each folder below the holding bin is opened: never through a link
def bin_dir_open(top, path):
    """QA round 8, LOW-1: the folder that holds `path`, opened from the holding bin `top` down one folder at a time without following a link (as
    tidy_holding walks), and the file's own name in it. The look at the file and the delete or move that follow all go through this one folder,
    so a folder inside the bin swapped for a link, before the look or between the look and the delete, can never lead them outside the bin.
    The caller closes the folder. Raises FileNotFoundError when a folder on the way is gone, NotADirectoryError when one is a link or not a
    folder, ValueError when path is not inside top."""
    top = os.path.normpath(top); path = os.path.normpath(path)
    if not path.startswith(top + os.sep): raise ValueError("not inside the holding bin")
    names = os.path.relpath(path, top).split(os.sep)
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in names[:-1]: nxt = os.open(name, BIN_WALK, dir_fd=fd); os.close(fd); fd = nxt
    except BaseException: os.close(fd); raise
    return fd, names[-1]
SAY_BIN_LINKED_ROW = "left alone: a folder inside the holding bin is a link to another place"
SAY_PURGE_BUSY = ("the holding bin is already being emptied (another press of Delete all now, or the nightly scan's clean-up), so nothing was deleted by this press; "
                  "wait a moment, then reload the page")
SAY_PURGE_IN_FLIGHT = "left alone this time: a Put back or a fix was working on this file at that moment; the next purge looks again"
PURGE_LOCK = threading.RLock()   # QA round 8, LOW-5: one purge at a time (Delete all now, the nightly scan's); ui_purge holds it from its first look at the list to its answer
PURGE_WAIT = 600   # seconds the nightly scan's purge waits for a Delete all now still running before it skips this time (QA round 8, LOW-5)
class PurgeBusy(RuntimeError): pass
def purge_holding(c, now=None, everything=False, only=None, wait=None):
    """Delete what has waited HOLD_DAYS in the holding bin, but only a file that is still the one that went in. Returns (files, bytes).
    everything=True is 'Delete all now' on the Actions tab: every file the bin listed when it was pressed goes at once, its days left or not.
    only: the ids of the rows that list showed (ui_purge reads them first); without it, everything=True takes the rows listed right before the
    reconcile below. A row that reconcile brings into the list (a move cut short, finished; a lost row found again) was not on it: it is not
    deleted by this press and waits its days (QA round 6, MEDIUM-1).
    wait (QA round 8, LOW-5): one purge runs at a time; how many seconds to wait for one already running (None: as long as it takes, 0: not at
    all). Raises PurgeBusy when it is still running after that."""
    if not (PURGE_LOCK.acquire(blocking=False) if wait == 0 else PURGE_LOCK.acquire(timeout=-1 if wait is None else wait)): raise PurgeBusy(SAY_PURGE_BUSY)
    try: return _purge_holding(c, now, everything, only)
    finally: PURGE_LOCK.release()
def _purge_holding(c, now, everything, only):
    now = now or time.time(); n = b = 0
    if everything and only is None: only = {r["id"] for r in c.execute("SELECT id FROM held WHERE restored IS NULL AND purged IS NULL AND state IS NULL")}
    reconcile_holding(c)
    for r in c.execute("SELECT * FROM held WHERE restored IS NULL AND purged IS NULL AND state IS NULL AND at < ?", (now + 1 if everything else now - HOLD_DAYS * 86400,)).fetchall():
        if only is not None and r["id"] not in only: continue   # MEDIUM-1: not in the list the press was made on
        try: mine = flight_take([r["orig"]])   # QA round 8, LOW-5: claimed as Put back and a fix claim it, so the purge never acts on a file one of them is moving right now
        except FileBusy: c.execute("UPDATE held SET note=? WHERE id=?", (SAY_PURGE_IN_FLIGHT, r["id"])); continue
        try:
            r = c.execute("SELECT * FROM held WHERE id=? AND restored IS NULL AND purged IS NULL AND state IS NULL", (r["id"],)).fetchone()   # QA round 8, LOW-5: read again under the claim
            if not r: continue   # put back (or settled) since the list was read: no longer this purge's to delete
            try: fd, name = bin_dir_open(held_top(r["orig"], r["held"]), r["held"])   # QA round 8, LOW-1: the purge's look and delete go through this folder
            except FileNotFoundError: c.execute("UPDATE held SET purged=?, note=? WHERE id=?", (now, "already gone from the bin", r["id"])); continue
            except (OSError, ValueError) as e:
                if isinstance(e, ValueError) or e.errno == 20: c.execute("UPDATE held SET note=? WHERE id=?", (SAY_BIN_LINKED_ROW, r["id"])); continue   # ENOTDIR: a folder on the way is a link (or not a folder)
                note_error(f"holding bin: could not open the folder of {r['held']}: {e}"); continue
            try:
                try: st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError: c.execute("UPDATE held SET purged=?, note=? WHERE id=?", (now, "already gone from the bin", r["id"])); continue
                match = held_here(c, r, st)   # QA round 7: a file whose number changed while it waited is still matched by its size and date
                if match == "other": c.execute("UPDATE held SET note=? WHERE id=?", ("left alone: not the file that went in", r["id"])); continue
                if match == "unsure": c.execute("UPDATE held SET note=? WHERE id=?", (SAY_UNSURE, r["id"])); continue   # never deleted on its size alone; said on the About tab
                try: os.remove(name, dir_fd=fd)   # QA round 8, LOW-1: in the folder looked at, never through a link swapped in since
                except OSError as e: note_error(f"holding bin: could not delete {r['held']}: {e}"); continue
            finally: os.close(fd)
            c.execute("UPDATE held SET purged=? WHERE id=?", (now, r["id"])); n += 1; b += r["size"]; tidy_holding(os.path.dirname(r["held"]))
            record_action(c, "on", "purge", r["orig"], "you emptied the holding bin" if everything else f"{HOLD_DAYS} days in the holding bin ran out", f"deleted, {human(r['size'])} back")
        finally: flight_drop(mine)
    c.commit()
    if n: log(f"holding bin: {n} file(s) deleted by 'Delete all now', {human(b)} back" if everything else f"holding bin: {n} file(s) past {HOLD_DAYS} days deleted, {human(b)} back")
    return n, b
SAY_PURGE_IDS = "this page does not say which files it showed (a page from an older version, or a script), so nothing was deleted; reload the page and press Delete all now again"
def ui_purge(c, sure, ids=None):
    """POST /api/purge: empty the holding bin now. This is the one button that deletes, so it needs sure=true and never runs beside a scan. Returns (code, obj).
    ids (QA round 7, MEDIUM-1): the rows the page showed when the person pressed; the page's list can be hours old. Only a row in that list and in
    the bin's list as the press comes in is deleted. A request without them deletes nothing: the server cannot tell what the person saw."""
    if sure is not True: return 400, {"error": "this deletes every file in the holding bin for good; send sure=true to say you mean it"}
    if not isinstance(ids, list) or not all(type(i) is int for i in ids): return 400, {"error": SAY_PURGE_IDS}
    if SCANNING["on"]: return 409, {"error": "a scan is running; try again in a minute, so nothing is deleted while the scan reads the disk"}
    if not PURGE_LOCK.acquire(blocking=False): return 409, {"error": SAY_PURGE_BUSY}   # QA round 8, LOW-5: one purge at a time; held from the first look at the list to the answer
    try:
        listed = {i["id"] for i in holding(c)["items"]}   # QA round 6, MEDIUM-1: what the bin lists as the press comes in
        shown = listed & set(ids)   # QA round 7, MEDIUM-1: and what the page showed; nothing else is deleted by it
        if not listed: return 200, {"ok": True, "done": 0, "frees": 0, "frees_h": human(0), "left": 0, "note": "The holding bin is already empty."}
        n, b = purge_holding(c, everything=True, only=shown, wait=0) if shown else (0, 0); after = holding(c)["items"]; left = sum(1 for i in after if i["id"] in shown)
        unseen = sum(1 for i in after if i["id"] in listed - shown); new = len(after) - left - unseen
        note = f"Deleted {n} file{'s' if n != 1 else ''} from the holding bin for good. {human(b)} is free again." if n else "Nothing was deleted."
        if left: note += f" {left} {'was' if left == 1 else 'were'} left alone; the reason is on each row."
        if unseen:
            one = unseen == 1
            note += (f" {unseen} {'file' if one else 'files'} in the holding bin {'was' if one else 'were'} not on your page ({'it' if one else 'they'} came in after the page last loaded),"
                     f" so {'it was' if one else 'they were'} not deleted and {'waits its' if one else 'wait their'} {HOLD_DAYS} days. Reload the page to see {'it' if one else 'them'}.")
        if new: note += (f" {new} more {'file' if new == 1 else 'files'} came into the holding bin while it was emptied. {'It was' if new == 1 else 'They were'} not in the list you emptied,"
                         f" so {'it was' if new == 1 else 'they were'} not deleted and {'waits its' if new == 1 else 'wait their'} {HOLD_DAYS} days.")
        return 200, {"ok": True, "done": n, "frees": b, "frees_h": human(b), "left": left, "note": note}
    finally: PURGE_LOCK.release()
def holding(c, now=None):
    now = now or time.time(); out = []
    for r in c.execute("SELECT * FROM held WHERE restored IS NULL AND purged IS NULL AND state IS NULL ORDER BY at DESC").fetchall():
        left = max(0.0, HOLD_DAYS - (now - r["at"]) / 86400)
        out.append({"id": r["id"], "orig": r["orig"], "title": friendly_title(r["orig"]), "size": r["size"], "size_h": human(r["size"]), "kind": r["kind"], "why": r["why"],
                    "when": datetime.datetime.fromtimestamp(r["at"]).isoformat(timespec="minutes"), "days_left": round(left, 1), "note": r["note"] or "", "torrent": _j(dict(r), "torrent"), "magnet": r["magnet"] or ""})
    return {"items": out, "bytes": sum(i["size"] for i in out), "bytes_h": human(sum(i["size"] for i in out)), "days": HOLD_DAYS, "dir": HOLDING_DIR}

REMOVE_READERS = {"Deluge": lambda: read_deluge(), "qBittorrent": lambda: read_qbit()}   # the kinds of client Dedupearr can tell to forget a torrent
def torrent_ref(t):
    """D5: which torrent in which client, kept with a file in the holding bin: the client's name, kind and identity, the torrent's id and name."""
    return json.dumps({k: t.get(k) for k in ("client", "kind", "cid", "id", "name")})
def magnet_link(t, given=None, trackers=()):
    """#24: the magnet link of a torrent that leaves with a held file. The client's own link when it gives one for this info-hash; otherwise one
    built from the info-hash and the name, with trackers only when the client reported them. None when the torrent has no info-hash to go by."""
    h = str((t or {}).get("id") or "").strip()
    if re.fullmatch(r"[0-9a-fA-F]{40}", h): xt = "urn:btih:" + h.lower()
    elif re.fullmatch(r"[0-9a-fA-F]{64}", h): xt = "urn:btmh:1220" + h.lower()   # a v2-only torrent: its SHA-256 as a multihash
    elif re.fullmatch(r"[A-Za-z2-7]{32}", h): xt = "urn:btih:" + h.upper()
    else: return None
    if isinstance(given, str) and given.startswith("magnet:?") and h.lower() in given.lower() and len(given) <= 8000: return given
    return "magnet:?xt=" + xt + ("&dn=" + urllib.parse.quote(str(t["name"]), safe="") if t.get("name") else "") + "".join("&tr=" + urllib.parse.quote(u, safe="") for u in trackers if isinstance(u, str) and u)
def torrent_magnet(t, cfg=None):
    """#24: read only, right before a torrent is removed: ask its client for the torrent's magnet link (qBittorrent) or trackers (Deluge). Nothing
    is ever added to a client. A client that does not answer still leaves a link built from the info-hash and the name."""
    given, trackers = None, []
    try:
        if ckind(t) == "qBittorrent":
            base, cj = qbit_session(cfg); h = str(t.get("id") or "").lower()
            given = next((x.get("magnet_uri") for x in http_json(base + "/torrents/info?hashes=" + urllib.parse.quote(h), cj=cj) or [] if isinstance(x, dict) and str(x.get("hash") or "").lower() == h), None)
        elif ckind(t) == "Deluge":
            st = deluge_session(cfg)("core.get_torrent_status", [t["id"], ["trackers"]]) or {}
            trackers = [x.get("url") for x in st.get("trackers") or [] if isinstance(x, dict)]
    except Exception as e: log(f"magnet link: {t.get('client')} did not give one ({e}); it is built from the info-hash")
    return magnet_link(t, given, trackers)
def client_remove(ci, cfg=None):
    """Tell the client to forget one torrent and keep its files (the file itself is already in the holding bin). cfg: the address that was just asked."""
    if ckind(ci) == "Deluge":
        if deluge_session(cfg)("core.remove_torrent", [ci["id"], False]) is False: raise RuntimeError(f"{ci['client']} refused to remove the torrent")
    elif ckind(ci) == "qBittorrent":
        base, cj = qbit_session(cfg); http_json(base + "/torrents/delete", {"hashes": ci["id"], "deleteFiles": "false"}, cj=cj, form=True)
    else: raise RuntimeError(f"no remove call for {ci['client']}")
class NotNow(Exception): pass   # the clients cannot say right now whether a file is free; the sentence says why and that nothing was changed
def ask_clients_now():
    """#43: right before a file in the download folders moves, ask every client again, live: the ones set here and the ones the arrs switch on
    now, plus every one the last scan asked (remembered across a restart, #46), not only the one named on the row. D5: every client by its
    identity, so a second qBittorrent is asked too. Any of them not answering, answering in folders Dedupearr cannot see (#45), or a switched-on
    client Dedupearr cannot read means nothing moves (raises NotNow).
    -> {"holders": {path: [holder]}, "unseen_files", "unseen_dirs": {name: client}, "cfg": {cid: the settings that client was asked with}}"""
    arr_down = []; found = read_arr_clients(arr_down); read, soft, _ = plan_clients(found, CLIENTS)
    why = [w for w, _ in unread_clients(found, read)] + [f"{a.capitalize()} did not say which download clients it uses" for a in arr_down]
    if why: raise NotNow(f"Whether a download client still needs this file cannot be checked right now: {why[0]}. Nothing was changed.")
    want = {cid: (cfg, True) for cid, (cfg, _) in read.items()}
    for cid, cfg in remembered_clients().items():   # asked by the last scan: still asked, even when an arr no longer lists it or this is a fresh start
        if cfg["kind"] in READERS and cid not in want and cid not in soft: want[cid] = (cfg, True)
    for cid, (cfg, _) in soft.items(): want.setdefault(cid, (cfg, False))   # switched off in its arr: used when it answers, as in a scan
    if not want: raise NotNow("No download client is connected, so whether one still needs this file is not known. Nothing was changed.")
    plan = [(cid, cfg, cfg.get("src") or "", must) for cid, (cfg, must) in want.items()]; label_clients([cfg for _, cfg, _, _ in plan])
    out = {"holders": {}, "unseen_files": {}, "unseen_dirs": {}, "cfg": {}}; before = json.loads(json.dumps(CLIENT_STATUS))
    try:
        answers = ask_each(plan); same = same_client(plan, answers); relabel(plan, answers, same)
        for cid, cfg, _, must in plan:
            name, got = cfg["label"], answers[cid]
            if cid in same: continue
            if isinstance(got, Exception):
                if not must: continue
                raise NotNow(f"{name} did not answer just now ({str(got)[:120]}), so whether it still needs this file is not known. Nothing was changed; try again in a minute.") from None
            seen, unseen = path_check(got)
            if got and not seen: raise NotNow(f"{name} answered, but none of its folders is a folder Dedupearr can see, so it cannot say whether it holds this file. Nothing was changed; if {name} sees your files under another path, set CLIENT_PATH_MAP.")
            for k in unseen: (out["unseen_dirs"] if k.endswith("/") else out["unseen_files"]).setdefault(os.path.basename(k.rstrip("/")), name)
            for p, lst in got.items(): out["holders"].setdefault(p, []).extend(lst)
            out["cfg"][cid] = cfg
    finally:   # a fix is not a scan: About keeps what the last scan learned
        CLIENT_STATUS.clear(); CLIENT_STATUS.update(before)
    return out
def changed_now(path, v, fresh, kind):
    """What the clients say right now about one file, against what its row was judged on. '' when the fix may go on, else why nothing moves."""
    if (n := unseen_match(path, fresh["unseen_files"], fresh["unseen_dirs"])): return f"{n} lists a file of this name in a folder Dedupearr cannot see, which may be this file under another path, so nothing was changed"
    hs = client_holders(path, fresh["holders"])
    if kind == "relink": return next((f"{h['client']} is downloading this file right now, so nothing was changed" for h in hs if not h.get("finished")), "")
    ci = _j(v, "client"); held = [h for h in (_j(v, "holders") or ([ci] if ci else [])) if isinstance(h, dict)]; was = {_hid(h) for h in held}
    heard = set(fresh["cfg"]) | {"kind:" + cfg["kind"] for cfg in fresh["cfg"].values()}   # D5: each client by identity; a row from before D5 names only the kind
    if (gone := sorted({str(h.get("client")) for h in held if (h.get("cid") or "kind:" + ckind(h)) not in heard})): return f"{gone[0]} held this file at the last scan and was not heard from just now, so nothing was changed"   # its torrent is not 'gone' just because the client is
    old = {(ckind(h), str(h.get("id"))) for h in held if not h.get("cid")}
    new = [h for h in hs if _hid(h) not in was and (ckind(h), str(h.get("id"))) not in old]
    if new: return f"{new[0]['client']} now holds this file ('{str(new[0].get('name') or '')[:80]}'), which the last scan did not see, so nothing was changed; scan again and look at the row once more"
    if len({_hid(h) for h in hs if not is_usenet(h)}) > 1: return shared_sentence(hs).replace(" so the file stays where they expect it.", " so nothing was changed.")
    if (h := next((h for h in hs if not seeding_done(h)), None)): return "the client says this file is not past your seeding rule any more, so nothing was changed. " + seed_sentence(h)
    return ""
def orphan_fix(c, v, steps, fresh=None):
    """P3.1: an orphan goes to the holding bin only when every client says, right now, that it does not hold it (#43)."""
    try: fresh = fresh or ask_clients_now()
    except NotNow as e: return 502, {"error": str(e)}
    if (err := changed_now(v["path"], v, fresh, "bin")): return 409, {"error": err[0].upper() + err[1:]}
    return hold_file(c, v["path"], "bin", f"{v['code']}: " + " | ".join(steps))
PACK_HOLD = {"DUPLICATE_HEADER", "DOWNLOAD_OTHER_RELEASE", "LEFTOVER", "DUPLICATE_COPY"}   # files of a torrent that go to the holding bin when the whole torrent is removed
PACK_STAY = {"LINKED_SEED"}   # a second name of a library file: costs nothing, stays where it is
def pack_plan(rows, ignored=()):
    """One torrent, many files (a season pack). rows = the verdicts of its files. Returns (paths to hold, how many stay, why not).
    The torrent may only go as a whole when every one of its files is either a copy the library does not need or a hardlink that costs nothing."""
    odd = [r for r in rows if r["code"] not in PACK_HOLD | PACK_STAY]
    if odd: return [], 0, f"its torrent also holds {len(odd)} file{'s' if len(odd) != 1 else ''} the library does not have ({LABEL.get(odd[0]['code'], odd[0]['code']).lower()}); decide {'those' if len(odd) != 1 else 'that one'} first"
    shared = [r for r in rows if r["code"] in PACK_HOLD and len({_hid(h) for h in (_j(r, "holders") or []) if isinstance(h, dict)}) > 1]
    if shared: return [], 0, f"another torrent also holds {len(shared)} file{'s' if len(shared) != 1 else ''} of its torrent (cross-seeding); remove that torrent in its client first (keep its files)"   # #44
    unk = [r for r in rows if _j(r, "unknown") and r.get("kind", "download") == "download"]
    if unk: return [], 0, f"whether a client still needs {len(unk)} file{'s' if len(unk) != 1 else ''} of its torrent is not known; a scan that hears from every client decides"   # #43
    ign = [r for r in rows if r["path"] in ignored]
    if ign: return [], 0, f"you chose to ignore {len(ign)} file{'s' if len(ign) != 1 else ''} of its torrent; un-ignore {'them' if len(ign) != 1 else 'it'} to remove the whole torrent"
    return [r["path"] for r in rows if r["code"] in PACK_HOLD], sum(1 for r in rows if r["code"] in PACK_STAY), ""
def pack_rows(c, ci):
    """The verdicts of every scanned file that belongs to the same torrent as ci (as of the last scan)."""
    if not ci or ckind(ci) not in REMOVE_READERS: return []
    out = []; me = _hid(ci)
    for r in c.execute("SELECT * FROM verdict WHERE client IS NOT NULL AND client != ''"):
        r = dict(r); k = _j(r, "client"); hs = _j(r, "holders") or ([k] if k else [])   # #44: a file the torrent shares with another names only one of them on the row
        if isinstance(hs, list) and any(isinstance(h, dict) and _hid(h) == me for h in hs): out.append(r)
    return out
def client_file(p):
    """#31: a file a download client names that the scan's record does not know, checked the way path_check checks a client's folder before the disk
    is asked anything about it: an absolute, normalised name inside the scanned folders, and resolved it is still that name below its scanned folder
    (no link on the way out). -> the name, or None (then it is never looked at)."""
    if not isinstance(p, str) or os.path.normpath(p) != p: return None
    r = next((r for r in (x.rstrip("/") for x in SCAN_ROOTS) if r and p.startswith(r + "/")), None)
    return p if r and os.path.realpath(p) == os.path.join(os.path.realpath(r), os.path.relpath(p, r)) else None
SAY_TWIN_CHANGED = "the library file changed since the last scan, so nothing was changed; scan again and look at the row once more"
def twin_changed(c, v):
    """A row that may go because the library has this title (a second copy, another release, a leftover): is the library file it was judged
    against still there, and still the file the scan saw (same disk, same file number, size and modified time, a plain file, reached through no
    link)? '' when it is, else the sentence that refuses the fix: without that file the download may be the only copy left.
    A leftover whose library file was already gone when it was judged (the arr replaced it since) was judged against no file, so nothing is compared."""
    twin = v.get("twin")
    if not twin or v.get("code") not in PACK_HOLD: return ""
    f = c.execute("SELECT path, dev, ino, size, mtime FROM file WHERE path=?", (twin,)).fetchone()
    if not f: return "" if v.get("code") == "LEFTOVER" else SAY_TWIN_CHANGED
    if not plain_way(f["path"]): return SAY_TWIN_CHANGED
    try: st = os.lstat(f["path"])
    except OSError: return SAY_TWIN_CHANGED
    return "" if stat_regular(st) and (st.st_dev, st.st_ino, st.st_size, st.st_mtime) == (f["dev"], f["ino"], f["size"], f["mtime"]) else SAY_TWIN_CHANGED
def remove_fix(c, v, steps, now=None, fresh=None):
    """P3.2: a leftover or second copy whose seeding is done. The file goes to the holding bin first; then the client is told to forget the
    torrent (never its files); if the client refuses, the file goes straight back. Returns (code, obj)."""
    path = v["path"]; ci = _j(v, "client")
    why = f"{v['code']}: " + " | ".join(steps); torrent = None
    if no_remove_call(ci): return 409, {"error": no_remove_sentence(ci)}
    try: fresh = fresh or ask_clients_now()   # #43: every client, live, not only the one on the row; one that does not answer stops the fix
    except NotNow as e: return 502, {"error": str(e)}
    if (err := changed_now(path, v, fresh, "remove")): return 409, {"error": err[0].upper() + err[1:]}   # judged on what every client says now, not on last night's scan
    mine_all = [h for h in client_holders(path, fresh["holders"]) if not is_usenet(h)]   # changed_now made sure at most one torrent holds it
    if mine_all:   # the torrent is still there
        cur = mine_all[0]; cfg = fresh["cfg"].get(cur.get("cid"))   # D5: the client that holds it, not the first of its kind
        if no_remove_call(cur): return 409, {"error": no_remove_sentence(cur)}   # (a torrent changed_now let through is past the rule: it asked every holder just now)
        mine = [p for p, lst in fresh["holders"].items() if any(_hid(h) == _hid(cur) for h in lst)]
        if any(holds_skipped(p) for p in mine): return 409, {"error": SAY_SKIP_TORRENT}   # #38: what the client says now, not last night
        if (sh := [p for p in mine if len({_hid(h) for h in fresh["holders"][p]}) > 1 or unseen_match(p, fresh["unseen_files"], fresh["unseen_dirs"])]):
            return 409, {"error": f"Another torrent may also hold {len(sh)} file{'s' if len(sh) != 1 else ''} of the torrent '{cur['name']}' (cross-seeding), so nothing was changed. Remove that one in its client first (keep its files)."}
        known = {r["path"]: r["path"] for r in c.execute(f"SELECT path FROM verdict WHERE path IN ({','.join('?' * len(mine))})", mine)}   # #31: the scan's record first
        others = []
        for p in mine:   # a file the record does not know (a sample, an .nfo, a .rar) is checked by client_file before the disk is asked its size
            if p == path: continue
            q = known[p] if p in known else client_file(p)
            if q is None: return 409, {"error": f"The torrent '{cur['name']}' also lists a file outside the scanned folders or reached through a link, so it was not looked at and nothing was changed."}
            if os.path.exists(q) and os.path.getsize(q) >= MIN_SIZE_MB * 1024 * 1024: others.append(q)
        torrent = cur
        if others: return remove_pack(c, v, torrent, [path] + others, why, now, cfg)
    mag = torrent_magnet(torrent, cfg) if torrent else magnet_link(ci) if ci and not is_usenet(ci) else None   # #24: asked while the torrent is still there; one already gone: the scan's record of it
    if (err := twin_changed(c, v)): return 409, {"error": err[0].upper() + err[1:]}   # right before the file moves: the library copy this row was judged against must still be that file
    was = scan_rows(c, path); code, obj = hold_file(c, path, "remove", why, now)
    if code != 200: return code, obj
    if torrent:
        try: client_remove(torrent, cfg)
        except Exception as e:
            back, _ = put_back_now(c, obj["held_id"], was)   # and its row is on the page again
            record_action(c, "on", "remove", path, why, f"{torrent['client']} would not remove the torrent ({e}); the file was put back" if back == 200 else f"{torrent['client']} would not remove the torrent ({e}); the file waits in the holding bin, Put back returns it")
            return 502, {"error": f"{torrent['client']} would not remove the torrent ({e}). " + ("The file is back in its place; nothing was changed." if back == 200 else "The file waits in the holding bin; Put back (Actions tab) returns it.")}
        c.execute("UPDATE held SET note=?, torrent=?, magnet=? WHERE id=?", (f"its torrent '{torrent['name']}' was removed from {torrent['client']}; Put back returns the file, not the torrent", torrent_ref(torrent), mag, obj["held_id"])); c.commit()
        record_action(c, "on", "remove", path, f"removed the torrent '{torrent['name']}' from {torrent['client']} (files kept)", "done; the file waits in the holding bin")
        obj["note"] = f"Removed the torrent from {torrent['client']} and moved the file to the holding bin. {obj['frees_h']} comes back after {HOLD_DAYS} days; Put back (Actions tab) returns the file until then, not the torrent."
    elif mag: c.execute("UPDATE held SET magnet=? WHERE id=?", (mag, obj["held_id"])); c.commit()
    return 200, obj
# ---------------------------------------------------------------------------------------------------------------- relink (P3.3)
FIXING = {"path": None, "since": 0, "done": 0, "total": 0, "last": None}   # one long fix at a time; the page shows its progress and its result
FIX_GUARD = threading.Lock()   # FIXING is looked at and set in one step, so two presses at the same moment never both start a long fix
def same_bytes(a, b, tick=None):
    """True when the two files hold exactly the same bytes. Read side by side, so it stops at the first difference and trusts no stored checksum."""
    with open(a, "rb", buffering=0) as fa, open(b, "rb", buffering=0) as fb:
        while True:
            x = fa.read(8 * 1024 * 1024); y = fb.read(8 * 1024 * 1024)
            if x != y: return False
            if not x: return True
            if tick: tick(len(x))
def relink_fix(c, v, steps, now=None, tick=None, fresh=None):
    """P3.3: the download is a second copy of a library file. Compare every byte, move the copy to the holding bin, put a hardlink to the library
    file at its name (the client keeps seeding the same bytes), check the two names are one file. Any failure puts the copy back. Returns (code, obj).
    Both files stay locked for the whole fix, so Auditarr never rewrites the library file while it is being compared and linked."""
    if (no := skip_refusal(v["path"], v.get("twin"))): return 409, {"error": no}   # #38: before either file is locked
    toks = []; mine = None
    try:
        mine = flight_take([v["path"]])
        for p in (v["path"], v.get("twin") or ""): toks.append(lock_take(p, "making two copies one file"))
        return _relink_fix(c, v, steps, now, tick, fresh)
    except FileBusy as e: return 409, {"error": str(e)}
    finally:
        for t in toks: lock_drop(t)
        flight_drop(mine)
def _relink_fix(c, v, steps, now=None, tick=None, fresh=None):
    path, twin = v["path"], v.get("twin") or ""; ci = _j(v, "client")
    if ci and not ci.get("finished"): return 409, {"error": "the client is still downloading this file, so nothing was changed"}
    try: fresh = fresh or ask_clients_now()   # #43: a client still writing into the file would write into the library file through the link
    except NotNow as e: return 502, {"error": str(e)}
    if (err := changed_now(path, v, fresh, "relink")): return 409, {"error": err}
    rows = {r["path"]: r for r in c.execute("SELECT path, dev, ino, size, kind FROM file WHERE path IN (?, ?)", (path, twin))}
    if path not in rows or twin not in rows or rows[twin]["kind"] != "library": return 409, {"error": "the last scan has no record of both files, so nothing was changed; scan again and look at the row once more"}
    path, twin = rows[path]["path"], rows[twin]["path"]
    def look():
        if not (plain_way(path) and plain_way(twin)): return None, "a folder on the way to one of the two files is now a link to another place, so nothing was changed; scan again and look at the row once more"
        try: a, b = os.lstat(path), os.lstat(twin)
        except FileNotFoundError: return None, "one of the two files is no longer there; the next scan drops the row"
        if not (stat_regular(a) and stat_regular(b)): return None, "one of the two is not a plain file, so both are left alone"
        if (a.st_dev, a.st_ino, a.st_size) != tuple(rows[path][k] for k in ("dev", "ino", "size")) or (b.st_dev, b.st_ino, b.st_size) != tuple(rows[twin][k] for k in ("dev", "ino", "size")): return None, "one of the two files changed since the last scan, so nothing was changed; scan again and look at the row once more"
        if a.st_dev != b.st_dev: return None, "the two files are on different disks, and one file cannot have a name on two disks; nothing was changed"
        if a.st_ino == b.st_ino: return None, "the two names are already one file; the next scan shows it"
        if (ap := apart_of(path, twin)): return None, f"the two files are on different disks of the Unraid share ({ap['here']} and {ap['twin']}), and one file cannot have a name on two disks; nothing was changed"   # P4.2: asked now, not from the scan
        return (a, b), ""
    st, err = look()
    if not st: return 409, {"error": err}
    before = [(s.st_size, s.st_mtime_ns) for s in st]
    try: same = same_bytes(path, twin, tick)
    except OSError as e: return 500, {"error": f"one of the two files could not be read ({e.strerror or e}), so nothing was changed"}
    if not same: return 409, {"error": "the two files are not identical byte for byte after all, so nothing was changed; the next scan judges them again"}
    st, err = look()
    if not st or [(s.st_size, s.st_mtime_ns) for s in st] != before: return 409, {"error": err or "one of the two files was written to during the comparison, so nothing was changed"}
    was = scan_rows(c, path); code, obj = hold_file(c, path, "relink", f"{v['code']}: " + " | ".join(steps), now, link_to=twin)   # #47: link-then-rename, the download's name is never missing
    if code != 200: return code, obj
    try: a, b, h = os.lstat(path), os.lstat(twin), os.lstat(obj["dest"]); one = a.st_ino == b.st_ino and a.st_dev == b.st_dev and b.st_nlink >= 2 and h.st_ino == st[0].st_ino
    except OSError: one = False
    if not one:   # the original copy is kept in the bin until this is verified; Put back swaps it in again
        back, _ = put_back_now(c, obj["held_id"], was); msg = "After linking, the two names were not one file."
        record_action(c, "on", "relink", path, msg, "the copy was put back; nothing was changed" if back == 200 else "the copy waits in the holding bin, Put back returns it")
        return 500, {"error": msg + (" The copy is back in its place; nothing was changed." if back == 200 else " The copy waits in the holding bin; Put back (Actions tab) returns it.")}
    c.execute("UPDATE held SET note=? WHERE id=?", ("its old name now points at the library file; Put back swaps this copy back in", obj["held_id"]))
    c.execute("INSERT OR REPLACE INTO merged(path,twin,dev,ino,at,held_id) VALUES(?,?,?,?,?,?)", (path, twin, b.st_dev, b.st_ino, now or time.time(), obj["held_id"])); c.commit()   # #49: so a split shows later
    record_action(c, "on", "relink", path, f"linked to the library file {twin}", "done; both names are one file, the old copy waits in the holding bin")
    obj["note"] = "Done: the download's name now points at the library file, so both are one file" + (f" and {ci['client']} keeps seeding it" if ci and not is_usenet(ci) else "") + f". The old copy waits in the holding bin; {obj['frees_h']} comes back after {HOLD_DAYS} days, and Put back (Actions tab) undoes it until then."
    return 200, obj
def relink_job(v, steps):
    """The relink runs beside the page (comparing two big files takes minutes); FIXING carries its progress and, at the end, its result."""
    c = db(); path = v["path"]
    def tick(n): FIXING["done"] += n
    try: code, obj = relink_fix(c, v, steps, tick=tick)
    except Exception as e: note_error(f"fix failed for {path}: {e!r}"); code, obj = 500, {"error": f"the fix stopped with an error and is written on the About tab: {e}"}
    try:
        if code != 200: record_action(c, "on", "relink", path, " | ".join(steps), "refused: " + obj.get("error", ""))
    finally:
        c.close(); log(f"fix relink -> {code} for {path}")
        FIXING.update(path=None, last={"path": path, "ok": code == 200, "note": obj.get("note") or obj.get("error", ""), "at": time.time()})
def remove_pack(c, v, torrent, paths, why, now=None, cfg=None):
    """P3.5: a torrent with several large files (a season pack) goes as a whole or not at all. Every file must be a copy the library does not need
    or a hardlink; the copies go to the holding bin, then the client forgets the torrent; any failure puts every file back."""
    rows = {r["path"]: r for r in (dict(x) for x in c.execute(f"SELECT * FROM verdict WHERE path IN ({','.join('?' * len(paths))})", paths))}
    unknown = [p for p in paths if p not in rows]
    if unknown: return 409, {"error": f"this torrent holds {len(unknown)} large file(s) the last scan has no verdict for, so nothing was changed; scan again and look at the row once more"}
    hold, stay, why_not = pack_plan(list(rows.values()), {r["path"] for r in c.execute("SELECT path FROM ignored")})
    if why_not: return 409, {"error": "Nothing was changed: " + why_not + "."}
    try: mine = flight_take(hold)   # every file of the torrent, or none: a press on another file of it waits its turn
    except FileBusy as e: return 409, {"error": str(e)}
    try: return _remove_pack(c, v, torrent, rows, hold, stay, why, now, cfg)
    finally: flight_drop(mine)
def _remove_pack(c, v, torrent, rows, hold, stay, why, now=None, cfg=None):
    held = []; was = {}
    def back(msg, code):
        ok = all([put_back_now(c, h, was[h])[0] == 200 for h in reversed(held)])   # every file is tried, also after one that could not go back
        record_action(c, "on", "remove", v["path"], why, msg + ("; every file was put back" if ok else "; some files wait in the holding bin, Put back returns them"))
        return code, {"error": msg[0].upper() + msg[1:] + ". " + ("Every file is back in its place; nothing was changed." if ok else "Some files wait in the holding bin; Put back (Actions tab) returns them.")}
    freed = 0; mag = torrent_magnet(torrent, cfg)   # #24: asked before anything moves, while the torrent is still in its client
    if (n := sum(1 for p in hold if twin_changed(c, rows[p]))):   # before the first file moves: every library file the torrent's files were judged against
        return 409, {"error": f"For {n} file{'s' if n != 1 else ''} of the torrent '{torrent['name']}', {SAY_TWIN_CHANGED}"}
    for p in hold:
        if (err := twin_changed(c, rows[p])): return back(f"for one file of the torrent, {err.split(';')[0].replace(', so nothing was changed', '')}", 409)   # and once more right before each one
        seen = scan_rows(c, p); code, obj = hold_file(c, p, "remove", f"{rows[p]['code']}: part of the torrent '{torrent['name']}', removed as a whole", now)
        if code != 200: return back(f"one file of the torrent could not be moved ({obj.get('error', '')})", code)
        held.append(obj["held_id"]); was[obj["held_id"]] = seen; freed += obj["frees"]
    try: client_remove(torrent, cfg)
    except Exception as e: return back(f"{torrent['client']} would not remove the torrent ({e})", 502)
    c.execute(f"UPDATE held SET note=?, torrent=?, magnet=? WHERE id IN ({','.join('?' * len(held))})", [f"its torrent '{torrent['name']}' was removed from {torrent['client']}; Put back returns the file, not the torrent", torrent_ref(torrent), mag] + held); c.commit()
    record_action(c, "on", "remove", v["path"], f"removed the torrent '{torrent['name']}' from {torrent['client']} (files kept)", f"done; {len(held)} files wait in the holding bin" + (f", {stay} linked to the library stayed" if stay else ""))
    return 200, {"ok": True, "dry_run": False, "held_ids": held, "files": len(held), "frees": freed, "frees_h": human(freed),
                 "note": f"Removed the torrent from {torrent['client']} and moved its {len(held)} files to the holding bin" + (f"; {stay} that {'are' if stay != 1 else 'is'} linked to the library stayed" if stay else "") + f". {human(freed)} comes back after {HOLD_DAYS} days; Put back (Actions tab) returns each file until then, not the torrent."}
LIVE_KINDS = {"bin", "remove", "relink", "empty"}   # P3.4 (2026-11-14): old recycle-bin files go to the holding bin like everything else. P3.3 (2026-11-14): relink an identical copy. P3.1: orphans to the holding bin. P3.2 (2026-11-14): remove a leftover or second copy through the client. All four kinds of fix in FIXABLE are live
def ui_fix(c, path, background=False, fresh=None):
    """POST /api/fix: show the plan (dry run) or carry it out (on, for the kinds in LIVE_KINDS); with FIX_MODE off or dryrun every call is a dry run."""
    if SCANNING["on"]: return 409, {"error": "a scan is running; try again in a minute, so a fix never races the scan"}
    if FIXING["path"]: return 409, {"error": "another fix is still comparing two big files; try again when it is done"}
    r = c.execute("SELECT * FROM verdict WHERE path=?", (path,)).fetchone()
    if not r: return 404, {"error": "that file is not in the last scan"}
    v = dict(r); v["removable"] = bool(v.get("removable"))
    if (no := skip_refusal(v["path"], v.get("twin") if v["code"] in TWIN_IS_EVIDENCE else None)): return 409, {"error": no}   # #38: by name, before any plan
    kind, steps, frees = plan_fix(v)
    if not kind: return 400, {"error": steps[0]}
    if kind == "remove":   # a torrent with several files goes as a whole: say so in the plan, and say why not when it cannot
        ci = _j(v, "client"); pack = pack_rows(c, ci)
        if len(pack) > 1:
            hold, stay, why_not = pack_plan(pack, {r["path"] for r in c.execute("SELECT path FROM ignored")})
            if why_not: return 409, {"error": "Nothing was changed: " + why_not + "."}
            frees = sum(r["size"] for r in pack if r["path"] in hold)
            steps = [steps[0], f"Move all {len(hold)} files of this torrent that the library does not need into the holding bin under {HOLDING_DIR} ({human(frees)}; nothing is deleted)."] + ([f"Leave the {stay} file{'s' if stay != 1 else ''} that {'are' if stay != 1 else 'is'} linked to the library where {'they are' if stay != 1 else 'it is'}; {'they cost' if stay != 1 else 'it costs'} no space."] if stay else []) + [steps[-1].replace("Keep it", "Keep them").replace("delete it", "delete them")]
    if FIX_MODE == "off": return 403, {"error": "fixes are switched off (FIX_MODE=off); the plan is still shown on the row"}
    if FIX_MODE == "on" and kind == "relink" and background:
        with FIX_GUARD:
            if FIXING["path"]: return 409, {"error": "another fix is still comparing two big files; try again when it is done"}
            with _FLIGHT_GUARD:
                if path in IN_FLIGHT: return 409, {"error": SAY_IN_FLIGHT}
            FIXING.update(path=path, since=time.time(), done=0, total=v.get("size") or 0)
        threading.Thread(target=relink_job, args=(v, steps), daemon=True).start()
        return 202, {"ok": True, "dry_run": False, "started": True, "kind": kind, "steps": steps, "note": "Comparing both files byte for byte first; a big file takes a few minutes. The row shows the progress and the result."}
    if FIX_MODE == "on" and kind in LIVE_KINDS:
        try: mine = flight_take([path])   # one press at a time per file, from before the clients are asked until the file has moved
        except FileBusy as e: return 409, {"error": str(e)}
        try: code, obj = (relink_fix(c, v, steps, fresh=fresh) if kind == "relink" else remove_fix(c, v, steps, fresh=fresh) if kind == "remove" else orphan_fix(c, v, steps, fresh) if kind == "bin"
                          else hold_file(c, path, kind, f"{v['code']}: " + " | ".join(steps)))
        finally: flight_drop(mine)
        if code != 200: record_action(c, "on", kind, path, " | ".join(steps), "refused: " + obj.get("error", ""))
        return code, dict(obj, kind=kind, steps=steps)
    later = FIX_MODE == "on" and kind not in LIVE_KINDS
    record_action(c, "dryrun", kind, path, " | ".join(steps), f"dry run: would free {human(frees)}")
    return 200, {"ok": True, "dry_run": True, "kind": kind, "steps": steps, "frees": frees, "frees_h": human(frees),
                 "note": f"Dry run: nothing was changed. This fix would free {human(frees)} in {len(steps)} steps." + (" This kind of fix is not switched on yet; it arrives after its own safety checks." if later else "")}

BULK_MAX = 500
def in_bulk(kind, ci, unk=None):
    """May this fix run from 'Move all shown'? Only a plain move that Put back undoes in full: removing a torrent cannot be undone, so that stays one press per row.
    Never a file whose freedom is not known (#43)."""
    return FIX_MODE == "on" and kind in LIVE_KINDS and kind != "relink" and not (kind == "remove" and ci and ckind(ci) in REMOVE_READERS) and not unk
def ui_fix_all(c, paths):
    """POST /api/fix_all: move every listed file to the holding bin, one after the other, each through the same checks as its own button.
    A file that is refused is left alone and named; the rest still go. Returns (code, obj)."""
    if FIX_MODE != "on": return 403, {"error": "moving many files at once only works when fixes are switched on"}
    if SCANNING["on"]: return 409, {"error": "a scan is running; try again in a minute, so a fix never races the scan"}
    if len(paths) > BULK_MAX: return 400, {"error": f"that is more than {BULK_MAX} files at once; narrow the list with a filter or the search box"}
    ignored = {r["path"] for r in c.execute("SELECT path FROM ignored")}; done = freed = 0; skipped = []; fresh = None
    for path in dict.fromkeys(paths):
        r = c.execute("SELECT * FROM verdict WHERE path=?", (path,)).fetchone()
        if not r: skipped.append({"path": path, "error": "that file is not in the last scan"}); continue
        r = dict(r); ci = _j(r, "client"); unk = _j(r, "unknown") if r.get("kind") == "download" else None
        if path in ignored: skipped.append({"path": path, "error": "you chose to ignore this file"}); continue
        if unk: skipped.append({"path": path, "error": unknown_sentence(unk, bool(ci))}); continue
        if _j(r, "split") and r.get("code") == "DUPLICATE_COPY": skipped.append({"path": path, "error": "it was merged before and came apart again, so it only goes from its own row"}); continue   # #49
        if not in_bulk(FIXABLE.get(r["code"]), ci, unk): skipped.append({"path": path, "error": "this one is not a plain move to the holding bin; use the button on its own row"}); continue
        if r.get("kind") == "download" and fresh is None:   # #43: every client asked once, live, for the whole list
            try: fresh = ask_clients_now()
            except NotNow as e: fresh = e
        if isinstance(fresh, NotNow) and r.get("kind") == "download": skipped.append({"path": path, "error": str(fresh)}); continue
        try: code, obj = ui_fix(c, path, fresh=fresh if isinstance(fresh, dict) else None)
        except Exception as e: note_error(f"fix failed for {path}: {e!r}"); code, obj = 500, {"error": f"stopped with an error: {e}"}
        if code == 200 and not obj.get("dry_run"): done += 1; freed += obj.get("frees", 0)
        else: skipped.append({"path": path, "error": obj.get("error", "nothing was changed")})
    for k in skipped: k["title"] = friendly_title(k["path"])
    note = (f"Moved {done} file{'s' if done != 1 else ''} to the holding bin. {human(freed)} comes back after {HOLD_DAYS} days; Put back (Actions tab) undoes each one until then." if done else "Nothing was moved.")
    if skipped: note += f" {len(skipped)} {'was' if len(skipped) == 1 else 'were'} left alone: {skipped[0]['error']}" + (" (and other reasons; see the Actions tab)" if len({k['error'] for k in skipped}) > 1 else "")
    return 200, {"ok": True, "dry_run": False, "done": done, "frees": freed, "frees_h": human(freed), "skipped": skipped, "note": note}

RECLAIM = ("DUPLICATE_COPY", "DUPLICATE_HEADER", "BIN_OLD", "LEFTOVER", "ORPHAN")   # the kinds counted as "wasted, can come back"
def actions(c, limit=100):
    return [dict(r) | {"when": datetime.datetime.fromtimestamp(r["ts"]).isoformat(timespec="minutes")} for r in c.execute("SELECT * FROM action ORDER BY ts DESC LIMIT ?", (limit,))]

def state(c):
    items = []; known = bool(client_status())   # once per page, not once per row (the perf budget caught the per-row lookup)
    if not known:   # upgraded from a build that did not remember the status yet: the rows still carry what the clients said
        known = c.execute("SELECT 1 FROM verdict WHERE client IS NOT NULL AND client != '' LIMIT 1").fetchone() is not None
    ignored = {r["path"] for r in c.execute("SELECT path FROM ignored")}
    for r in c.execute("SELECT * FROM verdict ORDER BY wasted DESC, size DESC, path"):
        v = dict(r); v["clients_known"] = known; v["label"] = LABEL.get(v["code"], v["code"]); v["plain"] = sentence(v); v["size_h"] = human(v["size"]); v["wasted_h"] = human(v["wasted"])
        v["needs_you"] = v["code"] in NEEDS_YOU and v["path"] not in ignored; v["ignored"] = v["path"] in ignored
        v["twin_title"] = friendly_title(v["twin"]) if v["twin"] else None
        v["auditarr"] = json.loads(v["auditarr"]) if v.get("auditarr") else None
        ci = _j(v, "client"); ci = ci if isinstance(ci, dict) else None; v["client"] = ci
        hs = _j(v, "holders"); hs = [h for h in hs if isinstance(h, dict)] if isinstance(hs, list) else []; v["holders"] = hs or None; n_tor = len({_hid(h) for h in hs})
        unk = _j(v, "unknown") if v["kind"] == "download" else None; unk = unk if isinstance(unk, dict) else None; v["unknown"] = unk   # #43: why nobody can say whether it is free
        v["client_text"] = (client_text(ci) + (f" · and {n_tor - 1} other torrent{'s' if n_tor > 2 else ''} on the same file" if n_tor > 1 else "")) if ci else client_text(None) if (v["kind"] == "download" and known and not unk) else ""
        sp = _j(v, "split") if v["code"] == "DUPLICATE_COPY" else None; v["split"] = sp if isinstance(sp, dict) else None   # #49: merged before, came apart again
        v["removable"] = bool(v.get("removable")) and v["needs_you"] and not unk and not v["split"]   # never in 'can go right now': merging again won't stick
        v["category"] = v.get("category") if v.get("category") in CAT_LABEL else "other"; v["category_label"] = CAT_LABEL[v["category"]]
        v["fixable"] = v["code"] in FIXABLE and v["needs_you"] and not unk and (v["code"] in ("ORPHAN", "BIN_OLD") or v["removable"] or (v["code"] == "DUPLICATE_COPY" and (not ci or bool(ci.get("finished")))))
        v["fix_kind"] = FIXABLE.get(v["code"]) if v["fixable"] else ""
        v["bulk"] = bool(v["fixable"] and in_bulk(v["fix_kind"], ci, unk)) and not v["split"]   # may go with 'Move all shown'
        v["wait"] = seed_wait(v.get("client") if isinstance(v.get("client"), dict) else None) if v["needs_you"] and not v["fixable"] and v["code"] in FIXABLE else ""   # why there is no button yet
        ap = _j(v, "apart") if v["code"] == "DUPLICATE_COPY" else None; v["apart"] = ap if isinstance(ap, dict) else None   # P4.2: one title on two disks of an Unraid user share
        if v["apart"]: v["fixable"] = v["removable"] = v["bulk"] = False; v["fix_kind"] = ""; v["wait"] = "On two disks" if v["needs_you"] else ""
        if unk and v["needs_you"] and v["code"] in FIXABLE: v["wait"] = f"Not known yet · {str(unk.get('short') or 'a client was not heard from')[:80]}"
        if v["fix_kind"] == "remove" and no_remove_call(ci): v["fixable"] = False; v["fix_kind"] = ""; v["bulk"] = False; v["wait"] = f"Remove it in {ci['client']} first (keep its files)"
        tie = _j(v, "skipped"); v["skipped"] = tie if isinstance(tie, dict) else None; v["skip_dir"] = v.get("skip_dir") or ""   # #38
        if v["fixable"] and ((v["fix_kind"] == "remove" and (v["skipped"] or {}).get("how") == "torrent") or skip_refusal(v["path"], v["twin"] if v["code"] in TWIN_IS_EVIDENCE else None)):
            v["fixable"] = False; v["fix_kind"] = ""; v["bulk"] = False; v["wait"] = "Tied to a folder you skipped"
        if v["fix_kind"] == "remove" and n_tor > 1: v["fixable"] = False; v["fix_kind"] = ""; v["bulk"] = False; v["wait"] = f"Shared by {n_tor} torrents · remove them in {' and '.join(sorted({str(h.get('client')) for h in hs}))} first (keep the files)"   # #44
        items.append(v)
    packs = {}
    for v in items:
        for k in v["holders"] or ([v["client"]] if v["client"] else []):   # #44: a shared file belongs to every torrent that holds it
            if ckind(k) in REMOVE_READERS: packs.setdefault(_hid(k), []).append(v)
    for group in packs.values():   # P3.5: a torrent with several files goes as a whole or not at all, and its rows say which
        if len(group) < 2: continue
        hold, stay, why_not = pack_plan(group, ignored); size = sum(v["size"] for v in group if v["path"] in hold)
        for v in group:
            if v["fix_kind"] != "remove": continue
            if why_not: v["fixable"] = False; v["fix_kind"] = ""; v["bulk"] = False; v["wait"] = why_not[0].upper() + why_not[1:]
            else: v["pack"] = {"files": len(hold), "stay": stay, "size_h": human(size)}
    counts, bytes_by = {}, {}; px_st = dict(plex_status())
    cats = {k: {"key": k, "label": lab, "files": 0, "needs": 0, "wasted": 0} for k, lab in CATEGORIES}
    for v in items:
        cc = cats[v["category"]]; cc["files"] += 1; cc["needs"] += 1 if v["needs_you"] else 0; cc["wasted"] += v["wasted"]
        counts[v["code"]] = counts.get(v["code"], 0) + 1; bytes_by[v["code"]] = bytes_by.get(v["code"], 0) + v["wasted"]
    library_bytes = sum(r["size"] for r in c.execute("SELECT MAX(size) AS size FROM file WHERE kind='library' GROUP BY dev, ino"))
    disks = []
    for root in SCAN_ROOTS:
        try:
            u = shutil.disk_usage(root); disks.append({"root": root, "total": u.total, "used": u.used, "free": u.free, "total_h": human(u.total), "used_h": human(u.used), "free_h": human(u.free)})
        except OSError: disks.append({"root": root, "missing": True})
    last = c.execute("SELECT * FROM run ORDER BY id DESC LIMIT 1").fetchone()
    reclaim = sum(bytes_by.get(k, 0) for k in RECLAIM); decide = bytes_by.get("DOWNLOAD_UNMATCHED", 0) + bytes_by.get("DOWNLOAD_OTHER_RELEASE", 0)
    now_bytes = sum(v["wasted"] for v in items if v["removable"] and v["code"] != "DOWNLOAD_UNMATCHED")
    lead = (f"Your library is {human(library_bytes)}. {human(reclaim)} is wasted on second copies, leftovers, orphans and old recycle-bin files"
            + (f", and another {human(decide)} of downloads is still undecided" if decide else "") + "."
            + (f" {human(now_bytes)} of it can go right now by your seeding rule." if now_bytes and known else "")) if last else "No scan yet. Press Scan now, or wait for the night."
    return {"app": APP, "tagline": TAGLINE, "phase": PHASE, "version": VERSION, "revision": REVISION, "read_only": FIX_MODE != "on", "sandbox": SANDBOX, "sandbox_note": SANDBOX_NOTE if SANDBOX else "",
            "roots": SCAN_ROOTS, "disks": disks, "scanning": {k: SCANNING[k] for k in ("on", "phase", "files", "started")},
            "last_run": dict(last) if last else None, "counts": counts, "wasted_by": bytes_by, "wasted_by_h": {k: human(b) for k, b in bytes_by.items()},
            "library_bytes": library_bytes, "library_h": human(library_bytes), "reclaim_bytes": reclaim, "reclaim_h": human(reclaim),
            "decide_bytes": decide, "decide_h": human(decide), "now_bytes": now_bytes, "now_h": human(now_bytes), "lead": lead, "labels": {k: lab for k, lab in LABEL.items() if k not in PLEX_CODES or PLEX_URL or counts.get(k)}, "items": items, "log": LOG[-40:],
            "categories": [dict(cc, wasted_h=human(cc["wasted"])) for cc in cats.values() if cc["files"]],
            "clients": client_status(), "auditarr": dict(auditarr_status()), "plex": px_st, "seed_rule": {"ratio": SEED_MIN_RATIO, "days": SEED_MIN_DAYS, "rule": SEED_RULE}, "fix_mode": FIX_MODE, "live_kinds": sorted(LIVE_KINDS), "fixing": dict(FIXING), "holding_dir": HOLDING_DIR, "holding": holding(c), "nightly_bot": nightly_bot(), "skip": skip_info(c)}

def nightly_bot():
    """The nightly page bot's last report (written by the server's user script into CONFIG_DIR/uibot.json): passed/total/failed, the bot's build and the page's build."""
    try: r = json.load(open(os.path.join(CONFIG_DIR, "uibot.json")))
    except Exception: return {}
    r["drift"] = f"bot build {str(r.get('revision', ''))[:7]} checked page build {str(r.get('page_revision', ''))[:7]}" if r.get("revision") and r.get("page_revision") and str(r["revision"])[:7] != str(r["page_revision"])[:7] else ""
    r["ok"] = bool(r.get("total")) and not r.get("failed") and not r["drift"]; return r

def about(c):
    last = c.execute("SELECT * FROM run ORDER BY id DESC LIMIT 1").fetchone(); health = []
    nb = nightly_bot()
    if nb: health.append({"level": "ok" if nb["ok"] else "warn", "text": (f"The nightly page check passed {nb.get('passed')}/{nb.get('total')} at {str(nb.get('ts', ''))[:16].replace('T', ' ')}." if nb["ok"] else
                           f"The nightly page check did not pass: {nb.get('passed')}/{nb.get('total')}" + (", failing: " + ", ".join(nb.get("failed") or [])[:160] if nb.get("failed") else "") + (f"; {nb['drift']} - pull both images together" if nb["drift"] else "") + ".")})
    if not last: health.append({"level": "warn", "text": "No scan has run yet."})
    elif last["note"] != "ok": health.append({"level": "warn", "text": f"The last scan failed: {last['note']}"})
    elif time.time() - last["finished"] > 2 * 86400: health.append({"level": "warn", "text": "The last scan is more than two days old."})
    else: health.append({"level": "ok", "text": f"Last scan {datetime.datetime.fromtimestamp(last['finished']):%Y-%m-%d %H:%M}, {last['files']} files in {int(last['finished'] - last['started'])} s."})
    for r in SCAN_ROOTS:
        if not os.path.isdir(r): health.append({"level": "warn", "text": f"Scan root {r} is not mounted or not a folder."})
    errs = errors_recent()
    health.append({"level": "warn", "text": f"{len(errs)} error{'s' if len(errs) != 1 else ''} in the last 24 hours; the newest: {errs[-1]['text'][:120]}"} if errs else {"level": "ok", "text": "No errors in the last 24 hours."})
    for name, st_ in sorted(client_status().items()): health.append({"level": "ok" if st_["ok"] and not st_.get("warn") else "warn", "text": f"{name}: {st_['note']}" if st_["ok"] else f"{name} answered, but {st_['note']}" if st_.get("answered") else f"{name} could not be read: {st_['note']}"})
    for name, st_ in sorted(client_status().items()):   # #50: said, never acted on
        if (n := int(_num(st_.get("reset")))) > 0: health.append({"level": "warn", "text": f"{name}'s seeding clock looks reset for {n} torrent{'s' if n != 1 else ''}: each finished a week or more ago, but {name} reports less than half of that time as seeding. A client stopped without saving (killed, or out of memory) loses this count; a paused or queued torrent counts less too. Your seeding rule still goes by {name}'s number, so these wait longer than their age suggests."})
    if (unk := clients_unknown()): health.append({"level": "warn", "text": "No file in the download folders is called free, and none of them is offered for a fix, until a scan hears from every download client: " + "; ".join(w for w, _ in unk) + "."})   # #43
    if (n_split := c.execute("SELECT COUNT(*) FROM verdict WHERE split IS NOT NULL AND code='DUPLICATE_COPY'").fetchone()[0]):   # #49
        health.append({"level": "warn", "text": f"{n_split} download{'s' if n_split != 1 else ''} that Dedupearr merged with the library file came apart again: something on the server copies files between disks (a disk balancer, or a mover that copies instead of moving). Merging again won't stick until that stops, so {'they are' if n_split != 1 else 'it is'} left out of 'can go right now'."})
    for lm in lost_moves(c): health.append({"level": "warn", "text": lm["text"]})   # QA round 4, LOW-2: a file Dedupearr lost track of is always said, with both places
    for uh in unsure_held(c): health.append({"level": "warn", "text": uh["text"]})   # QA round 7: a held file the purge could not tell for sure, with both places
    if (rm := rematched_held(c)): health.append(rm)   # NEX-1184, condition 3: how many held files were known again by their size and date
    au = auditarr_status()
    if au: health.append({"level": "ok", "text": f"Auditarr: {au['note']}; its trash is left alone."} if au["ok"] else {"level": "warn", "text": f"Auditarr could not be read: {au['note']}. Files it changed are explained less precisely until it answers."})
    px = plex_status()
    if px: health.append({"level": "ok", "text": f"Plex: {px['note']}."} if px["ok"] else {"level": "warn", "text": f"Plex could not be read: {px['note']}. Nothing is said about Plex until that is solved."})
    for n in discovery()["notes"]: health.append({"level": "ok", "text": n})
    sk = skip_info(c)   # #38: a skipped folder is always said, so a skip is never invisible
    if sk["folders"] or sk["left_out"]:
        said = [f"{f['path']} ({_rows(f['rows'])} left the list)" + (f": {f['note']}" if f["note"] else "") for f in sk["folders"]]
        health.append({"level": "warn" if any(f["note"] for f in sk["folders"]) or sk["left_out"] else "ok", "text": (((f"The scan skips {len(said)} folders, and nothing in them is judged or fixed: " if len(said) != 1 else "The scan skips 1 folder, and nothing in it is judged or fixed: ") + "; ".join(said) + "." if said else "")
                       + (f" Left out of the folders to skip on the container: {'; '.join(sk['left_out'])}" if sk["left_out"] else "")).strip()})
    if not any(c["url"] for c in CLIENTS.values()) and not any(a["url"] for a in ARRS.values()): health.append({"level": "warn", "text": "No download client or arr is connected, so downloads without a match stay undecided. Connect Sonarr or Radarr (SONARR_URL / RADARR_URL) and Dedupearr finds their download clients itself; see the README."})
    elif not client_status() and last: health.append({"level": "ok", "text": "Clients and arrs are configured; they are asked on the next scan."})
    health.append({"level": "ok", "text": {"off": "Fixes are switched off.", "dryrun": "Fixes run as a dry run: every 'Preview fix' shows the exact steps and nothing is moved, linked or deleted.", "on": "Fixes are on: files move to the holding bin first and can be undone for %d days." % HOLD_DAYS}.get(FIX_MODE, FIX_MODE)})
    if NTFY_URL and DIGEST == "on" and not SANDBOX: health.append({"level": "ok", "text": "A morning message goes to your phone after each nightly scan."})
    if SANDBOX: health.append({"level": "ok", "text": SANDBOX_NOTE})
    return {"app": APP, "tagline": TAGLINE, "version": VERSION, "revision": REVISION, "phase": PHASE, "health": health,
            "settings": {"SCAN_ROOTS": SCAN_ROOTS, "LIBRARY_DIRS": LIBRARY_DIRS, "DOWNLOAD_DIRS": DOWNLOAD_DIRS, "RECYCLE_DIRS": RECYCLE_DIRS,
                         "RECYCLE_DAYS": RECYCLE_DAYS, "MIN_SIZE_MB": MIN_SIZE_MB, "HASH_BUDGET_MB": HASH_BUDGET_MB, "SCAN_TIME": SCAN_TIME,
                         "SEED_MIN_RATIO": SEED_MIN_RATIO, "SEED_MIN_DAYS": SEED_MIN_DAYS, "SEED_RULE": SEED_RULE, "SKIP_DIRS": SKIP_DIRS, "CLIENT_PATH_MAP": CLIENT_PATH_MAP, "PLEX_PATH_MAP": PLEX_PATH_MAP, "FIX_MODE": FIX_MODE, "HOLDING_DIR": HOLDING_DIR, "HOLD_DAYS": HOLD_DAYS,
                         "connections": {**{a: (c["url"] or "not set") for a, c in ARRS.items()}, **{n: (c["url"] or "not set") for n, c in CLIENTS.items()}, "Auditarr": AUDITARR_URL or "not set", "Plex": PLEX_URL or "not set"}},
            "runs": [dict(r) for r in c.execute("SELECT * FROM run ORDER BY id DESC LIMIT 30")], "log": LOG[-60:], "errors": errors_recent()[-30:],
            "links": {"source": "https://github.com/chrizantoz/dedupearr", "auditarr": "https://github.com/chrizantoz/auditarr"}, "hidden_library": hidden_info(c)}

# ------------------------------------------------------------------------------------------------------------------- the morning message (P2.6)
# One message a day, after the nightly scan: what needs you, how much space can come back, what was moved since yesterday, what waits in the holding bin.
# It goes to an ntfy topic (NTFY_URL) and is also served at /api/digest, where Auditarr reads it to put both apps in one message.
NTFY_URL = _env("NTFY_URL"); NTFY_TOKEN = os.environ.get("NTFY_TOKEN", "").strip(); NTFY_TOKEN_FILE = _env("NTFY_TOKEN_FILE"); PUBLIC_URL = _env("PUBLIC_URL").rstrip("/")
DIGEST = (_env("DIGEST", "on") or "on").lower()
def _files(n): return f"{n} file{'s' if n != 1 else ''}"
def digest(c, now=None, hours=26):
    """The morning message as data: title, lines, text. Reads only; never changes anything."""
    now = now or time.time(); since = now - hours * 3600; s = state(c); last = s["last_run"]
    needs = [v for v in s["items"] if v["needs_you"]]; back = s["reclaim_bytes"]; lines = []; trouble = []
    can_go = sum(v["wasted"] for v in needs if v["fixable"] and v["code"] in RECLAIM and not v.get("split"))   # the part of "to get back" that has a fix button today; a merge that came apart again (#49) won't stick
    if not last: lines.append("No scan has run yet.")
    elif not needs: lines.append("Needs you: nothing")
    else:
        lines.append(f"Needs you: {_files(len(needs))}, {human(back)} to get back")
        kinds = {}
        for v in needs: k = kinds.setdefault(v["label"], [0, 0]); k[0] += 1; k[1] += v["wasted"]
        top = sorted(kinds.items(), key=lambda kv: (-kv[1][1], -kv[1][0], kv[0]))
        lines += [f"  - {lab}: {_files(n)}" + (f", {human(b)}" if b else "") for lab, (n, b) in top[:4]]
        if len(top) > 4: lines.append(f"  ... and {len(top) - 4} more kinds")
        if can_go: lines.append(f"Can go right now: {human(can_go)}")
        if s["decide_bytes"]: lines.append(f"Still undecided: {s['decide_h']} of downloads")
    moved = c.execute("SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS b FROM held WHERE at >= ?", (since,)).fetchone()
    put_back = c.execute("SELECT COUNT(*) AS n FROM held WHERE restored >= ?", (since,)).fetchone()["n"]
    gone = c.execute("SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS b FROM held WHERE purged >= ?", (since,)).fetchone()
    did = ([f"{_files(moved['n'])} moved to the holding bin ({human(moved['b'])})"] if moved["n"] else []) + ([f"{put_back} put back"] if put_back else []) \
        + ([f"{gone['n']} deleted for good ({human(gone['b'])} back)"] if gone["n"] else [])
    lines.append("Since yesterday: " + (", ".join(did) if did else "nothing was moved"))
    h = holding(c, now)
    if h["items"]:
        soon = sum(1 for i in h["items"] if i["days_left"] <= 1)
        lines.append(f"Holding bin: {_files(len(h['items']))}, {h['bytes_h']}" + (f"; {soon} will be deleted for good within a day" if soon else ""))
    if last and last["note"] != "ok": trouble.append("the last scan failed")
    elif last and now - last["finished"] > 2 * 86400: trouble.append("the last scan is more than two days old")
    trouble += [f"{name}'s folders are not folders Dedupearr can see" if st_.get("answered") else f"{name} could not be read" for name, st_ in sorted(s["clients"].items()) if not st_["ok"]] + (["Auditarr could not be read"] if s["auditarr"] and not s["auditarr"]["ok"] else []) + (["Plex could not be read"] if s["plex"] and not s["plex"].get("ok") else [])
    trouble += [sh for _, sh in clients_unknown() if sh != "no client connected" and not any(sh.startswith(n) for n, st_ in s["clients"].items() if not st_["ok"])]   # #43: a client an arr uses that was not asked
    errs = errors_recent()
    if errs: trouble.append(f"{len(errs)} error{'s' if len(errs) != 1 else ''} in the last 24 hours")
    lines.append("Trouble: " + "; ".join(trouble) if trouble else "No errors since yesterday")
    title = f"{APP} daily: " + (f"{len(needs)} need you · {human(back)} to get back" if needs else "nothing needs you")
    return {"app": APP, "title": title, "lines": lines, "text": "\n".join(lines), "priority": "high" if trouble else "default", "needs": len(needs), "reclaim_bytes": back, "reclaim_h": human(back),
            "now_bytes": can_go, "decide_bytes": s["decide_bytes"], "trouble": trouble, "click": PUBLIC_URL + "/" if PUBLIC_URL else "", "phone": bool(NTFY_URL) and DIGEST == "on" and not SANDBOX}
def ntfy(title, body, priority="default", click=""):
    """Push one message to the ntfy topic. -> True when it was delivered. The public demo never sends."""
    if not NTFY_URL or SANDBOX: return False
    headers = {"Title": title.encode("utf-8").decode("latin-1"), "Priority": priority, "Tags": "package"}
    if click: headers["Click"] = click
    tok = NTFY_TOKEN
    if not tok and NTFY_TOKEN_FILE and os.path.exists(NTFY_TOKEN_FILE): tok = open(NTFY_TOKEN_FILE).read().strip()
    if tok: headers["Authorization"] = "Bearer " + tok
    try: urllib.request.urlopen(urllib.request.Request(NTFY_URL, body.encode(), headers), timeout=20).read(); return True
    except Exception as e: note_error(f"the morning message could not be sent: {type(e).__name__}"); return False
def send_digest(c=None):
    """After the nightly scan: send the morning message when a topic is set and DIGEST is on."""
    if not NTFY_URL or DIGEST != "on" or SANDBOX: return False
    own = c is None; c = c or db()
    try: d = digest(c); return ntfy(d["title"], d["text"], d["priority"], d["click"])
    finally:
        if own: c.close()

# ------------------------------------------------------------------------------------------------------------------- sign-in
# Off until an account exists: set on the About tab (PBKDF2 hash in the database) or by AUTH_USER/AUTH_PASSWORD on the container
# (the env wins). With an account the page asks for a sign-in, except: the container itself, a proxy's Remote-User header when
# TRUST_PROXY_AUTH=1, and with "no sign-in on my own network" (About tab or LOCAL_NO_LOGIN=1) a browser on your own network that
# talks to the port directly (no reverse-proxy headers), so the domain asks and the home address does not.
# One more door, for a machine: DIGEST_KEY lets Auditarr read /api/digest (and only that) with the key in a header (#39).
# Changes (every POST, and Sign out) follow two more rules. Without a sign-in only your own network or the container itself may change
# anything, the same rule as the settings (write_allowed). And a change must come from Dedupearr's own page: sent as JSON, and from a page
# at Dedupearr's own address when the browser names one, so a web page elsewhere cannot make your browser change anything here (foreign_request).
AUTH_USER, AUTH_PASSWORD = _env("AUTH_USER"), os.environ.get("AUTH_PASSWORD", "")
TRUST_PROXY_AUTH = _env("TRUST_PROXY_AUTH", "0") == "1"
LOCAL_NO_LOGIN_ENV = _env("LOCAL_NO_LOGIN", "")   # 1 / 0 = set on the container and wins; empty = the About tab decides
DIGEST_KEY = os.environ.get("DIGEST_KEY", "").strip()   # #39: a key Auditarr sends as X-Digest-Key to read /api/digest (the morning summary) while sign-in is on. That one address, nothing else
def digest_key_ok(path, headers):
    """True only for /api/digest with the right X-Digest-Key. A key under 16 characters is too easy to guess and counts as not set."""
    import hmac
    return len(DIGEST_KEY) >= 16 and path == "/api/digest" and hmac.compare_digest((headers.get("X-Digest-Key") or "").encode(), DIGEST_KEY.encode())
PROXY_HEADERS = ("X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Forwarded-Port", "X-Forwarded-Server", "X-Forwarded-Scheme", "X-Forwarded-Ssl", "X-Real-IP",
                 "X-Original-Forwarded-For", "X-Client-IP", "X-Cluster-Client-IP", "Forwarded", "Via", "CF-Connecting-IP", "CF-Ray", "CDN-Loop", "True-Client-IP", "Fastly-Client-IP",
                 "Tailscale-Funnel-Request")
def via_proxy(headers):
    """Did a reverse proxy, tunnel or CDN pass this request on? Any of their headers counts, even an empty one (2026-12-16: only a header
    with a value counted)."""
    return any(headers.get(h) is not None for h in PROXY_HEADERS)
def _addr(ip):
    """The client address as an ipaddress object (an IPv4 address inside IPv6 unwrapped), or None when it is not an address."""
    import ipaddress
    try: a = ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError: return None
    return getattr(a, "ipv4_mapped", None) or a
def _hostport(value, url=False):
    """(host, port or None) of a Host header ('example.com:8443', '[::1]:3092') or, with url=True, of an Origin or Referer (an http or https
    address). The scheme's usual port counts as none (80 or 443 for a Host header, which does not say its scheme). None when it cannot be read."""
    v = (value or "").strip()
    if not v: return None
    try:
        u = urllib.parse.urlsplit(v if url else "//" + v); host, port, scheme = u.hostname, u.port, u.scheme.lower()
    except ValueError: return None
    if not host or (url and scheme not in ("http", "https")): return None
    if port in (({"http": 80, "https": 443}[scheme],) if url else (80, 443)): port = None
    return host, port
def _loopback_name(hp):
    if not hp: return False
    a = _addr(hp[0]); return hp[0] == "localhost" or hp[0].endswith(".localhost") or bool(a and a.is_loopback)
def from_this_machine(ip, headers):
    """The container itself (or, with host networking, this machine): a loopback address, no proxy header, and nothing in the request that
    names another address. A reverse proxy on the same machine that adds no header of its own still passes on what the browser said: the
    domain it asked for (Host, unless the proxy rewrites it) and the page it came from (Origin, Referer). 2026-12-16: a loopback address alone
    counted, so such a proxy let every visitor past the sign-in."""
    a = _addr(ip)
    if a is None or not a.is_loopback or via_proxy(headers): return False
    for name in ("Host", "Origin", "Referer"):
        v = headers.get(name)
        if v is not None and not _loopback_name(_hostport(v, url=name != "Host")): return False
    return True
ROUTER_WARNING = "Only for a page your visitors reach from outside through a reverse proxy or tunnel (Nginx Proxy Manager, SWAG, Traefik, Caddy, Cloudflare Tunnel). If your router forwards this port straight to the app, leave it off: some routers make every outside visitor look like they are at home."
AUTH_CACHE = {}
def _pbkdf(password, salt): return hashlib.pbkdf2_hmac("sha256", (password or "").encode(), salt.encode(), 200_000).hex()
def _env_fp():
    """The container-settings password, slow-hashed like a page-set one (CodeQL #11/#12: a plain SHA-256 was quick to brute-force). Worked out once per password."""
    if "env-last" not in AUTH_CACHE or AUTH_CACHE["env-last"][0] != (AUTH_USER, AUTH_PASSWORD): AUTH_CACHE["env-last"] = ((AUTH_USER, AUTH_PASSWORD), _pbkdf(AUTH_PASSWORD, "dedupearr-env:" + AUTH_USER))
    return AUTH_CACHE["env-last"][1]
def account():
    """{"user", "source": "env"|"page", "fp": a fingerprint that changes with the password} or None (open page)."""
    if AUTH_USER and AUTH_PASSWORD: return {"user": AUTH_USER, "source": "env", "fp": _env_fp()}
    if "page" not in AUTH_CACHE:
        c = db()
        try: v = kv_get(c, "auth"); AUTH_CACHE["page"] = json.loads(v) if v else None
        finally: c.close()
    a = AUTH_CACHE["page"]
    return {"user": a["user"], "source": "page", "fp": a["hash"], "salt": a["salt"]} if a else None
def save_account(user, password):
    """Set (or with an empty password remove) the page account. Returns the stored record, never the password."""
    import secrets
    c = db()
    try:
        if not password: c.execute("DELETE FROM kv WHERE k='auth'"); c.commit(); AUTH_CACHE["page"] = None; return None
        if len(password) < 8: raise ValueError("the password needs at least 8 characters")
        user = (user or "admin").strip()[:64] or "admin"; salt = secrets.token_hex(16); rec = {"user": user, "salt": salt, "hash": _pbkdf(password, salt)}
        kv_set(c, "auth", json.dumps(rec)); AUTH_CACHE["page"] = rec; return rec
    finally: c.close()
def auth_on(): return account() is not None and not SANDBOX
def local_no_login():
    if LOCAL_NO_LOGIN_ENV in ("0", "1"): return LOCAL_NO_LOGIN_ENV == "1"
    c = db()
    try: return kv_get(c, "local_no_login") == "1"
    finally: c.close()
def direct_local(ip, headers):
    """A private or tailnet address AND none of the headers a reverse proxy, tunnel or CDN adds. Through a domain one of them is always
    there, so the domain keeps asking even though the proxy sits on a private address. A loopback address counts only as the container
    itself (from_this_machine), never as a proxy on the same machine."""
    import ipaddress
    a = _addr(ip)
    if a is None or via_proxy(headers): return False
    if a.is_loopback: return from_this_machine(ip, headers)
    return a.is_private or (a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10"))
def own_addresses(headers):
    """Where this request says Dedupearr was opened: the Host it came in on, the host a reverse proxy says it was asked for
    (X-Forwarded-Host, Forwarded: host=), and PUBLIC_URL. A set of (host, port or None)."""
    seen = [_hostport(headers.get("Host"))] + [_hostport(v) for v in (headers.get("X-Forwarded-Host") or "").split(",")]
    seen += [_hostport(v) for v in re.findall(r'(?i)(?:^|[;,\s])host="?([^";,\s]+)', headers.get("Forwarded") or "")]
    if PUBLIC_URL: seen.append(_hostport(PUBLIC_URL, url=True))
    return {x for x in seen if x}
def foreign_request(headers, need_json=True):
    """Why a change must be refused before anything else, or None. A web page elsewhere can make your browser send a request here, with your
    sign-in cookie or from inside your network (cross-site request forgery; 2026-12-16: a text/plain POST of {"sure": true} from another site
    emptied the holding bin). So a change must say it is JSON, which another site cannot make a browser send without asking first (and
    Dedupearr never says yes), and when the browser names the page it comes from (Origin, or Referer without it), that page must be at
    Dedupearr's own address (own_addresses). -> (status, sentence) or None. need_json=False for the sign-in form and Sign out."""
    if need_json and (headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
        return 415, "Dedupearr only takes a change from its own page, sent as JSON, so this one was refused and nothing changed."
    if (headers.get("Sec-Fetch-Site") or "").strip().lower() in ("cross-site", "same-site"):
        return 403, "Your browser says this change came from another web site, so it was refused and nothing changed. Make changes on Dedupearr's own page."
    src = headers.get("Origin")
    if src is None: src = headers.get("Referer")
    if src is None: return None   # not a browser page (a script, a health check, Auditarr): nothing to compare
    if _hostport(src, url=True) in own_addresses(headers): return None
    try: u = urllib.parse.urlsplit(src.strip()); shown = f"{u.scheme}://{u.netloc}"[:100] if u.scheme in ("http", "https") and u.netloc else "another address"
    except ValueError: shown = "another address"
    return 403, (f"This change came from a page at {shown}, not at Dedupearr's own address, so it was refused and nothing changed. If that is the address you open "
                 "Dedupearr at, set PUBLIC_URL to it on the container, or let your reverse proxy pass the Host header on.")
def session_secret():
    c = db()
    try:
        v = kv_get(c, "session_secret")
        if not v: import secrets; v = secrets.token_hex(32); kv_set(c, "session_secret", v)
        return v
    finally: c.close()
def session_cookie(days=30, now=None):
    import hmac; a = account(); exp = int((now or time.time()) + days * 86400); msg = f"{a['user']}|{exp}"
    return f"{msg}|{hmac.new(session_secret().encode(), (msg + '|' + a['fp']).encode(), 'sha256').hexdigest()}"
def session_user(cookie_header):
    """The signed-in user from the cookie, or None. A new password signs every browser out."""
    import hmac
    a = account()
    if not a: return None
    for part in (cookie_header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k != "dedupearr_s" or v.count("|") != 2: continue
        user, exp, sig = v.split("|")
        good = hmac.new(session_secret().encode(), f"{user}|{exp}|{a['fp']}".encode(), "sha256").hexdigest()
        if hmac.compare_digest(sig, good) and user == a["user"] and exp.isdigit() and int(exp) > time.time(): return user
    return None
def check_password(user, password):
    import hmac
    a = account()
    if not a: return False
    pw = _pbkdf(password, "dedupearr-env:" + AUTH_USER) if a["source"] == "env" else _pbkdf(password, a["salt"])
    return hmac.compare_digest((user or "").encode(), a["user"].encode()) & hmac.compare_digest(pw.encode(), a["fp"].encode())
def auth_state(who):
    a = account()
    return {"enabled": auth_on(), "user": a["user"] if a else "", "source": a["source"] if a else "", "local_no_login": local_no_login(),
            "local_env": LOCAL_NO_LOGIN_ENV in ("0", "1"), "via": who if who in ("lan", "local") else "", "warning": ROUTER_WARNING}
LOGIN_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Dedupearr - sign in</title>__ICON__
<style>:root{color-scheme:dark}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0f1419;color:#e6e9ee;font:15px/1.5 system-ui,sans-serif}
form{background:#141b22;border:1px solid #263039;border-radius:12px;padding:28px;width:min(340px,calc(100vw - 32px));box-sizing:border-box}h1{margin:0 0 16px;font-size:22px}
label{display:block;margin:12px 0 4px;color:#b6c0cb}input{width:100%;box-sizing:border-box;padding:10px;border-radius:8px;border:1px solid #263039;background:#0b0f14;color:#e6e9ee;font:inherit}
button{margin-top:18px;width:100%;padding:10px;border:0;border-radius:8px;background:#38bdf8;color:#0b0f14;font:600 15px system-ui,sans-serif;cursor:pointer}.err{color:#f87171;margin:10px 0 0}.hint{color:#95a0ad;font-size:13px}</style></head>
<body><form method="post" action="login"><h1>Dedupearr</h1><label for="u">User</label><input id="u" name="user" autocomplete="username" autofocus><label for="p">Password</label><input id="p" name="password" type="password" autocomplete="current-password">__ERR__<button>Sign in</button>
<p class="hint">Forgot it? Set <code>AUTH_USER</code> and <code>AUTH_PASSWORD</code> on the container: they replace the password set on the page.</p></form></body></html>"""

# ------------------------------------------------------------------------------------------------------------------- settings (P1.7) and setup (P4.1)
# Saved on the Settings and Setup tabs into the database in the config folder (kv 'settings'). A value set on the container always wins and
# shows as locked on the page ("set on the container; change it there"). FIX_MODE, HOLD_DAYS and the folders to scan stay container-only.
_HINT_DEFAULTS = {"LIBRARY_HINTS": "media,library,movies,movie,films,tv,shows,series,anime,plex,jellyfin",
                  "DOWNLOAD_HINTS": "torrents,torrent,downloads,download,complete,completed,incomplete,intermediate,seeding,seeds,usenet,nzb,nzbget,sabnzbd,qbittorrent,deluge",
                  "RECYCLE_HINTS": ".recycle,.trash,recycle,trash,.recyclebin,#recycle,@recycle,.trash-1000"}
SETTABLE = {   # name -> (group, kind, default, label, hint)
    "RECYCLE_DAYS": ("rules", "int", "30", "Days a file may sit in a recycle bin", "Older than this, a recycle-bin file counts as waste. Counted from when the file got into the bin, not from its own date."),
    "SEED_MIN_RATIO": ("rules", "num", "1.0", "Seeding ratio to reach", "A torrent is done seeding once it reaches this ratio (and the days below, as the rule says)."),
    "SEED_MIN_DAYS": ("rules", "num", "14", "Days of seeding to reach", "A torrent is done seeding after this many days (and the ratio above, as the rule says)."),
    "SEED_RULE": ("rules", "choice:auto,both,either", "auto", "Which of the two", "auto: private torrents need both, public ones either. both: always both. either: one is enough."),
    "MIN_SIZE_MB": ("rules", "int", "50", "Smallest file to judge (MB)", "Smaller video files, such as samples, are left out of every scan."),
    "SCAN_TIME": ("rules", "time", "04:30", "Nightly scan time", "Hours and minutes, in the container's time zone."),
    "LIBRARY_DIRS": ("rules", "dirs", "", "Library folders", "Only when their names do not say so: folders inside the scanned folders, separated by commas."),
    "DOWNLOAD_DIRS": ("rules", "dirs", "", "Download folders", "Only when their names do not say so: folders inside the scanned folders, separated by commas."),
    "RECYCLE_DIRS": ("rules", "dirs", "", "Recycle-bin folders", "Only when their names do not say so: folders inside the scanned folders, separated by commas."),
    "LIBRARY_HINTS": ("rules", "words", _HINT_DEFAULTS["LIBRARY_HINTS"], "Folder names that mean library", "A folder with one of these names is library. The folder names are read from the top down and the first one on any of the three lists decides. Separated by commas."),
    "DOWNLOAD_HINTS": ("rules", "words", _HINT_DEFAULTS["DOWNLOAD_HINTS"], "Folder names that mean downloads", "Separated by commas."),
    "RECYCLE_HINTS": ("rules", "words", _HINT_DEFAULTS["RECYCLE_HINTS"], "Folder names that mean a recycle bin", "A name that starts with a dot or a sign (.trash, #recycle) wins wherever it is; a plain word like trash counts from the top down, like the two lists above. Nothing below an arr's root folder or a library folder you named is ever a recycle bin by name. Separated by commas."),
    "SKIP_DIRS": ("rules", "skipdirs", "", "Folders the scan skips", "Full paths, separated by commas, such as /data/media/home-videos. Nothing inside them is scanned, judged or fixed. For a folder you keep out of Plex on purpose; Skip this folder on a row adds one."),
}
CONN_GROUPS = {"Sonarr": ["SONARR_URL", "SONARR_APIKEY"], "Radarr": ["RADARR_URL", "RADARR_APIKEY"], "Whisparr": ["WHISPARR_URL", "WHISPARR_APIKEY"], "Sportarr": ["SPORTARR_URL", "SPORTARR_APIKEY"],
               "Lidarr": ["LIDARR_URL", "LIDARR_APIKEY"], "Deluge": ["DELUGE_URL", "DELUGE_PASSWORD"], "NZBGet": ["NZBGET_URL", "NZBGET_USER", "NZBGET_PASSWORD"], "qBittorrent": ["QBIT_URL", "QBIT_USER", "QBIT_PASSWORD"],
               "rTorrent": ["RTORRENT_URL", "RTORRENT_USER", "RTORRENT_PASSWORD"], "Transmission": ["TRANSMISSION_URL", "TRANSMISSION_USER", "TRANSMISSION_PASSWORD"], "SABnzbd": ["SABNZBD_URL", "SABNZBD_APIKEY"], "Auditarr": ["AUDITARR_URL"], "Plex": ["PLEX_URL", "PLEX_TOKEN"]}
for _g, _names in CONN_GROUPS.items():
    for _n in _names: SETTABLE[_n] = ("conn:" + _g, "url" if _n.endswith("_URL") else "user" if _n.endswith("_USER") else "secret", "", {"url": "Address", "user": "User", "token": "Token"}.get(_n.rsplit("_", 1)[1].lower(), "API key" if _n.endswith("APIKEY") else "Password"), "")
SETTINGS = {}   # what the page saved
def _envset(name): return bool(os.environ.get(name, "").strip())
def group_locked(name):
    """A connection's address and its password go together: when any of them is set on the container, the page changes none of them,
    so a password from the container is never sent to an address typed on the page."""
    g = SETTABLE[name][0]
    return any(_envset(n) for n in CONN_GROUPS[g[5:]]) if g.startswith("conn:") else _envset(name)
def setting(name):
    """(effective raw value, source): container | page | default."""
    if _envset(name) or (SETTABLE[name][0].startswith("conn:") and group_locked(name)): return os.environ.get(name, "").strip(), "container"
    if name in SETTINGS: return str(SETTINGS[name]), "page"
    return SETTABLE[name][2], "default"
def validate_setting(name, value):
    """The cleaned value, or ValueError with a sentence a person understands."""
    _, kind, default, label, _ = SETTABLE[name]; v = str(value if value is not None else "").strip(); low = label[0].lower() + label[1:]
    if len(v) > 2000 or "\n" in v or "\r" in v: raise ValueError(f"{label}: that is too long or has a line break")
    if kind == "int":
        if not re.fullmatch(r"\d{1,6}", v) or not (1 <= int(v) <= (3650 if name == "RECYCLE_DAYS" else 100000)): raise ValueError(f"{label}: a whole number, 1 or more")
        return str(int(v))
    if kind == "num":
        try: f = float(v)
        except ValueError: raise ValueError(f"{label}: a number, such as 1 or 1.5") from None
        if not (0 <= f <= (1000 if "RATIO" in name else 3650)) or f != f: raise ValueError(f"{label}: a number between 0 and {1000 if 'RATIO' in name else 3650}")
        return f"{f:g}"
    if kind.startswith("choice:"):
        if v.lower() not in kind[7:].split(","): raise ValueError(f"{label}: one of {kind[7:].replace(',', ', ')}")
        return v.lower()
    if kind == "time":
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", v)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59: raise ValueError(f"{label}: hours and minutes, such as 04:30")
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    if kind == "dirs":
        out = []
        for d_ in [x.strip().rstrip("/") for x in v.split(",") if x.strip()]:
            if not d_.startswith("/") or "/.." in d_ + "/" or not any(d_ == r or d_.startswith(r.rstrip("/") + "/") for r in SCAN_ROOTS): raise ValueError(f"{label}: {d_} is not a folder inside the scanned folders ({', '.join(SCAN_ROOTS)})")
            out.append(d_)
        return ",".join(dict.fromkeys(out))
    if kind == "skipdirs":   # #38: any full path is taken; one outside the scanned folders is said on the page, not refused (it simply skips nothing)
        out, bad = parse_skip(v)
        if bad: raise ValueError(f"{label}: {bad[0]}")
        return ",".join(out)
    if kind == "words":
        ws = [x.strip().lower() for x in v.split(",") if x.strip()]
        if not ws: raise ValueError(f"{label}: keep at least one name; 'Use the default' brings the usual list back")
        if any("/" in w or len(w) > 60 for w in ws): raise ValueError(f"{label}: folder names only, without slashes")
        return ",".join(dict.fromkeys(ws))
    if kind == "url":
        if v and not re.fullmatch(r"https?://[A-Za-z0-9._\[\]:-]+(/[^\s]*)?", v): raise ValueError(f"{low[0].upper() + low[1:]} of {SETTABLE[name][0][5:]}: it must start with http:// or https:// and name a host, such as http://192.168.1.10:8989")
        return v.rstrip("/")
    return v   # user, secret
def refresh_globals():
    """Put the effective settings into the module's settings, the way the environment did at start."""
    g = globals(); val = lambda n: setting(n)[0]
    g["RECYCLE_DAYS"] = int(val("RECYCLE_DAYS") or 30); g["MIN_SIZE_MB"] = int(val("MIN_SIZE_MB") or 50); g["SCAN_TIME"] = val("SCAN_TIME") or "04:30"
    g["SEED_MIN_RATIO"] = float(val("SEED_MIN_RATIO") or 1.0); g["SEED_MIN_DAYS"] = float(val("SEED_MIN_DAYS") or 14); g["SEED_RULE"] = (val("SEED_RULE") or "auto").lower()
    for n in ("LIBRARY_DIRS", "DOWNLOAD_DIRS", "RECYCLE_DIRS"): g[n] = [x.strip().rstrip("/") for x in val(n).split(",") if x.strip()]
    for n in _HINT_DEFAULTS: g[n] = [x.strip().lower().rstrip("/") for x in (val(n) or _HINT_DEFAULTS[n]).split(",") if x.strip()]
    g["SKIP_DIRS"] = parse_skip(val("SKIP_DIRS"))[0]   # #38: an entry of the container's list that is not a usable folder is left out and named on the page
    for app in ARRS: ARRS[app].update(url=val(f"{app.upper()}_URL").rstrip("/"), key=val(f"{app.upper()}_APIKEY"))
    for kind, names in CONN_GROUPS.items():
        if kind not in CLIENTS: continue
        for n in names: CLIENTS[kind]["url" if n.endswith("_URL") else "user" if n.endswith("_USER") else "key" if n.endswith("APIKEY") else "password"] = val(n).rstrip("/") if n.endswith("_URL") else val(n)
        src = setting(names[0])[1]
        if CLIENTS[kind]["url"]: CLIENT_SOURCE[kind] = "container" if src == "container" else "page"
        else: CLIENT_SOURCE.pop(kind, None)
    g["AUDITARR_URL"] = val("AUDITARR_URL").rstrip("/"); g["PLEX_URL"] = val("PLEX_URL").rstrip("/"); g["PLEX_TOKEN"] = val("PLEX_TOKEN")
def load_settings(c=None):
    own = c is None; c = c or db()
    try: raw = kv_get(c, "settings"); SETTINGS.clear(); SETTINGS.update({k: v for k, v in (json.loads(raw) if raw else {}).items() if k in SETTABLE})
    except (ValueError, AttributeError) as e: log(f"settings: the saved settings could not be read ({e}); the container's and the defaults apply")
    finally:
        if own: c.close()
    refresh_globals()
def settings_view():
    """GET /api/settings: every setting with its value, where it comes from and whether the page may change it. Passwords and keys are never sent back."""
    items = []
    for name, (group, kind, default, label, hint) in SETTABLE.items():
        v, src = setting(name)
        items.append({"name": name, "group": group, "kind": kind, "label": label, "hint": hint, "default": default, "source": src, "locked": group_locked(name),
                      "value": "" if kind == "secret" else v, "saved": bool(v) if kind == "secret" else None})
        if kind == "skipdirs": items[-1]["notes"] = [f"{f}: {n}" for f in SKIP_DIRS if (n := skip_note(f))] + [f"Left out: {b}" for b in parse_skip(v)[1]]   # #38: said where the list is edited
    return {"items": items, "groups": list(CONN_GROUPS), "fixed": {"FIX_MODE": FIX_MODE, "SCAN_ROOTS": SCAN_ROOTS, "HOLD_DAYS": HOLD_DAYS}}
def save_settings(c, body, who, record=True):
    """POST /api/settings {"set": {name: value}, "reset": [names]} -> (code, obj). Values set on the container are refused by name.
    A change to the folders the scan skips (#38) closes or brings back their rows at once; record=False when /api/skip writes its own line."""
    changes = body.get("set") if isinstance(body.get("set"), dict) else {}; reset = body.get("reset") if isinstance(body.get("reset"), list) else []
    unknown = [k for k in list(changes) + reset if k not in SETTABLE]
    if unknown: return 400, {"error": f"not a setting this page can change: {', '.join(map(str, unknown))[:200]}"}
    locked = [k for k in list(changes) + reset if group_locked(k)]
    if locked: return 409, {"error": f"{SETTABLE[locked[0]][3]}{' of ' + SETTABLE[locked[0]][0][5:] if SETTABLE[locked[0]][0].startswith('conn:') else ''} is set on the container, so it is changed there, not here"}
    if "SKIP_DIRS" in list(changes) + reset and (SCANNING["on"] or FIXING["path"]): return 409, {"error": SAY_SKIP_BUSY}
    new = dict(SETTINGS)
    try:
        for k, v in changes.items():
            v = validate_setting(k, v)
            if SETTABLE[k][1] == "secret" and v == "" and not body.get("clear_" + k): continue   # an empty password box means 'keep the saved one'
            if v == SETTABLE[k][2]: new.pop(k, None)
            else: new[k] = v
    except ValueError as e: return 400, {"error": str(e)}
    for k in reset: new.pop(k, None)
    for g, names in CONN_GROUPS.items():   # a new address forgets the old password, so a saved password never goes to an address it was not typed for
        u = names[0]
        if new.get(u, "") != SETTINGS.get(u, "") and SETTINGS.get(u):
            for n in names[1:]:
                if SETTABLE[n][1] == "secret" and n not in changes: new.pop(n, None)
    old = dict(SETTINGS); kv_set(c, "settings", json.dumps(new)); load_settings(c)
    changed = sorted(k for k in set(new) | set(old) if new.get(k) != old.get(k))   # names only: a password never reaches the log
    closed, back = apply_skip(c) if "SKIP_DIRS" in changed else (0, 0)
    if record: record_action(c, "on", "settings", "settings", f"by {who or 'the page'}", "changed: " + ", ".join(changed)[:400] if changed else "nothing changed")
    rules = [k for k in changed if SETTABLE[k][0] == "rules" and k != "SKIP_DIRS"]
    note = (("Saved. The next scan uses it" + ("; press Scan now to see the change." if rules else ".")) if set(changed) - {"SKIP_DIRS"} else "Saved.") if changed else "Nothing changed."
    if "SKIP_DIRS" in changed: note += f" Skipped folders: {_rows(closed)} left the list" + (f", {_rows(back)} came back" if back else "") + "."
    return 200, {"ok": True, "note": note, "settings": settings_view(), "closed": closed, "back": back}
def _rows(n): return f"{n} row{'s' if n != 1 else ''}"
# ---------------------------------------------------------------------------------------------- folders the scan skips (#38)
def scan_roots(): return sorted({os.path.normpath(r) for r in SCAN_ROOTS if str(r).strip()}, key=len, reverse=True)   # deepest first
def skip_note(folder):
    """What is worth saying about one skipped folder, or '' when it simply works: it holds a whole scanned folder, lies outside every scanned
    folder (the scan never looks there anyway), or is not there at all."""
    roots = scan_roots(); p = os.path.normpath(folder)
    if (whole := next((r for r in sorted(roots) if inside(r, p)), None)): return SAY_SKIP_WHOLE_ROOT.format(root=whole)
    for r in roots:
        if p.startswith(r.rstrip("/") + "/"): return "" if os.path.isdir(p) else SAY_SKIP_MISSING   # the disk is asked only about a path inside a scanned folder
    return SAY_SKIP_OUTSIDE
def skip_devs():
    """#38: the disks that hold a skipped folder the scan would otherwise look in. A download with a name this scan did not see, on one of
    these disks, may have it in the skipped folder: removing that download would free nothing. A folder outside every scanned folder changes nothing."""
    out = set(); roots = scan_roots()
    for f in SKIP_DIRS:
        if not any(inside(f, r) or inside(r, f) for r in roots): continue
        try: out.add(os.stat(f).st_dev)   # the folder itself, never what is inside it
        except OSError: pass
    return out
def skip_offer(verdicts, px=None):
    """#38: for each row about a whole folder (outside Plex's folders, or a folder no name explains), the folder its "Skip this folder" button
    skips: the highest folder below the scanned folder that holds files of the row's kind only (a library folder holds no downloads or recycle
    bins), none of Plex's folders, and neither the holding bin nor the lock folder. -> {path: folder}. A file straight in a scanned folder gets
    none: skipping a whole scanned folder is done with SCAN_ROOTS."""
    want = sorted(p for p, v in verdicts.items() if v[0] in SKIP_OFFER)
    if not want: return {}
    roots = scan_roots(); root_of = lambda p: next((r for r in roots if inside(p, r)), "")
    kinds = {}   # folder -> the kinds of file below it
    for p, v in verdicts.items():
        r = root_of(p); d = os.path.dirname(p)
        while len(d) > len(r):
            k = kinds.setdefault(d, set())
            if v[1] in k: break   # the folders above already know this kind
            k.add(v[1]); d = os.path.dirname(d)
    keep = [f for f, _ in ((px or {}).get("folders") or [])] + [f for f, _ in ((px or {}).get("unread") or [])] + [os.path.normpath(HOLDING_DIR), os.path.normpath(LOCK_DIR)]
    out = {}; ok = {}
    for p in want:
        r = root_of(p); chain = []; d = os.path.dirname(p)
        if not r: continue
        while len(d) > len(r): chain.append(d); d = os.path.dirname(d)
        for d in reversed(chain):   # from the top down: the first folder that holds nothing of another kind
            if kinds.get(d) != {verdicts[p][1]}: continue
            if d not in ok: ok[d] = not any(inside(k, d) for k in keep)
            if ok[d]: out[p] = d; break
    return out
def apply_skip(c, now=None):
    """#38: make the rows match the skip list at once. A newly skipped folder's rows close, and are kept aside, so taking the folder off the list
    brings back exactly those rows: each one whose file is still the same file (same disk, inode and size). -> (closed, back)."""
    now = now or time.time()
    try: was = json.loads(kv_get(c, "skip_applied") or "[]")
    except ValueError: was = []
    if was == list(SKIP_DIRS): return 0, 0   # nothing changed since the rows were last put in step
    closed = back = 0
    for r in c.execute("SELECT * FROM skipped_row").fetchall():   # 1. folders taken off the list: their rows come back
        if (f := skipped_folder(r["path"])):
            if f != r["folder"]: c.execute("UPDATE skipped_row SET folder=? WHERE path=?", (f, r["path"]))   # still inside another skipped folder
            continue
        c.execute("DELETE FROM skipped_row WHERE path=?", (r["path"],))
        try: fr, vr = json.loads(r["file"] or "null"), json.loads(r["verdict"] or "null"); st = os.lstat(r["path"])
        except (ValueError, OSError): continue   # gone since: the next scan says what is there now
        if not isinstance(vr, dict) or not stat_regular(st) or (isinstance(fr, dict) and (st.st_dev, st.st_ino, st.st_size) != (fr.get("dev"), fr.get("ino"), fr.get("size"))): continue   # changed while skipped: judged afresh by the next scan
        for table, row in (("file", fr), ("verdict", vr)):
            if not isinstance(row, dict): continue
            have = {x[1] for x in c.execute(f"PRAGMA table_info({table})")}; cols = [k for k in row if k in have]   # only columns this build has (a row kept by an older build)
            c.execute(f"INSERT OR IGNORE INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [row[k] for k in cols])
        back += 1
    if SKIP_DIRS:   # 2. newly skipped folders: their rows leave the list now, not at the next scan
        files = {r["path"]: dict(r) for r in c.execute("SELECT * FROM file")}
        for r in c.execute("SELECT * FROM verdict").fetchall():
            if not (f := skipped_folder(r["path"])): continue
            c.execute("INSERT OR REPLACE INTO skipped_row(path,folder,at,verdict,file) VALUES(?,?,?,?,?)", (r["path"], f, now, json.dumps(dict(r)), json.dumps(files.get(r["path"]))))
            c.execute("DELETE FROM verdict WHERE path=?", (r["path"],)); closed += 1
        for p in files:
            if skipped_folder(p): c.execute("DELETE FROM file WHERE path=?", (p,))
    kv_set(c, "skip_applied", json.dumps(list(SKIP_DIRS))); c.commit()
    if closed or back: log(f"skipped folders: {closed} row(s) left the list, {back} came back")
    return closed, back
def skip_info(c):
    """#38: the skip list for the page, Setup and About: every folder, what is worth saying about it, how many rows it took off the list, and the
    entries of the container's SKIP_DIRS that could not be used. Never hidden: a skip nobody sees would look like files that vanished."""
    raw, src = setting("SKIP_DIRS"); n = {r["folder"]: r["n"] for r in c.execute("SELECT folder, COUNT(*) AS n FROM skipped_row GROUP BY folder")}
    return {"folders": [{"path": f, "note": skip_note(f), "rows": n.get(f, 0)} for f in SKIP_DIRS], "locked": group_locked("SKIP_DIRS"), "source": src, "left_out": parse_skip(raw)[1]}
def hidden_library(c):
    """#29: the hidden folders (a name that starts with a dot) that the scan judged as library, each top-most one once, with its files and size
    (a file with two names in it counted once). Such a folder is usually another app's bin or cache: Auditarr's trash went unnoticed this way.
    A folder named in LIBRARY_DIRS, or one above it, was chosen on purpose; a skipped folder is never walked, so nothing in it is here."""
    roots = scan_roots(); chosen = [os.path.normpath(x) for x in LIBRARY_DIRS]; out = {}; seen = set()
    for r in c.execute("SELECT path, dev, ino, size FROM file WHERE kind='library'"):
        root = next((x for x in roots if inside(r["path"], x)), "")
        if not root: continue
        d = root
        for part in os.path.relpath(r["path"], root).split("/")[:-1]:
            d = os.path.join(d, part)
            if part.startswith(".") and not any(inside(x, d) for x in chosen): break
        else: continue
        f = out.setdefault(d, {"path": d, "files": 0, "bytes": 0}); f["files"] += 1
        if (d, r["dev"], r["ino"]) not in seen: seen.add((d, r["dev"], r["ino"])); f["bytes"] += r["size"]
    return [dict(f, size_h=human(f["bytes"])) for f in sorted(out.values(), key=lambda f: (-f["bytes"], f["path"]))]
def hidden_info(c):
    """#29: for About: the hidden folders the last scan judged as library, without those skipped since, and one plain sentence about them."""
    try: found = json.loads(kv_get(c, "hidden_library") or "[]")
    except ValueError: found = []
    folders = [f for f in found if isinstance(f, dict) and not skipped_folder(str(f.get("path") or ""))]; locked = group_locked("SKIP_DIRS"); n = len(folders)
    text = (f"{'These hidden folders were' if n != 1 else 'This hidden folder was'} treated as part of your library: " + "; ".join(f"{f['path']} ({_files(f['files'])}, {f['size_h']})" for f in folders)
            + f". {'They are' if n != 1 else 'It is'} often another app's bin or cache. If {'one' if n != 1 else 'it'} should not count, "
            + ("add it to the folders to skip on the container." if locked else "skip it.")) if n else ""
    return {"folders": folders, "locked": locked, "text": text}
def skip_refusal(path, twin=None):
    """#38: why a fix may not touch this file (or the file it would be linked to), or ''. Asked by name, before any lock or look at the disk."""
    if skipped_folder(path): return SAY_SKIP_FIX
    if twin and skipped_folder(twin): return SAY_SKIP_FIX_TWIN
    return ""
def ui_skip(c, body, who=""):
    """POST /api/skip {"folder": "/data/media/home-videos", "remove": false}: put a folder on the skip list, or take it off (Undo). Saved like the
    Settings tab; its rows close at once or come back. -> (code, obj)"""
    if group_locked("SKIP_DIRS"): return 409, {"error": SAY_SKIP_LOCKED}
    try: folder = norm_skip(body.get("folder") if isinstance(body.get("folder"), str) else "")
    except ValueError as e: return 400, {"error": str(e)}
    remove = body.get("remove") is True; cur = list(SKIP_DIRS); same = {"folder": folder}
    if remove and folder not in cur: return 200, {"ok": True, "changed": False, "note": SAY_SKIP_NOT_LISTED.format(folder=folder), **same, "skip": skip_info(c)}
    if not remove and folder in cur: return 200, {"ok": True, "changed": False, "note": SAY_SKIP_ALREADY.format(folder=folder), **same, "skip": skip_info(c)}
    if not remove and (parent := skipped_folder(folder)): return 200, {"ok": True, "changed": False, "note": SAY_SKIP_INSIDE.format(folder=folder, parent=parent), **same, "skip": skip_info(c)}
    new = [f for f in cur if f != folder] if remove else cur + [folder]
    code, obj = save_settings(c, {"set": {"SKIP_DIRS": ",".join(new)}}, who, record=False)
    if code != 200: return code, obj
    n = obj["back"] if remove else obj["closed"]; warn = skip_note(folder) if not remove else ""
    note = (SAY_SKIP_REMOVED if remove else SAY_SKIP_ADDED).format(folder=folder, rows=_rows(n)) + (f" {warn}" if warn else "")
    record_action(c, "on", "skip", folder, f"{'taken off the skip list' if remove else 'skipped'} by {who or 'the page'}", f"{_rows(n)} {'came back' if remove else 'left the list'}")
    return 200, {"ok": True, "changed": True, "note": note, "warning": warn, "closed": obj["closed"], "back": obj["back"], **same, "skip": skip_info(c)}
def write_allowed(ip, headers, refusal):
    """May this request change anything? -> (yes, why not). One rule for every change: with sign-in on, a signed-in person may (the request
    has passed the sign-in by now). Without it, only a browser on your own network talking to the port directly, or the container itself,
    like the first password: through a domain nobody may point your apps somewhere else, run a fix or empty the holding bin."""
    if auth_on(): return True, ""
    if direct_local(ip, headers): return True, ""
    return False, refusal
def settings_writable(ip, headers):
    """May this request change settings? The rule of every change (write_allowed); on the public demo, never."""
    if SANDBOX: return False, "This is the public demo: its settings are fixed."
    return write_allowed(ip, headers, "Settings can only be changed from your own network while the page has no sign-in. Turn on Protect the page (About tab) to change them from anywhere.")
_NO_SIGN_IN = " from your own network while the page has no sign-in. Turn on Protect the page (About tab) to {} from anywhere."
WRITE_REFUSAL = {   # every change but the settings (above) and the password (its own rule): what the page says when write_allowed says no. 2026-12-16: fixes and the holding bin were open to anyone who reached the page
    "/api/fix": "Fixes can only be run" + _NO_SIGN_IN.format("run them"), "/api/fix_all": "Fixes can only be run" + _NO_SIGN_IN.format("run them"),
    "/api/purge": "The holding bin can only be emptied" + _NO_SIGN_IN.format("empty it"), "/api/restore": "Files can only be put back" + _NO_SIGN_IN.format("put them back"),
    "/api/ignore": "Rows can only be hidden" + _NO_SIGN_IN.format("hide them"), "/api/unignore": "Rows can only be shown again" + _NO_SIGN_IN.format("show them"),
    "/api/skip": "Folders can only be skipped" + _NO_SIGN_IN.format("skip them"),
    "/api/scan": "A scan can only be started" + _NO_SIGN_IN.format("start one") + " The nightly scan runs either way.",
    "/api/setup/test": "Connections can only be tested" + _NO_SIGN_IN.format("test them"), "/api/local_login": "This setting can only be changed" + _NO_SIGN_IN.format("change it")}
def change_allowed(path, ip, headers):
    """May this request make the change at `path` (a key of WRITE_REFUSAL)? -> (yes, why not). The rule of the settings, except on the public
    demo, where every button works on its fake disk."""
    if SANDBOX: return True, ""
    return write_allowed(ip, headers, WRITE_REFUSAL[path])

def test_connection(name):
    """POST /api/setup/test: ask one arr or client with what is saved now (never with what a request sends). Reads only. -> (ok, sentence)"""
    try:
        if name.lower() in ARRS:
            cfg = ARRS[name.lower()]
            if not cfg["url"] or not cfg["key"]: return False, f"{name} has no address or API key yet. Type them above and press Save first."
            j = http_json(f"{cfg['url']}/api/{api_v(name.lower())}/system/status", headers={"X-Api-Key": cfg["key"]}, timeout=15)
            if not isinstance(j, dict) or not j.get("version"): return False, f"Something answered at {name}'s address, but not {name} (a sign-in page or another app)."
            return True, f"{name} answered (version {str(j['version'])[:20]})."
        if name == "Auditarr":
            if not AUDITARR_URL: return False, "Auditarr has no address yet. Type it above and press Save first."
            j = http_json(AUDITARR_URL + "/api/changed", timeout=15)
            if not isinstance(j, dict) or not isinstance(j.get("files"), list): return False, "Something answered at Auditarr's address, but not Auditarr's list of changed files (an older Auditarr, or a sign-in page)."
            return True, f"Auditarr answered: it lists {len(j['files'])} files it changed."
        if name == "Plex":
            if not PLEX_URL: return False, "Plex has no address yet. Type it above and press Save first."
            try: secs = plex_sections(15)
            except urllib.error.HTTPError: raise
            except ValueError as e: return False, f"Plex did not give its libraries: {plex_error(e)}."
            return True, f"Plex answered: {len(secs)} librar{'y' if len(secs) == 1 else 'ies'}" + (f" ({', '.join(s['title'] for s in secs)[:120]})" if secs else "") + "."
        if name in READERS:
            cfg = CLIENTS[name] if CLIENTS[name]["url"] else active_cfg(name)   # #46: after a restart, the address the last scan used
            if not cfg or not cfg.get("url"): return False, f"{name} has no address yet, and none of your arrs lists it. Type it above and press Save first."
            before = json.loads(json.dumps(CLIENT_STATUS))
            try: got = READERS[name](cfg, 15); n = CLIENT_STATUS.get(_who(name, cfg)["client"], {}).get("n", 0)
            finally: CLIENT_STATUS.clear(); CLIENT_STATUS.update(before)   # a test is not a scan: About keeps what the last scan learned
            return True, f"{name} answered: it knows {n} {'jobs' if name in USENET else 'torrents'} ({len(got)} files and folders)."
        return False, "Dedupearr does not know that app."
    except urllib.error.HTTPError as e: return False, f"{name} answered with an error ({e.code}{': the key, token or password was refused' if e.code in (401, 403) else ''})."
    except Exception as e: return False, f"{name} did not answer: {(str(e).replace(PLEX_TOKEN, '(the token)') if PLEX_TOKEN else str(e))[:160]}."

def _mounts():
    """The mounts this container sees (/proc/self/mountinfo): mount point, the folder of its source it shows, filesystem."""
    out = []
    try:
        with open("/proc/self/mountinfo") as fh:
            for line in fh:
                a, _, b = line.partition(" - "); pa, pb = a.split(), b.split()
                if len(pa) >= 5 and pb: out.append({"point": pa[4].replace("\\040", " "), "root": pa[3].replace("\\040", " "), "fs": pb[0]})
    except OSError: pass
    return out
def _mount_of(path, mounts):
    best = None
    for m in mounts:
        p = m["point"].rstrip("/") or "/"
        if (p == "/" or path == p or path.startswith(p + "/")) and (best is None or len(p) > len(best["point"].rstrip("/") or "/")): best = m
    return best
def mount_test(c, mounts=None):
    """P4.1, the shared-mount test: can a library file and a download be one file? Two answers, from what is known without guessing:
    Dedupearr's own view (are the library and the downloads on one mount here) and each arr's import history (does it move files between
    two different top folders, which inside its container usually means two mounts and therefore a copy for every import).
    -> {"ok": True | False | None, "lead": sentence, "lines": [{"level", "text"}]}"""
    mounts = _mounts() if mounts is None else mounts; lines = []
    rows = c.execute("SELECT path, dev, kind FROM file WHERE kind IN ('library','download')").fetchall()
    lib = [r for r in rows if r["kind"] == "library"]; dl = [r for r in rows if r["kind"] == "download"]
    links = c.execute("SELECT COUNT(*) FROM verdict WHERE code='REAL_COPY'").fetchone()[0]; twice = c.execute("SELECT COUNT(*) FROM verdict WHERE code IN ('DUPLICATE_COPY','DUPLICATE_HEADER')").fetchone()[0]
    ok = None
    if not lib or not dl:
        lead = "Scan first: the test needs at least one library file and one download." if not rows else f"The last scan found {'no library files' if not lib else 'no downloads'}, so there is nothing to compare. Check the folder names on the Settings tab."
    else:
        mp = lambda rs: sorted({(_mount_of(r["path"], mounts) or {"point": "/"})["point"] for r in rs}); lm, dm = mp(lib), mp(dl)
        same_dev = bool({r["dev"] for r in lib} & {r["dev"] for r in dl})
        if set(lm) & set(dm) and same_dev:
            ok = True; lead = "Your library and your downloads sit on one mount here, so a download and its library file can be one file."
            lines.append({"level": "ok", "text": f"The last scan found {links} library file{'s that share their' if links != 1 else ' that shares its'} bytes with a download: hardlinks work." if links else "No library file shares its bytes with a download yet." + (" Your arrs copy instead of linking; see below." if twice else "")})
        else:
            ok = False; cp = os.path.commonpath(lm + dm) if lm and dm else "/"
            lead = (f"Your library ({', '.join(lm)}) and your downloads ({', '.join(dm)}) are two separate mounts here, so they can never be one file, and Make them one file cannot work."
                    if not set(lm) & set(dm) else "Your library and your downloads are on two different disks or shares, so a hardlink cannot join them.")
            lines.append({"level": "warn", "text": f"The one-line change: mount the folder on your server that holds both once, for example -v /mnt/user/data:{cp if cp != '/' else '/data'}, instead of one -v line for each, and point Dedupearr's scanned folders at the folders inside it."})
    lines += unraid_lines(c, rows, mounts)   # P4.2: says something on an Unraid user share only
    lay = LAYOUT
    if not lay:
        try: lay = json.loads(kv_get(c, "arr_layout") or "{}")
        except ValueError: lay = {}
    for app, L in sorted(lay.items()):
        if not isinstance(L, dict) or not L.get("from") or not L.get("to"): continue
        A = app.capitalize()
        if L["from"] == L["to"]: lines.append({"level": "ok", "text": f"{A} takes downloads and puts the library under one folder ({L['from']}), so it can link instead of copying."})
        else:
            lines.append({"level": "warn", "text": f"{A} takes its downloads from {L['from']} and puts the library in {L['to']}. If those are two mounts in {A}'s own container, {A} copies every import instead of linking it. The one-line change there: give {A} one mount for both, for example /data, with the downloads at /data/torrents and the library at /data/media."})
            ok = False   # something to change, even when Dedupearr's own view is fine
    return {"ok": ok, "lead": lead, "lines": lines}
def _status_for(st, kind, url):
    """The last scan's line for the client at this address (D5: two of a kind each have their own), else the line for its kind."""
    cid = client_id(kind, url) if url else ""
    return next((v for v in st.values() if isinstance(v, dict) and cid and v.get("cid") == cid), None) or st.get(kind) or next((v for v in st.values() if isinstance(v, dict) and v.get("kind") == kind), {})
def setup_view(c):
    """GET /api/setup: the shared-mount test, what the arrs list, and what each connection said on the last scan."""
    st = client_status(); conns = []
    for g, names in CONN_GROUPS.items():
        u, src = setting(names[0])
        if g in CLIENTS and not u and (a := next((a for a in remembered_clients().values() if a["kind"] == g and a.get("url")), None)): u, src = a["url"], "arr"   # #22: also after a restart
        known = plex_status() if g == "Plex" else auditarr_status() if g == "Auditarr" else _status_for(st, g, u) if g in CLIENTS else st.get(g) or st.get(g.capitalize()) or {}   # Plex and Auditarr keep their own status, not among the download clients (#37)
        conns.append({"name": g, "kind": "arr" if g.lower() in ARRS else "auditarr" if g == "Auditarr" else "plex" if g == "Plex" else "usenet" if g in USENET else "torrent", "fields": names, "url": u, "source": src, "locked": group_locked(names[0]),
                      "status": ("ok" if known.get("ok") else "warn") if known else "", "note": str(known.get("note") or "")[:200]})
    return {"mount": mount_test(c), "discovered": discovery(), "connections": conns, "skip": skip_info(c)}

# ------------------------------------------------------------------------------------------------------------------- http
ICON_LINK = '<link rel="icon" type="image/png" href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAACNElEQVR42u2bO27DMAyGRUFbhy5ZOmY0kCvkGEXOaPQYuUKAjBm9ePHQNe3QqkhcS9aDpF7m4iWO+f2kJFKWQXjY6+7tSxRg0ziA62+hFuhQMWTN8C4MUCu4azbIVuBNbLIVeBOjFI0bcES/62/e91xPe5b5ALDhQ2BTiTKNA6AIQAlNKUa0AC7gMY5S//80DgCY8NTjluK5QQLMneAAp/LBW4DHB6cAx/ZHYo/JXMQgEaBGUxiK5zAHJBEghRDYwzBYgOtp/88Z7CXKtQ6IESUqAzSczQGqiRMr2xS2MyX1AmgC2JyMEYRjTkEVADv6HOW2yhGcc8VR1OBUqwCWEF69wBpwDnWArw/RQ4C7CsRecWRJ8BTPb74ZkpTjsYS+QGE6sTVDWzPUeDNEAXuWB3G8X/IuhW3OxYhyloe/6+79M/9mCDMLNLy28eNFCCHQhciyGZrDazveL6LrM5oDyJqh32jP4SmaIYUJjxGVcQH+J+2XJ9rY7EPfEsOGp15xVA7gNnjTpIclBEsztBZZX/hkzVBIxDWcCRITPsQ/stfjLmAx8Mlej/usAjbAUPgsDkj4LEFLRY1JgDk89aZrtACujpoqO1uhU2Q3SNn+Um24AMfx2K6/WbNgKfpcG67AeT7YZdxzG+uusIadX1MatHBCPJsMyFIAnw+MarNpHGDLgE0A4fedXU3p/5QBLYnwyLoNAZMyLUR/MQNqFmGJzQpbS5VoC6oMvbEG+NUMKDUjfAL3DbciWR5v94twAAAAAElFTkSuQmCC">'
UI_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui.html")
class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
    def _json(self, code, obj, cookie=None):
        b = json.dumps(obj, default=str).encode(); self.send_response(code); self.send_header("Content-Type", "application/json")
        if cookie: self.send_header("Set-Cookie", cookie)
        self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    MAX_BODY = 8 * 1024 * 1024   # 'Move all' sends at most 500 paths; nothing the page sends comes near this
    def _body(self):
        """The request's JSON object: {} for an empty body, None when it is not a JSON object or is larger than anything the page sends
        (2026-12-16: a list, a broken length or a huge body ended in an error or a hung request)."""
        try: n = int(self.headers.get("Content-Length") or 0)
        except ValueError: return None
        if n < 0 or n > self.MAX_BODY: return None
        if not n: return {}
        try: b = json.loads(self.rfile.read(n)); json.dumps(b, ensure_ascii=False).encode("utf-8")   # text that cannot be written down as text (half a character) is not from the page
        except (ValueError, RecursionError): return None
        return b if isinstance(b, dict) else None
    def _auth(self):
        """-> the user ('' when the page is open), or None when a sign-in is needed."""
        if not auth_on(): return ""
        ip = self.client_address[0]
        u = session_user(self.headers.get("Cookie"))
        if u: return u
        if from_this_machine(ip, self.headers): return "local"   # the container itself (health checks, a page bot inside it), never a proxy on the same machine
        if direct_local(ip, self.headers) and local_no_login(): return "lan"
        if TRUST_PROXY_AUTH and (self.headers.get("Remote-User") or self.headers.get("X-Remote-User")): return self.headers.get("Remote-User") or self.headers.get("X-Remote-User")
        return None
    def _login_page(self, bad=False, note="", code=None):
        from html import escape
        err = '<p class="err">Wrong user or password.</p>' if bad else f'<p class="err">{escape(note)}</p>' if note else ""
        b = LOGIN_HTML.replace("__ICON__", ICON_LINK).replace("__ERR__", err).encode()
        self.send_response(code or (401 if bad else 200)); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def _redirect(self, to, cookie=None):
        self.send_response(303); self.send_header("Location", to); self.send_header("Cache-Control", "no-store")
        if cookie is not None: self.send_header("Set-Cookie", cookie)
        self.end_headers()
    def do_GET(self):
        p = self.path.split("?")[0]
        try:
            if p == "/login": return self._login_page()
            if p == "/logout":
                if foreign_request(self.headers, need_json=False): return self._redirect("./")   # a page elsewhere cannot sign you out
                return self._redirect("login", "dedupearr_s=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
            who = self._auth() if p != "/health" else ""
            if who is None and digest_key_ok(p, self.headers): who = "digest"   # #39: Auditarr with the shared key, for the summary only
            if who is None: return self._json(401, {"error": "sign in first"}) if p.startswith("/api/") else self._redirect("login")
            if p in ("/", "/index.html"):
                b = open(UI_PATH, "rb").read(); self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
            c = db()
            try:
                if p == "/api/state": return self._json(200, dict(state(c), auth=auth_state(who)))
                if p == "/api/about": return self._json(200, about(c))
                if p == "/api/actions": return self._json(200, {"actions": actions(c), "fix_mode": FIX_MODE})
                if p == "/api/digest": return self._json(200, digest(c))
                if p == "/api/settings": ok_, why = settings_writable(self.client_address[0], self.headers); return self._json(200, dict(settings_view(), writable=ok_, why_not=why))
                if p == "/api/setup": ok_, why = settings_writable(self.client_address[0], self.headers); return self._json(200, dict(setup_view(c), writable=ok_, why_not=why))
                if p == "/health":
                    last = c.execute("SELECT finished, note FROM run ORDER BY id DESC LIMIT 1").fetchone()
                    ok = last and last["note"] == "ok" and time.time() - last["finished"] < 2 * 86400; nb = nightly_bot()
                    return self._json(200 if (ok or not last) and (not nb or nb["ok"]) else 503, {"ok": bool(ok) and (not nb or nb["ok"]), "version": VERSION, "revision": REVISION, "nightly_bot": {k: nb.get(k) for k in ("ts", "passed", "total", "ok")} if nb else None})
            finally: c.close()
            self._json(404, {"error": "not found"})
        except Exception as e:
            note_error("request failed: " + str(e)); self._json(500, {"error": str(e)})
    def do_POST(self):
        p = self.path.split("?")[0]
        bad = foreign_request(self.headers, need_json=p != "/login")   # first of all, the sign-in form too: only Dedupearr's own page may change anything here
        if bad:
            log(f"a change from {self.client_address[0]} was refused: it did not come from Dedupearr's own page")
            return self._login_page(note=bad[1], code=bad[0]) if p == "/login" else self._json(bad[0], {"error": bad[1]})
        if p == "/login":
            try: n = int(self.headers.get("Content-Length") or 0)
            except ValueError: n = 0
            form = urllib.parse.parse_qs((self.rfile.read(n) if 0 < n < 4096 else b"").decode("utf-8", "replace"))
            if auth_on() and check_password((form.get("user") or [""])[0], (form.get("password") or [""])[0]):
                secure = "; Secure" if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" else ""
                return self._redirect("./", f"dedupearr_s={session_cookie()}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000{secure}")
            time.sleep(1.5); log(f"sign-in refused from {self.client_address[0]}"); return self._login_page(bad=True)
        who = self._auth()
        if who is None: return self._json(401, {"error": "sign in first"})
        body = self._body()
        if body is None: return self._json(400, {"error": "Dedupearr could not read that request: it is not a JSON object, or it is far larger than anything its page sends. Nothing changed."})
        try:
            if p in ("/api/setpassword", "/api/local_login") and SANDBOX: return self._json(403, {"error": SANDBOX_NOTE})
            if p == "/api/setpassword":
                a = account()
                if a and a["source"] == "env": return self._json(409, {"error": "the sign-in is set by AUTH_USER and AUTH_PASSWORD on the container; change it there"})
                if a and not check_password(a["user"], str(body.get("current") or "")): return self._json(403, {"error": "the current password is needed to change it"})
                ip = self.client_address[0]
                if not a and not (direct_local(ip, self.headers) or (TRUST_PROXY_AUTH and self.headers.get("Remote-User"))):
                    return self._json(403, {"error": "set the first password from your own network (the page's address and port), not through the internet"})
                try: rec = save_account(str(body.get("user") or "admin"), str(body.get("password") or "") if not body.get("off") else "")
                except ValueError as e: return self._json(400, {"error": str(e)})
                c = db()
                try: record_action(c, "on", "settings", "sign-in", f"by {who or ip}", "sign-in turned on" if rec else "sign-in turned off")
                finally: c.close()
                if not rec: return self._json(200, {"ok": True, "note": "Sign-in is off: anyone who can reach the page can open it."})
                secure = "; Secure" if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" else ""
                return self._json(200, {"ok": True, "note": "Sign-in is on. This browser stays signed in; others are asked."}, cookie=f"dedupearr_s={session_cookie()}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000{secure}")
            if p in WRITE_REFUSAL:   # every other change: the rule of the settings (with sign-in on, a signed-in person; without, only your own network)
                ok_, why = change_allowed(p, self.client_address[0], self.headers)
                if not ok_: return self._json(403, {"error": why})
            if p == "/api/local_login":
                if LOCAL_NO_LOGIN_ENV in ("0", "1"): return self._json(409, {"error": f"LOCAL_NO_LOGIN={LOCAL_NO_LOGIN_ENV} is set on the container; change it there"})
                on = bool(body.get("on")); c = db()
                try: kv_set(c, "local_no_login", "1" if on else "0"); record_action(c, "on", "settings", "sign-in", f"by {who or self.client_address[0]}", "no sign-in on the home network" if on else "sign-in everywhere")
                finally: c.close()
                return self._json(200, {"ok": True, "note": "On your own network the page opens without a sign-in; through your domain it still asks." if on else "The page asks for a sign-in everywhere, your own network too."})
            if SANDBOX and not sandbox_rate_ok((self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()):
                return self._json(429, {"error": f"slow down: the demo allows {SANDBOX_RATE} clicks a minute per visitor"})
            if p == "/api/settings":   # P1.7 / P4.1: the same sign-in as every other change, and without one only from your own network
                ok_, why = settings_writable(self.client_address[0], self.headers)
                if not ok_: return self._json(403, {"error": why})
                c = db()
                try: code, obj = save_settings(c, body, who or self.client_address[0])
                finally: c.close()
                return self._json(code, obj)
            if p == "/api/setup/test":
                name = str(body.get("name") or "")
                if not name: return self._json(400, {"error": "which app?"})
                ok_, note = test_connection(name); return self._json(200, {"ok": ok_, "note": note})
            if p == "/api/scan":
                if SCANNING["on"]: return self._json(200, {"ok": True, "note": "a scan is already running"})
                if FIXING["path"]: return self._json(200, {"ok": True, "note": "a fix is still comparing two big files; scan when it is done"})
                threading.Thread(target=scan, daemon=True).start(); return self._json(200, {"ok": True, "note": "scan started; the page updates itself"})
            if p == "/api/fix":
                path = str(body.get("path") or "")
                if not path: return self._json(400, {"error": "which file?"})
                c = db()
                try: code, obj = ui_fix(c, path, background=True)
                except Exception as e: note_error(f"fix failed for {path}: {e!r}"); return self._json(500, {"error": f"the fix stopped with an error and is written on the About tab: {e}"})   # 2026-11-14: a press answered 'Failed to fetch' and nothing said why
                finally: c.close()
                if not obj.get("dry_run"): log(f"fix {obj.get('kind', '')} -> {'started' if code == 202 else code} for {path}")
                return self._json(code, obj)
            if p == "/api/fix_all":
                paths = body.get("paths")
                if not isinstance(paths, list) or not paths or not all(isinstance(x, str) and x for x in paths): return self._json(400, {"error": "which files?"})
                c = db()
                try: code, obj = ui_fix_all(c, paths)
                except Exception as e: note_error(f"move all failed: {e!r}"); return self._json(500, {"error": f"the move stopped with an error and is written on the About tab: {e}"})
                finally: c.close()
                if code == 200: log(f"fix all -> {obj['done']} moved, {len(obj['skipped'])} left alone")
                return self._json(code, obj)
            if p == "/api/purge":
                c = db()
                try: code, obj = ui_purge(c, body.get("sure"), body.get("ids"))
                except Exception as e: note_error(f"emptying the holding bin failed: {e!r}"); return self._json(500, {"error": f"it stopped with an error and is written on the About tab: {e}"})
                finally: c.close()
                return self._json(code, obj)
            if p == "/api/restore":
                try: hid = int(body.get("id"))
                except (TypeError, ValueError, OverflowError): return self._json(400, {"error": "which file?"})
                if not 0 < hid < 2 ** 63: return self._json(400, {"error": "which file?"})   # no record has a number like that
                c = db()
                try: code, obj = restore_held(c, hid)
                finally: c.close()
                return self._json(code, obj)
            if p == "/api/skip":   # #38: a folder kept out of Plex on purpose, put on the skip list (or taken off: Undo)
                c = db()
                try: code, obj = ui_skip(c, body, who or self.client_address[0])
                finally: c.close()
                return self._json(code, obj)
            if p in ("/api/ignore", "/api/unignore"):
                path = str(body.get("path") or "")
                if not path: return self._json(400, {"error": "which file?"})
                c = db()
                try:
                    if p == "/api/ignore": c.execute("INSERT OR REPLACE INTO ignored(path, at) VALUES(?,?)", (path, time.time())); note = "hidden from Needs you; it stays in Everything"
                    else: c.execute("DELETE FROM ignored WHERE path=?", (path,)); note = "back in Needs you"
                    c.commit()
                finally: c.close()
                return self._json(200, {"ok": True, "note": note})
            self._json(404, {"error": "not found"})
        except Exception as e:
            note_error("request failed: " + str(e)); self._json(500, {"error": str(e)})

def serve(port=HTTP_PORT, block=True):
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start(); log(f"{APP} {VERSION} listening on :{port}")
    if block:
        try: t.join()
        except KeyboardInterrupt: pass
    return srv

def scheduler():
    """A scan when the day's SCAN_TIME comes round, and one at start if the last one is more than 20 hours old."""
    c = db(); last = c.execute("SELECT finished FROM run WHERE note='ok' ORDER BY id DESC LIMIT 1").fetchone(); c.close()
    if not last or time.time() - last["finished"] > 20 * 3600: threading.Thread(target=scan, daemon=True).start()
    while True:
        try: hh, mm = (int(x) for x in SCAN_TIME.split(":"))   # read each night: the Settings tab can change it
        except ValueError: hh, mm = 4, 30
        now = datetime.datetime.now(); nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now: nxt += datetime.timedelta(days=1)
        wait = (nxt - now).total_seconds()
        if wait > 60: time.sleep(60); continue   # look again every minute, so a new time from the Settings tab counts tonight
        time.sleep(max(1, wait))
        try: scan()
        except Exception: pass
        try: send_digest()   # also after a failed scan: the message then says so
        except Exception as e: note_error("the morning message failed: " + repr(e))
        time.sleep(61)   # never twice for one night

def main():
    ap = argparse.ArgumentParser(description=f"{APP}: {TAGLINE}")
    ap.add_argument("--daemon", action="store_true", help="serve the page and scan on a schedule")
    ap.add_argument("--scan", action="store_true", help="scan once and print the summary")
    ap.add_argument("--json", action="store_true", help="print the full state as JSON after --scan")
    ap.add_argument("--digest", action="store_true", help="print the morning message; with --send, also push it to NTFY_URL")
    ap.add_argument("--send", action="store_true", help="with --digest: send it now")
    a = ap.parse_args()
    try: load_settings()   # P1.7: what the Settings and Setup tabs saved (the container's settings still win)
    except Exception as e: log(f"settings: could not load the saved settings ({e}); the container's and the defaults apply")
    if a.digest:
        c = db(); d = digest(c); print(d["title"] + "\n" + d["text"])
        if a.send: print("sent" if ntfy(d["title"], d["text"], d["priority"], d["click"]) else "not sent (NTFY_URL is not set, or the topic refused it)")
        c.close(); return 0
    if a.scan:
        r = scan(); c = db(); s = state(c); c.close()
        if a.json: print(json.dumps(s, indent=1, default=str))
        else:
            print(s["lead"])
            for code, n in sorted(s["counts"].items(), key=lambda x: -x[1]): print(f"  {LABEL[code]:<26} {n:>6}   {s['wasted_by_h'][code]:>9} wasted")
        return 0 if r else 1
    if a.daemon:
        lock_sweep()   # markers left from before a restart mean nothing now
        try: c0 = db(); reconcile_holding(c0); c0.close()   # #47: a move cut short by the restart is finished or undone before anything else
        except Exception as e: note_error(f"holding bin: could not settle moves cut short: {e}")
        try: c0 = db(); apply_skip(c0); c0.close()   # #38: a skip list changed on the container takes its rows off the page before the next scan
        except Exception as e: note_error(f"skipped folders: could not put the rows in step: {e}")
        threading.Thread(target=scheduler, daemon=True).start(); serve(); return 0
    ap.print_help(); return 2

if __name__ == "__main__": sys.exit(main())
