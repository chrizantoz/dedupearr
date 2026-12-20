"""A fake Docker host for docs/dedupearr-deploy.sh, shared by tests/deploy_promote.py, tests/deploy_rollback.py, tests/deploy_gate.py and tests/deploy_fresh.py.

The whole script runs, unchanged, with a fake `docker` and `curl` first on PATH and a test dedupearr-deploy.env (DEPLOY_ENV). The fake docker keeps
its world in world.json: tags {name: image id}, labels {image id: labels or null}, digests {image id: registry digest}, containers {name: image id},
and the /api/state each container answers (production's, staging's; prod_scan_age = how long ago production finished its scan, and
"prod_after_scan" = what production answers once it has scanned again). `docker run` records which image a container runs and the settings file it
was given; `docker exec ... /api/state` answers from the world. The fake curl records each phone message. Nothing here touches a real Docker.
"""
import atexit, json, os, shutil, stat, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SCRIPT = os.environ.get("DEPLOY_SCRIPT") or os.path.join(ROOT, "docs", "dedupearr-deploy.sh")
REPO = "ghcr.io/chrizantoz/dedupearr"
KEY = "io.github.chrizantoz.new-kinds"
TMP = tempfile.mkdtemp(prefix="dedupearr-deploy-"); atexit.register(shutil.rmtree, TMP, ignore_errors=True)   # every fake host lives in here and goes with the test (#36)

FAKE_DOCKER = """#!%s
import json, os, sys, time
D = os.environ["D"]; a = sys.argv[1:]; P = os.path.join(D, "world.json"); W = json.load(open(P))
open(os.path.join(D, "docker.log"), "a").write(" ".join(a) + "\\n")
resolve = lambda r: W["tags"].get(r, r)
def save(): json.dump(W, open(P, "w"), indent=1)
def opt(name):
    return a[a.index(name) + 1] if name in a else ""
if a[0] == "pull":
    if W.get("pull_fails"): sys.exit(1)
    W["tags"].update(W.get("on_pull") or {}); save(); sys.exit(0)
if a[0] == "tag":
    W["tags"][a[2]] = resolve(a[1]); save(); sys.exit(0)
if a[0] == "rm":
    for n in a[1:]: W["containers"].pop(n, None)
    save(); sys.exit(0)
if a[0] == "image" and a[1] == "inspect":
    rid = resolve(a[2]); fmt = opt("--format")
    if rid not in W["labels"]: sys.exit(1)
    if ".Config.Labels" in fmt: print(json.dumps(W["labels"][rid]))
    elif "RepoDigests" in fmt:
        if not W["digests"].get(rid): print(""); sys.stderr.write("template: index out of range\\n"); sys.exit(1)
        print(W["digests"][rid])
    elif ".Id" in fmt: print(rid)
    sys.exit(0)
if a[0] == "inspect":
    if a[1] not in W["containers"]: sys.exit(1)
    print(W["containers"][a[1]]); sys.exit(0)
if a[0] == "run":
    name, img = opt("--name"), a[-1]; rid = resolve(img)
    if rid not in W["labels"] or rid in W.get("broken", []) or name in W.get("broken_names", []): sys.exit(125)
    env = open(opt("--env-file")).read() if opt("--env-file") else ""
    W["containers"][name] = rid; W["runs"].append({"name": name, "image": img, "id": rid, "args": a, "env": env})
    if name.endswith("-staging"): W["tags"].update(W.get("move") or {})
    save(); sys.exit(0)
if a[0] == "exec":
    name = a[1]
    if name not in W["containers"]: sys.exit(1)
    if "api/scan" in " ".join(a):   # production's scan (#80) is done at once, unless the world says it never starts
        W.setdefault("scans", []).append(name)
        if not name.endswith("-staging") and not W.get("prod_scan_stuck"): W["prod_scanned"] = time.time(); W["states"]["prod"] = W["states"].get("prod_after_scan") or W["states"]["prod"]
        save(); sys.exit(0)
    if ".staging-copy.db" in " ".join(a):   # production's own container copies its database for staging (never the host)
        if W.get("copy_fails"): sys.exit(1)
        open(os.path.join(D, "app", ".staging-copy.db"), "w").write("copied by " + name); sys.exit(0)
    path = a[-1]
    if path == "/api/about": print(json.dumps({"revision": W["containers"][name][7:] + "0000000"})); sys.exit(0)
    if path == "/api/state":
        if not name.endswith("-staging") and W.get("prod_scanning"):   # a scan production started itself: on for this many answers, then done
            W["prod_scanning"] -= 1
            if not W["prod_scanning"]: W["prod_scanned"] = time.time(); W["states"]["prod"] = W["states"].get("prod_after_scan") or W["states"]["prod"]
            save(); print(json.dumps(dict(W["states"]["prod"], scanning={"on": True}))); sys.exit(0)
        st = dict(W["states"]["staging" if name.endswith("-staging") else "prod"])
        if name.endswith("-staging"): st["last_run"] = dict(st.get("last_run") or {}, started=time.time() + 600)
        elif st.get("last_run"):   # production last finished a scan prod_scan_age seconds ago (a minute, unless the world says otherwise), or just now when asked to
            fin = W.get("prod_scanned") or time.time() - W.get("prod_scan_age", 60)
            st["last_run"] = dict({"note": "ok"}, **dict(st["last_run"], started=fin - 30, finished=fin))
        print(json.dumps(st)); sys.exit(0)
    sys.exit(1)
sys.exit(0)
""" % sys.executable

FAKE_CURL = """#!%s
import json, os, sys
a = sys.argv[1:]; D = os.environ["D"]
title = next((a[i + 1][7:] for i, x in enumerate(a[:-1]) if x == "-H" and a[i + 1].startswith("Title: ")), "")
text = a[a.index("-d") + 1] if "-d" in a else ""
open(os.path.join(D, "notes"), "a").write(json.dumps({"title": title, "text": text}) + "\\n")
""" % sys.executable


def state(counts, items=None, files=5000, clients=None):
    """An /api/state answer: counts per verdict code, and items (one row per file) for the codes listed in `items`."""
    rows = []
    for code in items or []:
        rows += [{"code": code, "path": f"/data/torrents/done/{code.lower()}-{i}.mkv"} for i in range(counts.get(code, 0))]
    return {"counts": counts, "items": rows, "last_run": {"started": 1.0, "files": files}, "scanning": {"on": False}, "fixing": {"path": None},
            "clients": clients if clients is not None else {"qbittorrent": {"ok": True}}}


BASE = {"REAL_COPY": 400, "LINKED_SEED": 300, "LEFTOVER": 40, "ORPHAN": 12}


def run(args, world=None, env=None, files=None):
    """Run `dedupearr-deploy.sh <args>` on a fresh fake host. Returns (process, world after, notes, log, dir)."""
    d = tempfile.mkdtemp(dir=TMP)
    for name, body in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL)):
        p = os.path.join(d, name); open(p, "w").write(body); os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
    os.makedirs(os.path.join(d, "app")); open(os.path.join(d, "app", "dedupearr.db"), "w").close()
    for rel, mtime in (files or {}).items():
        f = os.path.join(d, "media", rel); os.makedirs(os.path.dirname(f), exist_ok=True); open(f, "w").close(); os.utime(f, (mtime, mtime))
    w = {"tags": {REPO + ":latest": "sha256:new"}, "labels": {"sha256:new": None, "sha256:old": None, "sha256:newer": {KEY: "DOWNLOADING"}},
         "digests": {"sha256:old": REPO + "@sha256:" + "0a1b" * 16}, "containers": {"dedupearr": "sha256:old"}, "runs": [],
         "states": {"prod": state(BASE), "staging": state(BASE)}}
    w.update(world or {})
    w["tags"].update({dg: rid for rid, dg in w["digests"].items() if dg})   # a registry digest is a name docker can run: it pulls back that image
    json.dump(w, open(os.path.join(d, "world.json"), "w"), indent=1)
    conf = {"IMG_REPO": REPO, "APPDATA": f"{d}/app", "STAGING_DIR": f"{d}/app-staging", "MEDIA": f"{d}/media", "STATE": f"{d}/state", "LOG": f"{d}/log",
            "LOCK": f"{d}/lock", "NTFY": "http://ntfy.invalid/topic"}
    conf.update(env or {})
    open(os.path.join(d, "deploy.env"), "w").write("".join(f"{k}={v!r}\n" if " " in str(v) else f"{k}={v}\n" for k, v in conf.items()) + "sleep(){ :; }\n")
    e = dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"], D=d, DEPLOY_ENV=os.path.join(d, "deploy.env"))
    for k in ("IMG_REPO", "CONTAINER", "STAGING", "APPDATA", "STAGING_DIR", "MEDIA", "STATE", "LOG", "LOCK", "NTFY", "NOTIFY_UPDATED", "PAGE_BOT", "PROD_SCAN_MAX_AGE", "SCAN_WAIT", "APP_ENV_FILE", "ENV_HOOK", "DIGEST_KEY_FILE"):
        if k not in conf: e.pop(k, None)
    p = subprocess.run(["bash", SCRIPT] + list(args), capture_output=True, text=True, env=e, timeout=120)
    w = json.load(open(os.path.join(d, "world.json")))
    notes = [json.loads(x) for x in open(os.path.join(d, "notes"))] if os.path.exists(os.path.join(d, "notes")) else []
    log = open(os.path.join(d, "log")).read() if os.path.exists(os.path.join(d, "log")) else ""
    return p, w, notes, log, d


class Checks:
    def __init__(self): self.fails = 0

    def __call__(self, ok, what):
        print(("ok   " if ok else "FAIL ") + what); self.fails += 0 if ok else 1

    def done(self):
        print(f"\n{'all passed' if not self.fails else str(self.fails) + ' failed'}"); sys.exit(1 if self.fails else 0)


CHANGED = time.mktime((2026, 1, 2, 12, 0, 0, 0, 0, -1))
