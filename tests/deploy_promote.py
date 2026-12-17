"""docs/dedupearr-deploy.sh `update` promotes the image that passed staging, and no other (D11; the same race as auditarr #106).

`update` pulls :latest, stages it on a copy of the database and, on a pass, starts production. Anything else that pulls meanwhile (a demo
refresh, Watchtower) moves :latest to a newer build; promoting by the name would then start an image that never went through staging. This
runs the whole script against a fake Docker host (tests/deploy_harness.py) in which :latest moves while staging runs.
Run: python tests/deploy_promote.py   (DEPLOY_SCRIPT=path tests another copy of the script)
"""
import os
from deploy_harness import REPO, BASE, Checks, run, state

check = Checks()
staged = lambda w: [r["image"] for r in w["runs"] if r["name"] == "dedupearr-staging"]   # what the script handed to docker run: an id, never a name
started = lambda w: [r for r in w["runs"] if r["name"] == "dedupearr"]
titles = lambda notes: [n["title"] for n in notes]

# 1. a newer build is pulled by someone else while staging runs
p, w, notes, log, d = run(["update"], {"move": {REPO + ":latest": "sha256:newer"}})
check(p.returncode == 0, f"the update runs cleanly (rc={p.returncode} {p.stderr.strip()[-200:]})")
check(staged(w) == ["sha256:new"], f"staging runs the exact image pulled, by id (got {staged(w)})")
check(w["containers"].get("dedupearr") == "sha256:new", f"production runs the image that passed staging, not the newer :latest (got {w['containers'].get('dedupearr')})")
check(w["tags"][REPO + ":latest"] == "sha256:new", "and :latest names that image again, so the container shows a name, not an id")
check("moved while staging ran" in log, "the log says :latest moved and the newer build waits for the next update")
check(open(os.path.join(d, "state")).read().startswith("previous=" + REPO + "@sha256:"), "the rollback target is recorded")
check(titles(notes) == ["Dedupearr updated"], f"the update is reported as live (got {titles(notes)})")
check("dedupearr-staging" not in w["containers"], "the staging container is gone afterwards")

# 2. nothing else pulled: the usual night
p, w, notes, log, d = run(["update"])
check(w["containers"].get("dedupearr") == "sha256:new" and "moved while staging" not in log, "unchanged :latest: production starts it, no note")
prod = started(w)[-1]
check("-e FIX_MODE=off" not in " ".join(prod["args"]) and ":/data:ro" not in " ".join(prod["args"]) and "--restart" in prod["args"], "production gets the media read-write, a restart policy and no FIX_MODE=off")

# 3. staging fails: production is left alone and the message says why
p, w, notes, log, d = run(["update"], {"states": {"prod": state(BASE), "staging": state(dict(BASE, NEWKIND=7), items=["NEWKIND"])}})
check(p.returncode == 1 and w["containers"].get("dedupearr") == "sha256:old", "staging failed: production keeps running the old image")
check(not os.path.exists(os.path.join(d, "state")), "and no rollback target is written")
held = [n for n in notes if n["title"] == "Dedupearr update held back"]
check(bool(held) and "NEWKIND: new kind, 7 files production never had" in held[0]["text"] and "newkind-0.mkv" in held[0]["text"], f"the hold is reported with the reason and files ({notes})")

# 4. production already runs the newest image: nothing is staged
p, w, notes, log, d = run(["update"], {"containers": {"dedupearr": "sha256:new"}})
check(p.returncode == 0 and staged(w) == [] and started(w) == [] and notes == [], "no new image: nothing staged, nothing started, no message")

# 5. the pull fails: nothing happens
p, w, notes, log, d = run(["update"], {"pull_fails": True})
check(p.returncode == 1 and staged(w) == [] and "pull failed" in log, "a failed pull stages nothing")

# 6. NOTIFY_UPDATED=0 keeps a routine update quiet, but never one that brought a declared new kind (#55)
p, w, notes, log, d = run(["update"], env={"NOTIFY_UPDATED": "0"})
check(w["containers"].get("dedupearr") == "sha256:new" and notes == [] and "NOTIFY_UPDATED=0" in log, f"NOTIFY_UPDATED=0: logged, no message ({notes})")
p, w, notes, log, d = run(["update"], {"labels": {"sha256:new": {"io.github.chrizantoz.new-kinds": "DOWNLOADING"}, "sha256:old": None},
                                       "states": {"prod": state(BASE), "staging": state(dict(BASE, DOWNLOADING=6), items=["DOWNLOADING"])}}, env={"NOTIFY_UPDATED": "0"})
check(w["containers"].get("dedupearr") == "sha256:new" and titles(notes) == ["Dedupearr updated, with a new kind of verdict"], f"a declared new kind is promoted and announced ({titles(notes)})")
check(bool(notes) and "DOWNLOADING 6 (e.g. downloading-0.mkv; downloading-1.mkv; downloading-2.mkv)" in notes[0]["text"], f"the message names the kind, its count and files ({notes})")

# 7. the page bot fails on staging: that holds the release too
p, w, notes, log, d = run(["update"], env={"PAGE_BOT": "echo dedupearr page bot 40/41 failing: the Fix button"})
check(p.returncode == 1 and w["containers"].get("dedupearr") == "sha256:old", f"a failing page bot holds the release ({log[-200:]!r})")
check(any("page bot: dedupearr page bot 40/41 failing: the Fix button" in n["text"] for n in notes), "and the message says so")
p, w, notes, log, d = run(["update"], env={"PAGE_BOT": "false"})
check(p.returncode == 1 and w["containers"].get("dedupearr") == "sha256:old", "a page bot that exits non-zero holds it as well")
p, w, notes, log, d = run(["update"], env={"PAGE_BOT": "echo dedupearr page bot 41/41"})
check(w["containers"].get("dedupearr") == "sha256:new", "a passing page bot lets it through")

# 8. staging passes but production does not come back up: say so, and how to go back
p, w, notes, log, d = run(["update"], {"broken_names": ["dedupearr"]})
check(p.returncode == 1 and titles(notes) == ["Dedupearr update did not start"] and "rollback" in notes[0]["text"], f"a promotion that does not start is reported, with the way back ({notes})")
check(open(os.path.join(d, "state")).read().startswith("previous="), "and the rollback target was recorded before the swap")
p, w, notes, log, d = run(["update"], {"broken": ["sha256:new"]})
check(p.returncode == 1 and "staging container did not start" in log and titles(notes) == ["Dedupearr update held back"] and w["containers"].get("dedupearr") == "sha256:old",
      f"an image that does not even start fails staging, production untouched ({titles(notes)})")

# 5. the staging copy of the database is made by production's own container, never by opening the live database from the host
p, w, notes, log, d = run(["update"])
copy = open(os.path.join(d, "app-staging", "dedupearr.db"), "rb").read()   # bytes: a host-side sqlite copy would be a binary file
check(copy == b"copied by dedupearr" and not os.path.exists(os.path.join(d, "app", ".staging-copy.db")),
      f"staging's database is the copy production's own container made, and nothing is left in production's folder (got {copy!r})")
check("sqlite3" not in open(os.environ.get("DEPLOY_SCRIPT") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "dedupearr-deploy.sh")).read().split("docker exec \"$CONTAINER\" python -c", 1)[0].split("stage(){", 1)[1],
      "the script opens no database with sqlite on the host before the container's copy")
p, w, notes, log, d = run(["update"], {"copy_fails": True})
check(p.returncode == 0 and os.path.exists(os.path.join(d, "app-staging", "dedupearr.db")) and open(os.path.join(d, "app-staging", "dedupearr.db"), "rb").read() == b""
      and not os.path.exists(os.path.join(d, "app", ".staging-copy.db")), "when the container cannot copy, a plain file copy is used, and nothing is left behind")

check.done()
