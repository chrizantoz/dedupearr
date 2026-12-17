"""docs/dedupearr-deploy.sh records a rollback target on every promotion and `rollback` starts it again (D11).

Before this script was in the repository, an update replaced production with nothing written down to go back to. Now `update` keeps the old
image's registry digest (docker pulls it back even after a prune; a container has no digest of its own, auditarr #95) or, for an image built
on the host, a local :previous tag, and `rollback` recreates production from it. Runs the whole script against tests/deploy_harness.py.
Run: python tests/deploy_rollback.py   (DEPLOY_SCRIPT=path tests another copy of the script)
"""
import json, os
from deploy_harness import REPO, Checks, run

check = Checks()
DIGEST = REPO + "@sha256:" + "0a1b" * 16

# 1. the usual case: production ran an image pulled from the registry
p, w, notes, log, d = run(["update"])
lines = open(os.path.join(d, "state")).read().splitlines() if os.path.exists(os.path.join(d, "state")) else []
check(lines == ["previous=" + DIGEST], f"the state is one line with the old image's registry digest (got {lines})")
check(w["tags"].get(REPO + ":previous") == "sha256:old", "the old image also gets a local :previous tag")
check(not any("inspect dedupearr --format {{index .RepoDigests" in x for x in open(os.path.join(d, "docker.log"))), "the digest is asked of the image, never the container")

# 2. rollback starts that image again (production runs the new one now)
w2 = {k: w[k] for k in ("tags", "labels", "digests", "containers")}
open(os.path.join(d, "state.keep"), "w").write("\n".join(lines) + "\n")
p, w, notes, log, d2 = run(["rollback"], w2, env={"STATE": os.path.join(d, "state.keep")})
check(p.returncode == 0 and w["containers"].get("dedupearr") == "sha256:old", f"rollback: production runs the previous image again (rc={p.returncode}, {w['containers']})")
check([r["image"] for r in w["runs"]] == [DIGEST], f"started by its registry digest (got {[r['image'] for r in w['runs']]})")
check([n["title"] for n in notes] == ["Dedupearr rolled back"] and DIGEST in notes[0]["text"], f"and the rollback is reported ({notes})")

# 3. an image built on this host has no registry digest: the target is the local :previous tag, never an empty line
p, w, notes, log, d = run(["update"], {"digests": {}})
lines = open(os.path.join(d, "state")).read().splitlines()
check(lines == ["previous=" + REPO + ":previous"], f"no digest: the state names the local :previous tag (got {lines})")
check(not any(n["title"].startswith("Dedupearr: rollback target") for n in notes), "no warning: the local tag is a real target")
w2 = {k: w[k] for k in ("tags", "labels", "digests", "containers")}
p, w, notes, log, d2 = run(["rollback"], w2, env={"STATE": os.path.join(d, "state")})
check(p.returncode == 0 and w["containers"].get("dedupearr") == "sha256:old", "rollback starts the :previous tag")

# 4. nothing recorded: rollback says so and changes nothing
p, w, notes, log, d = run(["rollback"])
check(p.returncode == 1 and w["runs"] == [] and "no previous image recorded" in log, "no state: rollback refuses and leaves production alone")

# 5. the previous image will not start: reported loudly
open(os.path.join(d, "s"), "w").write("previous=" + DIGEST + "\n")
p, w, notes, log, d3 = run(["rollback"], {"broken": ["sha256:old"]}, env={"STATE": os.path.join(d, "s")})
check(p.returncode == 1 and [n["title"] for n in notes] == ["Dedupearr rollback FAILED"], f"a rollback that does not start is reported ({json.dumps(notes)[:160]})")

check.done()
