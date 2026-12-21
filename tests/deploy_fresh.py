"""The staged update compares with a production scan that is fresh, not one from most of a day ago (#80).

docs/dedupearr-deploy.sh judges the staged copy's own scan against production's last scan. Run before the nightly scan, production's
answers can be many hours old: downloads that waited for an arr at that scan and were imported since then looked like a kind of verdict
the new version had lost ("AWAITING_IMPORT: vanished (72 -> 0)"), and a good release was held back. Now production's last scan may be at
most PROD_SCAN_MAX_AGE old (2 hours unless set); older, and production is asked to scan first. A scan production is already running is
waited for; one that does not finish in SCAN_WAIT is logged and the comparison goes ahead as before.
Runs the whole script against a fake Docker host (tests/deploy_harness.py).
Run: python tests/deploy_fresh.py   (DEPLOY_SCRIPT=path tests another copy of the script)
"""
import os
from deploy_harness import BASE, SCRIPT, Checks, run, state

check = Checks()
OLD = dict(BASE, AWAITING_IMPORT=72)   # what production saw at its last scan: 72 downloads waiting for an arr. They were imported since
world = lambda **kw: dict({"states": {"prod": state(OLD), "staging": state(BASE), "prod_after_scan": state(BASE)}}, **kw)
prod_scans = lambda w: [n for n in w.get("scans", []) if n == "dedupearr"]

# 1. production's scan is 14 hours old and a kind has gone from the library since: production scans first, and the update passes
p, w, notes, log, d = run(["update"], world(prod_scan_age=14 * 3600))
check(len(prod_scans(w)) == 1, f"a 14-hour-old production scan: production is asked to scan, once (asked {len(prod_scans(w))} times)")
check("production's last scan was 14 h old; scanned it first" in log, f"the log says so in plain words ({log[:200]!r})")
check(p.returncode == 0 and w["containers"].get("dedupearr") == "sha256:new" and "vanished" not in log, f"and the update goes live: nothing vanished (rc={p.returncode}, {log[-200:]!r})")
check(w.get("scans", [])[:1] == ["dedupearr"] and "dedupearr-staging" in w["scans"], "production scans before the staged copy does")

# 2. production scanned a minute ago: no extra scan, and what really differs still holds the release
p, w, notes, log, d = run(["update"], world())
check(prod_scans(w) == [] and "scanned it first" not in log, f"a fresh production scan: production is not asked to scan again (asked {len(prod_scans(w))} times)")
check(p.returncode == 1 and "AWAITING_IMPORT: vanished (72 -> 0)" in log and w["containers"].get("dedupearr") == "sha256:old", "and a kind that is gone compared with a fresh scan still holds the release")
p, w, notes, log, d = run(["update"], world(prod_scan_age=7000))
check(prod_scans(w) == [], "just under two hours old counts as fresh")
p, w, notes, log, d = run(["update"], world(prod_scan_age=7300))
check(len(prod_scans(w)) == 1 and "production's last scan was 2 h old; scanned it first" in log and p.returncode == 0, "just over two hours old does not")

# 3. PROD_SCAN_MAX_AGE: set in the settings file, and 0 = never ask production to scan
p, w, notes, log, d = run(["update"], world(prod_scan_age=1800), env={"PROD_SCAN_MAX_AGE": "900"})
check(len(prod_scans(w)) == 1 and "production's last scan was 30 min old; scanned it first" in log and p.returncode == 0, f"PROD_SCAN_MAX_AGE=900: a 30-minute-old scan is too old ({log[:120]!r})")
p, w, notes, log, d = run(["update"], world(prod_scan_age=14 * 3600), env={"PROD_SCAN_MAX_AGE": "0"})
check(prod_scans(w) == [] and p.returncode == 1 and "AWAITING_IMPORT: vanished (72 -> 0)" in log, "PROD_SCAN_MAX_AGE=0: production is never asked to scan; the comparison is with what it has")

# 4. production is already scanning: that scan is waited for, no second one is asked for
p, w, notes, log, d = run(["update"], world(prod_scanning=3))
check(prod_scans(w) == [] and "production was in the middle of a scan; waited for it" in log, f"a scan already running on production is waited for, not doubled ({log[:120]!r})")
check(p.returncode == 0 and w["containers"].get("dedupearr") == "sha256:new", "and the comparison uses what that scan found")

# 5. production's scan does not finish in time: said in the log, and compared anyway, as before
p, w, notes, log, d = run(["update"], world(prod_scan_age=14 * 3600, prod_scan_stuck=True), env={"SCAN_WAIT": "30"})
check("production's last scan was 14 h old and a new one did not finish within 30 s - comparing with what it has" in log, f"a production scan that does not finish in SCAN_WAIT is logged ({log[:160]!r})")
check(p.returncode == 1 and "AWAITING_IMPORT: vanished (72 -> 0)" in log and w["containers"].get("dedupearr") == "sha256:old", "and the old answers are compared, which holds this release as before")

# 6. production never finished a scan (or its last one failed): it scans first as well
p, w, notes, log, d = run(["update"], {"states": {"prod": dict(state(OLD), last_run={"started": 1.0, "finished": 2.0, "files": 0, "note": "failed: disk"}), "staging": state(BASE), "prod_after_scan": state(BASE)}})
check(len(prod_scans(w)) == 1 and "production had no finished scan; scanned it first" in log and p.returncode == 0, f"a failed last scan on production: scanned first ({log[:120]!r})")

# 7. `stage` alone does the same, and no production at all is still a plain fail, without waiting
p, w, notes, log, d = run(["stage", "sha256:new"], world(prod_scan_age=14 * 3600))
check(p.returncode == 0 and len(prod_scans(w)) == 1, "stage on its own freshens production too")
p, w, notes, log, d = run(["stage", "sha256:new"], world(containers={}, prod_scan_age=14 * 3600))
check(p.returncode == 1 and w.get("scans", []).count("dedupearr") == 0 and "production's verdicts could not be read" in log, "no production running: nothing is asked of it, and staging fails as before")

# 8. the setting is documented with the others, with what a scan does besides reading
src = open(SCRIPT).read().split("\nlog(){", 1)[0]
check("PROD_SCAN_MAX_AGE=${PROD_SCAN_MAX_AGE:-7200}" in src and "empties held files whose holding time is over" in src and "0 = never" in src,
      "PROD_SCAN_MAX_AGE is in the script's list of settings: 2 hours, 0 = never, and that a scan empties held files whose time is over")

# 9. a setting that has to be a number and is not (QA round 4, LOW-8): nothing is started, and the log and the phone message name the setting.
#    Before, PROD_SCAN_MAX_AGE=2h meant production was never scanned first, and SCAN_WAIT=30m that neither scan was waited for; no line said why
for name, value in (("PROD_SCAN_MAX_AGE", "2h"), ("SCAN_WAIT", "30m"), ("MIN_FILES", "many")):
    p, w, notes, log, d = run(["update"], world(prod_scan_age=14 * 3600), env={name: value, "NTFY": "http://ntfy.invalid/topic"})
    check(p.returncode == 2 and f"the setting {name} is '{value}', but it has to be a whole number" in log and "nothing was started or changed" in log, f"{name}={value}: the update stops and the log names the setting (rc={p.returncode}, {log[:160]!r})")
    check(w.get("scans", []) == [] and w["runs"] == [] and w["containers"] == {"dedupearr": "sha256:old"} and "vanished" not in log and "did not finish" not in log, f"{name}={value}: nothing was scanned, staged or replaced")
    check(len(notes) == 1 and name in str(notes[0]) and "not started" in str(notes[0]), f"{name}={value}: one phone message says so ({notes!r:.200})")
p, w, notes, log, d = run(["update"], world(prod_scan_age=14 * 3600), env={"PROD_SCAN_MAX_AGE": "-1", "SCAN_WAIT": "0900", "MIN_FILES": "1"})
check(p.returncode == 1 and prod_scans(w) == [] and "has to be" not in log and "AWAITING_IMPORT: vanished (72 -> 0)" in log, f"whole numbers, also a negative one or one with a leading zero, are taken as before (rc={p.returncode}, {log[:160]!r})")
p, w, notes, log, d = run(["stage", "sha256:new"], world(), env={"SCAN_WAIT": "30m"})
check(p.returncode == 2 and "the setting SCAN_WAIT is '30m'" in log and w["runs"] == [], f"stage alone stops the same way (rc={p.returncode}, {log[:160]!r})")

# 10. QA round 6, LOW-1: those numbers are only used by stage and update. The way back from a bad update (rollback) and starting production (run)
#     never stop over them; before, SCAN_WAIT=30m also refused the rollback with exit 2
for name, value in (("SCAN_WAIT", "30m"), ("PROD_SCAN_MAX_AGE", "2h"), ("MIN_FILES", "many")):
    p0, w0, _, _, d0 = run(["update"])   # an update that went live, so a previous image is written down
    p, w, notes, log, d = run(["rollback"], {k: w0[k] for k in ("tags", "labels", "digests", "containers")}, env={name: value, "STATE": os.path.join(d0, "state")})
    check(p0.returncode == 0 and p.returncode == 0 and w["containers"].get("dedupearr") == "sha256:old" and "has to be" not in log and [n["title"] for n in notes] == ["Dedupearr rolled back"],
          f"{name}={value}: rollback still starts the previous image (rc={p.returncode}, {log[:160]!r})")
    p, w, notes, log, d = run(["run", "sha256:new"], env={name: value})
    check(p.returncode == 0 and w["containers"].get("dedupearr") == "sha256:new" and "has to be" not in log, f"{name}={value}: run still starts production (rc={p.returncode}, {log[:160]!r})")

check.done()
