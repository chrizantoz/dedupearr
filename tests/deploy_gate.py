"""The staged update's new-kind rule, and the kinds a release declares it adds on purpose (#55, D10).

docs/dedupearr-deploy.sh holds a release when a kind of verdict production never had appears for 5 or more files. That catches a broken rule,
but it also held back the correct new "Still downloading" verdict (2026-12-17). Now a build may name the kinds it adds in the NEW_KINDS file;
CI bakes the list into the image as the label io.github.chrizantoz.new-kinds, and the gate lets exactly those kinds through, for that image
only, still naming them with their counts and a few files. Every other new kind still holds the release, and so does an image without the label.
Runs the whole script against a fake Docker host (tests/deploy_harness.py), so the label is read back the way the script really reads it.
Run: python tests/deploy_gate.py   (DEPLOY_SCRIPT=path tests another copy of the script)
"""
import ast, os, re, subprocess
from deploy_harness import REPO, KEY, BASE, CHANGED, ROOT, SCRIPT, TMP, Checks, run, state

check = Checks()


def stage(new=None, labels=None, prod=None, args=("stage", "sha256:new"), world=None, env=None):
    """Stage once. new = verdict codes the staged scan adds {code: files}; labels = the staged image's labels (None = none at all)."""
    w = {"labels": {"sha256:new": labels, "sha256:old": {KEY: "DOWNLOADING AWAITING_IMPORT"}, "sha256:newer": {KEY: "DOWNLOADING AWAITING_IMPORT"}},
         "states": {"prod": state(prod or BASE), "staging": state(dict(BASE, **(new or {})), items=list(new or {}))}}
    w.update(world or {})
    p, w, notes, log, d = run(list(args), w, env=env, files={"torrents/done/downloading-0.mkv": CHANGED})
    v = re.findall(r"-> (.*?) \| page bot", log)
    return p.returncode, (v[-1] if v else ""), w, d


# 1. nothing new: the usual night
rc, v, w, d = stage()
check(rc == 0 and v == "PASS (prod 752 | staged 752 verdicts)", f"no new kind: PASS ({v!r})")

# 2. the release declares DOWNLOADING and staging finds 6 files of it
rc, v, w, d = stage({"DOWNLOADING": 6}, {KEY: "DOWNLOADING", "org.opencontainers.image.source": "https://github.com/chrizantoz/dedupearr"})
check(rc == 0 and v.startswith("PASS"), f"declared new kind: the release passes (rc={rc}, {v[:160]!r})")
check("new kinds this image declares: DOWNLOADING 6" in v, "and the kind is still named with its count")
check("downloading-0.mkv (changed 2026-01-02); downloading-1.mkv; downloading-2.mkv)" in v and "downloading-3.mkv" not in v, f"with three of its files and the day each last changed on disk ({v[-160:]!r})")

# 3. the same staged result from an image that declares nothing, or has no labels at all
rc, v, w, d = stage({"DOWNLOADING": 6}, {"org.opencontainers.image.source": "https://github.com/chrizantoz/dedupearr"})
check(rc == 1 and "DOWNLOADING: new kind, 6 files production never had (e.g. downloading-0.mkv (changed 2026-01-02)" in v, f"undeclared new kind: held back, files named ({v[:200]!r})")
rc, v, w, d = stage({"DOWNLOADING": 6}, None)
check(rc == 1 and "DOWNLOADING: new kind" in v, f"label missing: strict, held back ({v[:120]!r})")

# 4. a declared kind next to one the release did not declare
rc, v, w, d = stage({"DOWNLOADING": 6, "AWAITING_IMPORT": 5}, {KEY: "DOWNLOADING"})
check(rc == 1 and "AWAITING_IMPORT: new kind, 5 files" in v and "DOWNLOADING: new kind" not in v and "declares: DOWNLOADING 6" in v,
      f"an undeclared new kind still holds the release; the declared one is only named ({v[:240]!r})")

# 5. the declaration lives on one image only: :latest moves to a build that declares DOWNLOADING while staging runs, production's image
#    declares it too, but the image staged (by name, as `stage` without an image does) declares nothing
rc, v, w, d = stage({"DOWNLOADING": 6}, None, args=("stage",), world={"move": {REPO + ":latest": "sha256:newer"}})
check(rc == 1 and "DOWNLOADING: new kind" in v, f"a label on another image (moved :latest, production's) does not leak into this one ({v[:120]!r})")
rc, v, w, d = stage({"DOWNLOADING": 6}, {KEY: "DOWNLOADING"}, args=("stage",), world={"move": {REPO + ":latest": "sha256:old"}, "labels": {"sha256:new": {KEY: "DOWNLOADING"}, "sha256:old": None, "sha256:newer": None}})
check(rc == 0 and "declares: DOWNLOADING 6" in v, f"and the staged image keeps its own declaration after the tag moved away ({v[:120]!r})")

# 6. the rest of the gate does not care about declarations
rc, v, w, d = stage({"DOWNLOADING": 6}, {KEY: "DOWNLOADING ORPHAN"}, world={"states": {"prod": state(BASE), "staging": state(dict(BASE, ORPHAN=0, DOWNLOADING=6), items=["DOWNLOADING"])}})
check(rc == 1 and "ORPHAN: vanished (12 -> 0)" in v, f"a kind that vanishes still holds the release, declared or not ({v[:160]!r})")
rc, v, w, d = stage({"DOWNLOADING": 400}, {KEY: "DOWNLOADING"})
check(rc == 1 and "(>20% swing)" in v, f"a declared kind big enough to swing the total by more than 20 % still holds it ({v[:160]!r})")
rc, v, w, d = stage(None, {KEY: "DOWNLOADING"}, world={"states": {"prod": state(BASE), "staging": state(BASE, clients={"deluge": {"ok": False}})}})
check(rc == 1 and "clients not read on staging: deluge" in v, "a client staging could not read still holds it")
rc, v, w, d = stage({"DOWNLOADING": 3, "AWAITING_IMPORT": 2}, {KEY: "AWAITING_IMPORT,DOWNLOADING"})
check(rc == 0 and "AWAITING_IMPORT 2" in v and "DOWNLOADING 3" in v, f"a label naming two kinds lets both through and names both, even under the threshold ({v[-200:]!r})")

# 7. staging that did not scan, or saw too little, is not judged as a pass
rc, v, w, d = stage(world={"states": {"prod": state(BASE), "staging": dict(state(BASE), scanning={"on": True})}})
check(rc == 1 and "did not finish a scan" in v, f"a staged scan still running fails ({v!r})")
rc, v, w, d = stage(env={"MIN_FILES": "100000"})
check(rc == 1 and "fewer than MIN_FILES=100000" in v, f"a staged scan that saw fewer files than MIN_FILES fails ({v!r})")
rc, v, w, d = stage(world={"containers": {}})
check(rc == 1 and "production's verdicts could not be read" in v, f"no production to compare with: held back, never a blind pass ({v!r})")

# 8. settings: staging gets the app's settings but never FIX_MODE, SCAN_TIME or the digest key from them; the file is gone after the run
envf = os.path.join(TMP, "app.env"); keyf = os.path.join(TMP, "digest.key")
open(envf, "w").write("SONARR_URL=http://sonarr:8989\nFIX_MODE=on\nSCAN_TIME=01:00\n"); open(keyf, "w").write("k3y\n")
p, w, notes, log, d = run(["update"], env={"APP_ENV_FILE": envf, "ENV_HOOK": "echo SONARR_APIKEY=from-hook", "DIGEST_KEY_FILE": keyf})
runs = {r["name"]: r for r in w["runs"]}
st, pr = runs.get("dedupearr-staging", {}).get("env", ""), runs.get("dedupearr", {}).get("env", "")
check("SONARR_URL=http://sonarr:8989" in st and "SONARR_APIKEY=from-hook" in st and "FIX_MODE" not in st and "SCAN_TIME" not in st and "DIGEST_KEY" not in st,
      f"staging: settings from the file and the hook, no FIX_MODE/SCAN_TIME/DIGEST_KEY (names given: {re.findall(r'^([A-Z_]+)=', st, re.M)})")
check("-e FIX_MODE=off" in " ".join(runs.get("dedupearr-staging", {}).get("args", [])) and ":/data:ro" in " ".join(runs.get("dedupearr-staging", {}).get("args", [])), "staging runs FIX_MODE=off with the media read-only")
check("FIX_MODE=on" in pr and "SONARR_APIKEY=from-hook" in pr and "DIGEST_KEY=k3y" in pr, f"production gets all of it, the digest key included (names given: {re.findall(r'^([A-Z_]+)=', pr, re.M)})")
check(not any(os.path.exists(a) for r in w["runs"] for i, a in enumerate(r["args"]) if i and r["args"][i - 1] == "--env-file"), "the settings files are removed right after docker run")
p, w, notes, log, d = run(["update"], env={"ENV_HOOK": "exit 3"})
check(p.returncode == 1 and w["containers"].get("dedupearr") == "sha256:old" and w["runs"] == [], "a failing ENV_HOOK starts and replaces nothing")

# 8b. staging's folder is emptied on every run, so it may never be production's data folder, the media, or a folder holding either
for bad in ("{d}/app", "{d}", "{d}/media/staging"):   # all inside the fake host: a broken guard can only empty the test's own folder
    p, w, notes, log, d = run(["update"], env={"STAGING_DIR": bad.replace("{d}", "$D")})
    check(p.returncode == 1 and "refusing to empty it" in log and os.path.exists(os.path.join(d, "app", "dedupearr.db")) and w["containers"].get("dedupearr") == "sha256:old",
          f"STAGING_DIR={bad}: refused, production's database still there, production untouched")

# 9. the label the script reads is the label the build writes, and the build fills it from NEW_KINDS
src = open(SCRIPT).read(); docker_file = open(os.path.join(ROOT, "Dockerfile")).read(); ci = open(os.path.join(ROOT, ".github", "workflows", "ci.yml")).read()
check(f'LABEL {KEY}="$NEW_KINDS"' in docker_file and "ARG NEW_KINDS=" in docker_file, "the Dockerfile writes the NEW_KINDS build argument into the label")
check(f"NEW_KINDS_LABEL:-{KEY}" in src, "the deploy script reads that same label")
check("NEW_KINDS=${{ steps.ver.outputs.kinds }}" in ci and "kinds=$k" in ci and "scripts/new-kinds.sh" in ci, "CI passes the NEW_KINDS file to the published image")

# 10. the NEW_KINDS file: comments, blank lines and commas are fine, anything that is not a code fails the build, every kind is a real verdict
nk = os.path.join(ROOT, "scripts", "new-kinds.sh")
def kinds(text):
    f = os.path.join(TMP, "NEW_KINDS.test"); open(f, "w").write(text)
    return subprocess.run(["bash", nk, f], capture_output=True, text=True)
r = kinds("# a comment\n\nDOWNLOADING\nAWAITING_IMPORT, ORPHAN  # why\nDOWNLOADING\n")
check(r.returncode == 0 and r.stdout.strip() == "AWAITING_IMPORT DOWNLOADING ORPHAN", f"NEW_KINDS is read as one sorted line ({r.stdout.strip()!r})")
r = kinds("downloading\n")
check(r.returncode == 1 and "downloading" in r.stderr, "a line that is not a verdict code fails instead of declaring nothing")
r = kinds("# only comments\n")
check(r.returncode == 0 and r.stdout.strip() == "", "an empty NEW_KINDS declares nothing")
r = subprocess.run(["bash", nk], capture_output=True, text=True)
labels = ast.literal_eval(re.search(r"^LABEL = (\{.*?\})\n", open(os.path.join(ROOT, "dedupearr.py")).read(), re.S | re.M).group(1))
unknown = set(r.stdout.split()) - set(labels)
check(r.returncode == 0 and not unknown, f"the repository's NEW_KINDS parses and names only verdicts in LABEL (unknown: {sorted(unknown)})")

check.done()
