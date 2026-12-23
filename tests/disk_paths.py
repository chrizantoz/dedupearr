"""#31 (from #30): every helper a fix uses that touches the disk gets only a path from the scan's record. #30: the holding-bin fix looked the path
up in the record, but took the shared lock first, and the lock looks the file up on the disk.

The validator, as the code does it today: THE RECORD LOOKUP. A row is read with c.execute("SELECT ... FROM file | verdict | held ...") and from then
on the row's own value is used, never the value the request brought (hold_file: f = c.execute("SELECT path FROM file WHERE path=?", ...).fetchone();
path = f["path"]). Everything a request brings, and everything the download clients say right now, is unrecorded until it goes through that lookup.

1. Static (ast, no import): from the request functions (ENTRIES) every module function they reach is walked, in statement order. A name is unrecorded
   when it came from the request or the clients and was not since replaced by a value read through the record lookup. A call to a helper on
   dedupearr.DISK_HELPERS with an unrecorded argument fails the test. Also failing: a call in those functions that touches the disk through os, shutil
   or open but is not on DISK_HELPERS, and a name on DISK_HELPERS that does not exist.
   Limits (conservative on purpose): it follows names, not values. Anything computed from an unrecorded name is unrecorded (a filter in a
   comprehension does not clean it); a row of the record stays recorded whatever is done to it; after an if, a name cleaned in only one branch is still
   unrecorded; calls are followed by name inside dedupearr.py only (and threading.Thread(target=...)). ALLOW lists the reviewed exceptions, each with
   its reason; KNOWN lists what this test found and #31 reports without fixing (it fails once the finding is gone, so the entry is removed).
2. Runtime: the same requests on the fake disk with the fake clients, a spy on every disk helper. A file the scan never recorded, sent to every request,
   is never handed to any of them; and during real fixes (a relink, an orphan, an old recycle-bin file, Put back, Delete all now) every path the spy
   sees is a recorded file, the holding bin, the lock folder, a relink's spare name beside a recorded file, or a folder above one of them.
Run: python tests/disk_paths.py   Exit 1 on failure."""
import ast, os, re, sys, time, socket, tempfile, atexit, shutil, builtins
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT); sys.path.insert(0, os.path.dirname(__file__))
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:400]}]"))

SRC = open(os.path.join(ROOT, "dedupearr.py"), encoding="utf-8").read(); TREE = ast.parse(SRC)
FUNCS = {n.name: n for n in TREE.body if isinstance(n, ast.FunctionDef)}
HELPERS = set(next(ast.literal_eval(n.value) for n in TREE.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "DISK_HELPERS"))
ENTRIES = {"ui_fix": {"path"}, "ui_fix_all": {"paths"}, "restore_held": {"hid"}, "ui_purge": {"sure", "ids"}}   # POST /api/fix, /api/fix_all, /api/restore, /api/purge
RECORD_SQL = re.compile(r"\bFROM (file|verdict|held)\b")
UNRECORDED = {"ask_clients_now", "ask_each", "read_arr_clients"}   # what the download clients and the arrs say right now: never the scan's record
PURE = {"os.path.join", "os.path.dirname", "os.path.basename", "os.path.normpath", "os.path.splitext", "os.path.relpath", "os.path.abspath", "os.environ.get", "os.getpid", "os.fdopen", "os.sep"}
VALIDATORS = {"client_file": "the second accepted validator (#31): a file a download client names that the record does not know comes out of it only when "
                         "it is an absolute, normalised name inside the scanned folders and, resolved, still that name (no link out); its result is a checked path"}
ALLOW = {("path_check", "os.path.isdir"): "a folder a client names, asked only after it is checked to be inside SCAN_ROOTS; read-only, and no fix changes a folder"}
KNOWN = {}   # #31's one finding (remove_fix looked at a torrent's other files on the disk before the record) is fixed; the guard enforces it

def dotted(f):
    if isinstance(f, ast.Name): return f.id
    if isinstance(f, ast.Attribute): b = dotted(f.value); return b + "." + f.attr if b else ""
    return ""
def is_record(call):   # the validator: c.execute("SELECT ... FROM file|verdict|held ...") and .fetchone()/.fetchall() on it
    f = call.func
    if isinstance(f, ast.Attribute) and f.attr in ("fetchone", "fetchall") and isinstance(f.value, ast.Call): return is_record(f.value)
    if not (isinstance(f, ast.Attribute) and f.attr == "execute" and call.args): return False
    sql = call.args[0]; text = sql.value if isinstance(sql, ast.Constant) else "".join(v.value for v in sql.values if isinstance(v, ast.Constant)) if isinstance(sql, ast.JoinedStr) else ""
    return isinstance(text, str) and bool(RECORD_SQL.search(text)) and text.lstrip().upper().startswith("SELECT")

class Walk:
    """One pass over one function: T = its unrecorded names, in statement order. Collects sink findings and call edges."""
    def __init__(self, fn, T, edges, found, disk):
        self.fn, self.edges, self.found, self.disk, self.local, self.done = fn, edges, found, disk, {}, set(); self.stmts(FUNCS[fn].body, set(T))
    def bad(self, e, T):   # is this expression unrecorded?
        if isinstance(e, ast.Name): return e.id in T
        if isinstance(e, ast.Call):
            if is_record(e) or dotted(e.func) in VALIDATORS: return False
            if dotted(e.func) in UNRECORDED: return True
            return any(self.bad(a, T) for a in e.args + [k.value for k in e.keywords]) or (isinstance(e.func, ast.Attribute) and self.bad(e.func.value, T))
        if isinstance(e, ast.Attribute) and e.attr == "lastrowid": return False   # the id the database gives a new row: nothing a request or a client brought
        if isinstance(e, (ast.Subscript, ast.Attribute)): return self.bad(e.value, T)   # a row of the record stays recorded
        if isinstance(e, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            T2 = self.comp(e, T); return any(self.bad(x, T2) for x in ([e.key, e.value] if isinstance(e, ast.DictComp) else [e.elt]))
        if isinstance(e, ast.Lambda): return False
        if isinstance(e, ast.IfExp): return self.bad(e.body, T) or self.bad(e.orelse, T)   # a if test else b is a or b; the test only picks
        return any(self.bad(x, T) for x in ast.iter_child_nodes(e) if isinstance(x, ast.expr))
    def comp(self, e, T):
        T2 = set(T)
        for g in e.generators: self.bind(g.target, self.bad(g.iter, T2), T2)
        return T2
    def bind(self, tgt, b, T):
        for n in ast.walk(tgt):
            if isinstance(n, ast.Name): (T.add if b else T.discard)(n.id)
    def assign(self, tgt, val, T):
        if isinstance(tgt, (ast.Subscript, ast.Attribute)):   # row["id"] = x: an unrecorded x taints the row; a recorded one does not clean it
            if self.bad(val, T): self.bind(tgt, True, T)
            return
        if isinstance(tgt, (ast.Tuple, ast.List)) and isinstance(val, (ast.Tuple, ast.List)) and len(tgt.elts) == len(val.elts):
            bs = [self.bad(v, T) for v in val.elts]
            for t, b in zip(tgt.elts, bs, strict=True): self.bind(t, b, T)
        else: self.bind(tgt, self.bad(val, T), T)
    def expr(self, e, T):   # look at every call in an expression; := binds
        if e is None: return
        if isinstance(e, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            T2 = set(T)
            for g in e.generators:
                self.expr(g.iter, T2); self.bind(g.target, self.bad(g.iter, T2), T2)
                for cond in g.ifs: self.expr(cond, T2)
            for x in ([e.key, e.value] if isinstance(e, ast.DictComp) else [e.elt]): self.expr(x, T2)
            return
        if isinstance(e, ast.Lambda): return
        for x in ast.iter_child_nodes(e):
            if isinstance(x, ast.expr): self.expr(x, T)
        if isinstance(e, ast.NamedExpr): self.bind(e.target, self.bad(e.value, T), T)
        if isinstance(e, ast.Call):
            name = dotted(e.func); args = e.args + [k.value for k in e.keywords]
            if name in HELPERS and any(self.bad(a, T) for a in args): self.found.append((self.fn, name, e.lineno))
            if (name.startswith(("os.", "shutil.")) or name == "open") and name not in PURE: self.disk.append((self.fn, name, e.lineno))
            if name in FUNCS: self.edge(name, e.args, {k.arg: k.value for k in e.keywords if k.arg}, T)
            if name in self.local:   # a function defined inside this one (path_check's there(d)): walked again with what this call hands it
                fd = self.local[name]; ps = [a.arg for a in fd.args.args]; badp = frozenset(ps[i] for i, a in enumerate(e.args) if i < len(ps) and self.bad(a, T))
                if badp and (name, badp) not in self.done: self.done.add((name, badp)); self.stmts(fd.body, (T - set(ps)) | badp)
            if name in ("threading.Thread",):
                kw = {k.arg: k.value for k in e.keywords}; tgt = dotted(kw.get("target")) if kw.get("target") is not None else ""
                if tgt in FUNCS: self.edge(tgt, list(getattr(kw.get("args"), "elts", [])), {}, T)
    def edge(self, callee, args, kws, T):
        params = [a.arg for a in FUNCS[callee].args.args]; bad = {params[i] for i, a in enumerate(args) if i < len(params) and self.bad(a, T)}
        bad |= {k for k, v in kws.items() if self.bad(v, T)}; self.edges.setdefault(callee, set()).update(bad)
    def stmts(self, body, T):
        for s in body:
            if isinstance(s, ast.Assign):
                self.expr(s.value, T)
                for t in s.targets: self.assign(t, s.value, T)
            elif isinstance(s, (ast.AugAssign, ast.AnnAssign)):
                self.expr(s.value, T)
                if s.value is not None and self.bad(s.value, T): self.bind(s.target, True, T)
                elif isinstance(s, ast.AnnAssign) and s.value is not None: self.bind(s.target, False, T)
            elif isinstance(s, ast.For):
                self.expr(s.iter, T); self.bind(s.target, self.bad(s.iter, T), T)
                for _ in (0, 1): self.stmts(s.body, T)   # twice: what one round leaves unrecorded reaches the next
                self.stmts(s.orelse, T)
            elif isinstance(s, (ast.If, ast.While)):
                self.expr(s.test, T); A, B = set(T), set(T); self.stmts(s.body, A); self.stmts(s.orelse, B); T.clear(); T.update(A | B)
            elif isinstance(s, ast.Try):
                for part in (s.body, *[h.body for h in s.handlers], s.orelse, s.finalbody): self.stmts(part, T)
            elif isinstance(s, ast.With):
                for it in s.items:
                    self.expr(it.context_expr, T)
                    if it.optional_vars is not None: self.bind(it.optional_vars, self.bad(it.context_expr, T), T)
                self.stmts(s.body, T)
            elif isinstance(s, ast.FunctionDef): self.local[s.name] = s; self.stmts(s.body, T - {a.arg for a in s.args.args})   # a closure sees what its function saw
            else:
                for x in ast.iter_child_nodes(s):
                    if isinstance(x, ast.expr): self.expr(x, T)

param_bad = {f: set(p) for f, p in ENTRIES.items()}
while True:   # follow the calls until nothing new is reached or newly unrecorded
    edges, found, disk = {}, [], []
    for fn in list(param_bad): Walk(fn, param_bad[fn], edges, found, disk)
    grew = False
    for callee, bad in edges.items():
        if callee not in param_bad or not bad <= param_bad[callee]: param_bad.setdefault(callee, set()).update(bad); grew = True
    if not grew: break
reach = set(param_bad)
check("static: the walk reaches every fix: hold, relink, remove, orphan, the whole torrent, Put back, Delete all now, the background relink",
      {"hold_file", "_hold_file", "relink_fix", "_relink_fix", "remove_fix", "orphan_fix", "remove_pack", "restore_held", "_restore_held", "purge_holding", "relink_job", "lock_take", "_settle"} <= reach, sorted(reach))
check("static: the request's path reaches hold_file unrecorded, and is replaced there by the record lookup before the lock (#30)", "path" in param_bad.get("hold_file", set()) and not any(f[0] == "hold_file" for f in found), param_bad.get("hold_file"))
missing = sorted({f"{n} ({fn}:{ln})" for fn, n, ln in disk if n not in HELPERS})
check("static: every call that touches the disk in those functions is on DISK_HELPERS", not missing, missing)
gone = sorted(h for h in HELPERS if h not in FUNCS and not (h == "open" or (h.startswith("os.") and hasattr(os.path if h.startswith("os.path.") else os, h.rsplit(".", 1)[1]))))
check("static: every name on DISK_HELPERS exists", not gone, gone)
hits = sorted(set(found)); keyed = {(fn, n) for fn, n, _ in hits}
fails = [f"{fn} hands {n} an unrecorded path (dedupearr.py:{ln})" for fn, n, ln in hits if fn not in VALIDATORS and (fn, n) not in ALLOW and (fn, n) not in KNOWN]
check("static: client_file, the second validator, is reached and asks the disk nothing about a client's path but os.path.realpath", "client_file" in reach and {n for fn, n, _ in hits if fn == "client_file"} == {"os.path.realpath"}, [h for h in hits if h[0] == "client_file"])
check("static: no helper that touches the disk gets a path that skipped the record lookup", not fails, "; ".join(fails))
for (fn, n), why in KNOWN.items():
    ln = next((ln for f, h, ln in hits if (f, h) == (fn, n)), None)
    check(f"static: known finding still there, {fn} -> {n} (dedupearr.py:{ln}); when it is fixed, remove it from KNOWN", ln is not None, why)
check("static: every allowed exception is still needed", all(k in keyed for k in ALLOW), [k for k in ALLOW if k not in keyed])

# ---------------------------------------------------------------- runtime: the same requests on the fake disk, with a spy on every disk helper
TMP = tempfile.mkdtemp(prefix="dedupearr-diskpaths-"); DATA = os.path.join(TMP, "data")
atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # the fake disk goes when the test ends, pass or fail (#36)
import fake_disk, mock_clients  # noqa: E402
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
now = time.time(); P = fake_disk.build(DATA, now); P.update(mock_clients.extra_files(DATA, fake_disk.blob)); world = mock_clients.world_for(P, DATA); srv = mock_clients.start(world, port)
os.environ.update(CONFIG_DIR=os.path.join(TMP, "config"), SCAN_ROOTS=DATA, MIN_SIZE_MB="1", HASH_BUDGET_MB="100", CLIENT_TIMEOUT="5", FIX_MODE="on", SEED_MIN_RATIO="1.0", SEED_MIN_DAYS="14", SEED_RULE="both", **mock_clients.env_for(f"http://127.0.0.1:{port}"))
import dedupearr as d  # noqa: E402
fake_disk.planted_times(d); d.scan(now=now); c = d.db()
SEEN = []; real = {}
def spy(name, owner, attr):
    f = getattr(owner, attr); real[name] = (owner, attr, f)
    def wrapped(*a, **k):
        if sys._getframe(1).f_code.co_filename == d.__file__: SEEN.extend((name, x) for x in a if isinstance(x, str) and x.startswith("/"))   # the app's own calls, not urllib's
        return f(*a, **k)
    setattr(owner, attr, wrapped)
def spying(on):
    if on:
        for h in d.DISK_HELPERS:
            if h == "open": spy(h, builtins, "open")
            elif h.startswith("os.path."): spy(h, os.path, h.rsplit(".", 1)[1])
            elif h.startswith("os."): spy(h, os, h[3:])
            else: spy(h, d, h)
    else:
        for owner, attr, f in real.values(): setattr(owner, attr, f)
        real.clear()
U = fake_disk.blob(os.path.join(DATA, "torrents", "tv", "Never.Scanned.S01E01.mkv"), 2, "never-scanned")   # on the disk, in no record
SEEN.clear(); spying(True)
try:
    got = [d.ui_fix(c, U), d.ui_fix_all(c, [U]), d.hold_file(c, U, "bin", "a test"), d.restore_held(c, 987654)]
finally: spying(False)
check("runtime: a file the scan never recorded, sent to fix, fix all, the holding bin itself and Put back, is refused", got[0][0] == 404 and got[1][1]["done"] == 0 and got[2][0] == 409 and got[3][0] == 404, [g[0] for g in got])
check("runtime: ... and no helper that touches the disk was ever handed it (#30: not even the lock)", not any(p == U for _, p in SEEN), [x for x in SEEN if x[1] == U][:3])
byp = {i["path"]: i for i in d.state(c)["items"]}
todo = [p for p in (P["dup_dl"], P["look_dl"], P["bin_old"]) if byp.get(p, {}).get("fixable")]
check("runtime: the fake disk offers a relink, an orphan and an old recycle-bin file to fix", len(todo) == 3, [(k, byp.get(P[k], {}).get("code"), byp.get(P[k], {}).get("fix_kind")) for k in ("dup_dl", "look_dl", "bin_old")])
def recorded():
    files = {r["path"] for r in c.execute("SELECT path FROM file")} | {r["twin"] for r in c.execute("SELECT twin FROM verdict WHERE twin IS NOT NULL")}
    return files | {r[k] for r in c.execute("SELECT orig, held FROM held") for k in ("orig", "held")}
def fair(p, rec):
    up = {os.path.dirname(x) for x in rec}; ups = set()
    for x in up:
        while x and x not in ups and x != "/": ups.add(x); x = os.path.dirname(x)
    return (p in rec or p in ups or any(p == r or p.startswith(r.rstrip("/") + "/") for r in (d.HOLDING_DIR, d.LOCK_DIR))
            or (os.path.basename(p).startswith(".dedupearr-relink-") and os.path.dirname(p) in up) or any(p == r for r in d.SCAN_ROOTS) or os.path.isdir(p))
odd = []; codes = []
for p in todo:
    rec = recorded(); SEEN.clear(); spying(True)
    try: codes.append(d.ui_fix(c, p)[0])
    finally: spying(False)
    odd += [x for x in SEEN if x != ("open", "/proc/self/mountinfo") and not fair(x[1], rec)]
hid = c.execute("SELECT id FROM held WHERE orig=? AND restored IS NULL", (P["look_dl"],)).fetchone()
for call in ((lambda: d.restore_held(c, hid["id"])) if hid else None, lambda: d.ui_purge(c, True, [h["id"] for h in d.holding(c)["items"]])):
    if not call: continue
    rec = recorded(); SEEN.clear(); spying(True)
    try: codes.append(call()[0])
    finally: spying(False)
    odd += [x for x in SEEN if not fair(x[1], rec)]
check("runtime: the relink, the orphan, the old recycle-bin file, Put back and Delete all now all ran", codes == [200] * 5, codes)
check("runtime: during them every path a disk helper got was from the record (or the holding bin, the lock folder, a relink's spare name, a folder above)", not odd, odd[:4])
# #31's finding: a remove fix looked at a torrent's other files, as the client names them, on the disk before the record knew them. Now a file the
# record does not know is checked by client_file first (behaviour as before for a sample, an .nfo, a large .rar); one that fails is never looked at
scary = P["other_dl"]; T = next(t for t in world["deluge"] if t["id"] == "scary"); T0 = list(T["files"]); T["seeding_time"] = 20 * 86400; d.scan(now=now)   # past the seeding rule
here = os.path.dirname(scary); OUT = fake_disk.blob(os.path.join(TMP, "elsewhere", "Big.Outside.mkv"), 2, "outside")   # large, outside the scanned folders
def fix_with(names, fails=False):
    T["files"] = T0 + names; world["_remove_fails"] = fails; SEEN.clear(); spying(True)
    try: return d.ui_fix(c, scary)
    finally: spying(False); world.pop("_remove_fails"); T["files"] = T0
RAR = fake_disk.blob(os.path.join(here, "Scary.Movie.2026.Extras.rar"), 2, "scary-rar"); code, obj = fix_with([os.path.basename(RAR)])
check("runtime: a torrent that also lists a large .rar the scan never judges is refused as before (no verdict)", code == 409 and "no verdict" in obj.get("error", "") and os.path.exists(scary) and "_removed" not in world, (code, obj))
LNK = os.path.join(here, "Scary.Movie.2026.Link.mkv"); os.symlink(OUT, LNK); code, obj = fix_with([os.path.basename(LNK)])
check("runtime: a torrent that also lists a link to a large file outside the scanned folders is refused, and says why", code == 409 and "not looked at" in obj.get("error", "") and os.path.exists(scary) and "_removed" not in world, (code, obj))
check("runtime: ... and the disk was asked nothing about it but where it leads (no exists, size or stat)", not any(p in (LNK, OUT) and n != "os.path.realpath" for n, p in SEEN), [x for x in SEEN if x[1] in (LNK, OUT)][:3])
SAM = os.path.join(here, "Sample", "Scary.Movie.2026.sample.mkv"); os.makedirs(os.path.dirname(SAM)); open(SAM, "wb").write(b"s" * 4096)
NFO = os.path.join(here, "Scary.Movie.2026.nfo"); open(NFO, "w").write("release notes")
code, obj = fix_with(["Sample/" + os.path.basename(SAM), os.path.basename(NFO)], fails=True)
check("runtime: a torrent that also lists a small sample video and an .nfo goes on as before (last, as a Put back drops the row; the client is asked, refuses here, the file goes back)", code == 502 and "back in its place" in obj.get("error", "") and os.path.exists(scary), (code, obj))
check("runtime: ... and each was checked by client_file before its size was asked", [n for n, p in SEEN if p == SAM][:1] == ["os.path.realpath"], [x for x in SEEN if x[1] == SAM][:3])
SEEN.clear(); spying(True)
try: got = [d.client_file(OUT), d.client_file(os.path.join(DATA, "torrents", "..", "..", "elsewhere", "Big.Outside.mkv")), d.client_file("Big.Outside.mkv")]
finally: spying(False)
check("runtime: client_file refuses a file outside the scanned folders, a name that climbs out with '..', and a relative name, without asking the disk", got == [None, None, None] and not SEEN, (got, SEEN[:3]))
srv.shutdown(); bad = results.count(False); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
