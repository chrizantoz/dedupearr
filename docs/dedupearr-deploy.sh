#!/bin/bash
# Dedupearr update / staging / rollback for a Docker host (written for Unraid; any Linux host with Docker, bash, python3 and flock will do).
# Copy it anywhere (Unraid: /boot/config/custom/dedupearr-deploy.sh) and put your own values in dedupearr-deploy.env beside it (see the list below).
#   dedupearr-deploy.sh run [image]       recreate production from <image> (default: pull :latest). No staging: for a change you expect
#   dedupearr-deploy.sh stage [image]     run <image> (default: pull :latest) as a staging copy on a COPY of the database, fixes off and the media read-only;
#                                         let it scan and compare its verdicts with production's. Exit 0 when sane. No kind of verdict may appear from
#                                         nowhere or vanish, except the kinds the image's io.github.chrizantoz.new-kinds label declares (see NEW_KINDS)
#   dedupearr-deploy.sh update            pull :latest; if production does not run it yet, stage that exact image and promote it only when staging passes (nightly)
#   dedupearr-deploy.sh rollback          recreate production from the image it ran before the last update
set -u
DEPLOY_ENV=${DEPLOY_ENV:-$(dirname "$0")/dedupearr-deploy.env}
# shellcheck source=/dev/null
[ -f "$DEPLOY_ENV" ] && . "$DEPLOY_ENV"
# Every value below can be set in that file or in the environment; these are the generic defaults. Values inside *_ARGS must not contain spaces.
IMG_REPO=${IMG_REPO:-ghcr.io/chrizantoz/dedupearr}
CONTAINER=${CONTAINER:-dedupearr}; STAGING=${STAGING:-$CONTAINER-staging}
APPDATA=${APPDATA:-/mnt/user/appdata/dedupearr}       # production's /config, where dedupearr.db lives
STAGING_DIR=${STAGING_DIR:-$APPDATA-staging}           # staging's /config: a fresh copy of the database every time (kept afterwards for a look)
MEDIA=${MEDIA:-/mnt/user/data}; MEDIA_MOUNT=${MEDIA_MOUNT:-/data}   # the share Dedupearr scans, and where the container sees it (read-only for staging)
HOST_PORT=${HOST_PORT:-3092}; STAGING_PORT=${STAGING_PORT:-3097}
NETWORK=${NETWORK:-bridge}; TZ=${TZ:-UTC}
COMMON_ARGS=${COMMON_ARGS:-}         # more docker run arguments for production AND staging, e.g. "-e SCAN_ROOTS=/data/media,/data/torrents -e AUDITARR_URL=http://auditarr:3091"
PROD_ARGS=${PROD_ARGS:-}             # production only, e.g. "-e FIX_MODE=on -e SCAN_TIME=04:30" (staging always runs FIX_MODE=off)
APP_ENV_FILE=${APP_ENV_FILE:-}       # a docker --env-file with connection settings (SONARR_URL=..., SONARR_APIKEY=...). Blank: only what was saved on the
                                     # page, which lives in the database, so the staging copy has it too
ENV_HOOK=${ENV_HOOK:-}               # a command whose KEY=VALUE lines are added at deploy time (e.g. a script that reads keys from the arrs' own config
                                     # files, so none is typed here). If it fails, nothing is started or replaced
DIGEST_KEY_FILE=${DIGEST_KEY_FILE:-} # a file holding the DIGEST_KEY that lets Auditarr read the morning digest while sign-in is on (production only)
PAGE_BOT=${PAGE_BOT:-}               # optional page check run on staging as: $PAGE_BOT <staging url> <staging dir>. It holds the release when it exits
                                     # non-zero or its last line contains "failing"
MIN_FILES=${MIN_FILES:-1}            # a staged scan that saw fewer files than this did not see the library
SCAN_WAIT=${SCAN_WAIT:-1800}         # seconds to wait for the staged scan (and for production's, see PROD_SCAN_MAX_AGE)
PROD_SCAN_MAX_AGE=${PROD_SCAN_MAX_AGE:-7200}   # seconds. Staging is compared with production's last scan; when that scan is older than this, production
                                     # is asked to scan first, so what changed in the library since then is not taken for a fault of the new
                                     # version. Like the nightly scan, that scan also empties held files whose holding time is over. 0 = never
                                     # ask production to scan
STATE=${STATE:-$APPDATA/deploy.state}; LOG=${LOG:-$APPDATA/deploy.log}; LOCK=${LOCK:-/var/lock/dedupearr-deploy.lock}
NTFY=${NTFY:-}; NTFY_TOKEN_FILE=${NTFY_TOKEN_FILE:-}   # an ntfy topic URL (and a file with its token) for phone messages; blank = the log only
NOTIFY_UPDATED=${NOTIFY_UPDATED:-1}  # 0: a routine "updated" goes to the log only (held back and failures are always sent, and so is an update that brought a declared new kind)
NEW_KINDS_LABEL=${NEW_KINDS_LABEL:-io.github.chrizantoz.new-kinds}

log(){ local l; l="$(date '+%F %T') $*"; echo "$l"; [ -z "$LOG" ] || { echo "$l" >> "$LOG"; } 2>/dev/null; }
notify(){ # $1 title, $2 text, $3 priority
  [ -n "$NTFY" ] || return 0
  curl -s -m 15 -o /dev/null -H "Title: $1" -H "Priority: ${3:-default}" -H "Tags: package" ${NTFY_TOKEN_FILE:+-H "Authorization: Bearer $(cat "$NTFY_TOKEN_FILE")"} -d "$2" "$NTFY" || true; }
api(){ # $1 container, $2 path: ask the app from inside its own container (with sign-in on, that is the one caller it lets in without a password)
  docker exec "$1" python -c 'import sys, urllib.request; print(urllib.request.urlopen("http://127.0.0.1:3092" + sys.argv[1], timeout=20).read().decode())' "$2" 2>/dev/null; }
scan_now(){ # $1 container: ask it to scan (from inside: the one caller sign-in lets through)
  docker exec "$1" python -c 'import urllib.request; urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:3092/api/scan", data=b"{}", headers={"Content-Type": "application/json"}), timeout=10)' >/dev/null 2>&1; }
prod_scan(){ # production's scan: "on" while one runs, else "<when the last one finished, in whole seconds> <ok or failed>" (0 = never); nothing when it does not answer
  api "$CONTAINER" /api/state | python3 -c 'import json,sys; d=json.load(sys.stdin); r=d.get("last_run") or {}; print("on" if (d.get("scanning") or {}).get("on") else "%d %s" % (float(r.get("finished") or 0), "ok" if r.get("note") == "ok" else "failed"))' 2>/dev/null; }
fresh_prod(){ # #80: production's last scan can be most of a day old, and what changed in the library since then would look like a fault of the new
  # version. Older than PROD_SCAN_MAX_AGE: production scans first (a scan already running is waited for). Gives up after SCAN_WAIT and compares anyway
  local fin ok t1 age old waited=0
  [ "$PROD_SCAN_MAX_AGE" -gt 0 ] 2>/dev/null || return 0
  read -r fin ok <<< "$(prod_scan)"; [ -n "$fin" ] || return 0   # no production to ask: the comparison says so
  t1=$(date +%s)
  if [ "$fin" = on ]; then old="production was in the middle of a scan"
  elif [ "$fin" = 0 ] || [ "$ok" != ok ]; then old="production had no finished scan"; scan_now "$CONTAINER"
  else
    age=$((t1 - fin)); [ "$age" -gt "$PROD_SCAN_MAX_AGE" ] || return 0
    if [ "$age" -ge 3600 ]; then old="production's last scan was $((age / 3600)) h old"; else old="production's last scan was $((age / 60)) min old"; fi
    scan_now "$CONTAINER"
  fi
  while [ "$waited" -lt "$SCAN_WAIT" ]; do   # only a scan that finished after this began counts
    sleep 10; waited=$((waited + 10))
    read -r fin ok <<< "$(prod_scan)"
    [ "$fin" = on ] || [ -z "$fin" ] && continue
    if [ "$fin" -ge "$t1" ]; then
      if [ "$ok" != ok ]; then log "$old; its new scan failed - comparing with what it has"
      elif [ "$old" = "production was in the middle of a scan" ]; then log "$old; waited for it"
      else log "$old; scanned it first"; fi
      return 0
    fi
    scan_now "$CONTAINER"   # not started yet (the app does not scan while a fix compares two files): ask again
  done
  log "$old and a new one did not finish within $SCAN_WAIT s - comparing with what it has"
}
envfile(){ # $1 = path, $2 = "prod" or "staging": the settings for one copy of the app, readable by root only; the caller removes it right after docker run
  ( umask 077; : > "$1" || exit 1
    if [ -n "$APP_ENV_FILE" ]; then cat "$APP_ENV_FILE" >> "$1" || exit 1; fi
    if [ -n "$ENV_HOOK" ]; then bash -c "$ENV_HOOK" >> "$1" || exit 1; fi
    if [ "$2" = prod ] && [ -n "$DIGEST_KEY_FILE" ]; then echo "DIGEST_KEY=$(cat "$DIGEST_KEY_FILE")" >> "$1" || exit 1; fi
    if [ "$2" = staging ]; then sed -i -E '/^(FIX_MODE|SCAN_TIME|DIGEST_KEY)=/d' "$1"; fi )   # staging's own -e FIX_MODE=off is the only word on that
}
under(){ case "${1%/}/" in "${2%/}/"*) return 0 ;; esac; return 1; }   # $1 is $2 or a folder inside it
common_args(){ echo "--network $NETWORK -e TZ=$TZ -l com.centurylinklabs.watchtower.enable=false $COMMON_ARGS"; }
wait_idle(){ # never swap production in the middle of a fix (a file on its way to the holding bin) or a scan; gives up after 30 min
  local i=0 busy
  while [ $i -lt 180 ]; do
    busy=$(api "$CONTAINER" /api/state | python3 -c 'import json,sys; d=json.load(sys.stdin); print("a fix" if (d.get("fixing") or {}).get("path") else "a scan" if (d.get("scanning") or {}).get("on") else "")' 2>/dev/null)
    [ -z "$busy" ] && return 0
    [ $i -eq 0 ] && log "production is busy with $busy - waiting before the swap"; sleep 10; i=$((i+1))
  done
  log "still busy after 30 min - swapping anyway"
}
record_previous(){ # $1 = the image id production runs now: the rollback target, written to $STATE
  [ -n "$1" ] || return 0
  # a container has no RepoDigests (only its image has): keep the image's registry digest (docker pulls it back even after a prune) and a local
  # :previous tag for an image that never came from a registry (auditarr #95)
  local prevd; prevd=$(docker image inspect "$1" --format '{{index .RepoDigests 0}}' 2>/dev/null | head -n1)
  docker tag "$1" "$IMG_REPO:previous" >/dev/null 2>&1 || true
  echo "previous=${prevd:-$IMG_REPO:previous}" > "$STATE"
  grep -q '^previous=..' "$STATE" 2>/dev/null || notify "Dedupearr: rollback target not recorded" "The deploy state has no previous image, so a rollback would fail." high
}
run_prod(){ # $1 = image
  local img="$1" E rc i rev=""
  E=$(mktemp) || return 1
  envfile "$E" prod || { rm -f "$E"; log "the settings (APP_ENV_FILE / ENV_HOOK / DIGEST_KEY_FILE) could not be read - production left as it is"; return 1; }
  wait_idle; docker rm -f "$CONTAINER" >/dev/null 2>&1
  # the *_ARGS are word lists on purpose
  # shellcheck disable=SC2046,SC2086
  docker run -d --name "$CONTAINER" --restart unless-stopped -p "$HOST_PORT:3092" -v "$APPDATA:/config" -v "$MEDIA:$MEDIA_MOUNT" $(common_args) $PROD_ARGS --env-file "$E" "$img" >/dev/null; rc=$?; rm -f "$E"
  [ $rc = 0 ] || { log "production did not start on $img"; return 1; }
  for i in $(seq 1 12); do sleep 5; rev=$(api "$CONTAINER" /api/about | python3 -c 'import sys,json; print(json.load(sys.stdin).get("revision") or "?")' 2>/dev/null) && [ -n "$rev" ] && break; done
  [ -n "$rev" ] || { log "production did not come up on $img"; return 1; }
  log "production running $img (revision ${rev:0:7})"
}
stage(){ # $1 = image: runs it as $STAGING on a copy of production's database and judges it against production. Sets VERDICT; returns 0 on PASS
  local img="$1" S="$STAGING_DIR" E T0 rc i waited=0 verdict bot="skipped" out
  VERDICT=""
  if under "$APPDATA" "$S" || under "$MEDIA" "$S" || under "$S" "$MEDIA"; then   # staging's folder is emptied every time: never production's data, the media, or what holds them
    VERDICT="FAIL: STAGING_DIR ($S) is or holds production's data or the media - refusing to empty it"; log "staging $img -> $VERDICT"; return 1
  fi
  fresh_prod
  docker rm -f "$STAGING" >/dev/null 2>&1; rm -rf "$S"; mkdir -p "$S" || { VERDICT="FAIL: cannot create $S"; log "staging $img -> $VERDICT"; return 1; }
  # a consistent copy even while production writes (sqlite's own backup), made by production's own container through the mount the app itself uses:
  # the live database is never opened from the host (on Unraid a host reader on another path to an app's database than the app's own has
  # corrupted it). A plain copy when the container cannot make one (not running, or an older image)
  rm -f "$APPDATA/.staging-copy.db"
  if docker exec "$CONTAINER" python -c 'import sqlite3; s = sqlite3.connect("file:/config/dedupearr.db?mode=ro", uri=True); d = sqlite3.connect("/config/.staging-copy.db"); s.backup(d); d.close(); s.close()' >/dev/null 2>&1 \
     && mv -f "$APPDATA/.staging-copy.db" "$S/dedupearr.db" 2>/dev/null; then :
  else rm -f "$APPDATA/.staging-copy.db"; cp -a "$APPDATA/dedupearr.db" "$S/" 2>/dev/null || log "note: no database to copy - staging starts empty"; fi
  E=$(mktemp) || return 1
  envfile "$E" staging || { rm -f "$E"; VERDICT="FAIL: the settings (APP_ENV_FILE / ENV_HOOK) could not be read"; log "staging $img -> $VERDICT"; return 1; }
  T0=$(date +%s)
  # shellcheck disable=SC2046,SC2086
  docker run -d --name "$STAGING" -p "$STAGING_PORT:3092" -v "$S:/config" -v "$MEDIA:$MEDIA_MOUNT:ro" $(common_args) -e SCAN_TIME=23:59 -e FIX_MODE=off --env-file "$E" "$img" >/dev/null; rc=$?; rm -f "$E"
  [ $rc = 0 ] || { VERDICT="FAIL: the staging container did not start"; log "staging $img -> $VERDICT"; return 1; }
  # #55: the kinds a release adds on purpose are read from the label of the very image the staging container runs (asked of the container, so a tag
  # that moved meanwhile, production's image or an older build can never lend it their declaration); no label = the strict rule for every new kind
  docker image inspect "$(docker inspect "$STAGING" --format '{{.Image}}' 2>/dev/null)" --format '{{json .Config.Labels}}' > "$S/labels.json" 2>/dev/null || echo null > "$S/labels.json"
  # a copy whose database shows a recent scan does not scan at start, so ask it to
  for i in 1 2 3 4 5 6; do sleep 5; scan_now "$STAGING" && break; done
  while [ "$waited" -lt "$SCAN_WAIT" ]; do   # the copy carries production's last scan, so only a scan that STARTED after the copy came up counts
    sleep 10; waited=$((waited + 10))
    api "$STAGING" /api/state | python3 -c 'import sys,json; d=json.load(sys.stdin); r=d.get("last_run") or {}; sys.exit(0 if r and not (d.get("scanning") or {}).get("on") and float(r.get("started") or 0) >= float(sys.argv[1]) else 1)' "$T0" 2>/dev/null && break
  done
  api "$CONTAINER" /api/state > "$S/prod.json"; api "$STAGING" /api/state > "$S/stag.json"
  verdict=$(MEDIA_HOST="$MEDIA" MEDIA_MOUNT="$MEDIA_MOUNT" python3 - "$S/prod.json" "$S/stag.json" "$S/labels.json" "$NEW_KINDS_LABEL" "$T0" "$MIN_FILES" <<'EOF'
import json, os, re, sys, datetime
def load(p):
    try: return json.load(open(p))
    except Exception: return None
P, S, lab = load(sys.argv[1]), load(sys.argv[2]), load(sys.argv[3]); key, t0, min_files = sys.argv[4], float(sys.argv[5]), int(sys.argv[6])
if not isinstance(P, dict) or not isinstance(P.get("counts"), dict): print("FAIL: production's verdicts could not be read"); raise SystemExit
lr = (S.get("last_run") if isinstance(S, dict) else None) or {}
if not lr or (S.get("scanning") or {}).get("on") or float(lr.get("started") or 0) < t0: print("FAIL: staging did not finish a scan of its own"); raise SystemExit
if int(lr.get("files") or 0) < min_files: print(f"FAIL: staging's scan saw {lr.get('files')} files, fewer than MIN_FILES={min_files}"); raise SystemExit
declared = set(re.split(r"[\s,]+", str((lab if isinstance(lab, dict) else {}).get(key) or "").strip())) - {""}   # #55: the kinds this image adds on purpose
mount = os.environ.get("MEDIA_MOUNT", "/data").rstrip("/")
def seen(code):   # a few of the files behind a kind, with the day each last changed on disk: a detector change or a library change, at a glance
    out = []
    for it in [i for i in S.get("items") or [] if isinstance(i, dict) and i.get("code") == code][:3]:
        p = str(it.get("path") or ""); name = os.path.basename(p) or "?"
        try: name += f" (changed {datetime.date.fromtimestamp(os.path.getmtime(os.environ['MEDIA_HOST'] + p[len(mount):])):%Y-%m-%d})" if p.startswith(mount + "/") else ""
        except (OSError, KeyError, ValueError): pass
        out.append(name[:100])
    return f" (e.g. {'; '.join(out)})" if out else ""
pc, sc = P["counts"], S.get("counts") or {}; reasons, let = [], []
pn, sn = sum(pc.values()), sum(sc.values())
if pn and abs(sn - pn) > max(50, 0.2 * pn): reasons.append(f"files {pn} -> {sn} (>20% swing)")
for code in sorted(set(pc) | set(sc)):
    a, b = pc.get(code, 0), sc.get(code, 0)
    if a == 0 and b and code in declared: let.append(f"{code} {b}{seen(code)}")   # declared by this image: let through, but still named with its count and files
    elif a == 0 and b >= 5: reasons.append(f"{code}: new kind, {b} files production never had{seen(code)}")
    if a >= 10 and b == 0: reasons.append(f"{code}: vanished ({a} -> 0)")
bad = sorted(k for k, v in (S.get("clients") or {}).items() if not (v or {}).get("ok"))
if bad: reasons.append("clients not read on staging: " + ", ".join(bad))
note = f"; new kinds this image declares: {', '.join(let)}" if let else ""
print((f"PASS (prod {pn} | staged {sn} verdicts)" if not reasons else "FAIL: " + "; ".join(reasons)) + note)
EOF
)
  if [ -n "$PAGE_BOT" ]; then   # the page, clicked through on staging's own answers
    # shellcheck disable=SC2086
    out=$($PAGE_BOT "http://127.0.0.1:$STAGING_PORT" "$S" 2>&1); rc=$?; bot=$(printf '%s\n' "$out" | tail -n1)
    if [ $rc != 0 ] || printf '%s' "$bot" | grep -q failing; then
      case "$verdict" in PASS*) verdict="FAIL: page bot: ${bot:-exit $rc} (verdicts: $verdict)" ;; *) verdict="$verdict; page bot: ${bot:-exit $rc}" ;; esac
    fi
  fi
  docker rm -f "$STAGING" >/dev/null 2>&1
  VERDICT="$verdict"; log "staging $img -> $verdict | page bot: $bot"
  case "$verdict" in PASS*) return 0 ;; *) return 1 ;; esac
}
# a setting that has to be a number and is not (SCAN_WAIT=30m, PROD_SCAN_MAX_AGE=2h) used to be skipped without a word: no wait, no fresh
# production scan, and nothing in the log saying why. Now nothing is started and the log (and the phone message) names the setting.
# Only stage and update use these numbers: run and rollback (the way back from a bad update) never stop over them (QA round 6, LOW-1)
case "${1:-}" in stage|update) numbers="MIN_FILES SCAN_WAIT PROD_SCAN_MAX_AGE" ;; *) numbers="" ;; esac
for n in $numbers; do
  [[ "${!n}" =~ ^-?[0-9]+$ ]] && continue
  case $n in MIN_FILES) unit="a whole number of files, for example 1" ;; SCAN_WAIT) unit="a whole number of seconds, for example 1800 for 30 minutes" ;; *) unit="a whole number of seconds, for example 7200 for 2 hours" ;; esac
  log "the setting $n is '${!n}', but it has to be $unit - nothing was started or changed"
  notify "Dedupearr update not started" "The setting $n is '${!n}', but it has to be $unit. Nothing was started or changed; correct it in the settings file of the update script." high
  exit 2
done
# one deploy at a time: two crons calling update together must not race each other through rm/run
exec 9>"$LOCK"; flock -w 3600 9 || { log "another deploy is running - giving up after an hour"; exit 1; }
case "${1:-}" in
  run)
    img=${2:-}; [ -n "$img" ] || { docker pull -q "$IMG_REPO:latest" >/dev/null 2>&1 || log "pull failed - starting the local :latest"; img=$IMG_REPO:latest; }
    run_prod "$img" ;;
  stage)
    img=${2:-}; [ -n "$img" ] || { docker pull -q "$IMG_REPO:latest" >/dev/null 2>&1 || log "pull failed - staging the local :latest"; img=$IMG_REPO:latest; }
    stage "$img" ;;
  rollback)
    prev=$(grep '^previous=' "$STATE" 2>/dev/null | cut -d= -f2-)
    [ -n "$prev" ] || { log "no previous image recorded in $STATE"; exit 1; }
    if run_prod "$prev"; then log "rolled back to $prev"; notify "Dedupearr rolled back" "$prev"; else notify "Dedupearr rollback FAILED" "$prev" high; exit 1; fi ;;
  update)
    docker pull -q "$IMG_REPO:latest" >/dev/null 2>&1 || { log "pull failed"; exit 1; }
    new=$(docker image inspect "$IMG_REPO:latest" --format '{{.Id}}' 2>/dev/null); cur=$(docker inspect "$CONTAINER" --format '{{.Image}}' 2>/dev/null)
    [ -n "$new" ] || { log "pulled, but $IMG_REPO:latest is not here"; exit 1; }
    [ "$new" = "$cur" ] && { log "production already runs the newest image"; exit 0; }
    # stage and promote the exact image pulled, by id: staging takes a while, and anything else (a demo refresh, Watchtower) may pull a newer :latest
    # meanwhile; promoting by the name would then start a build that never went through staging (same race as auditarr #106)
    if stage "$new"; then
      record_previous "$cur"
      [ "$(docker image inspect "$IMG_REPO:latest" --format '{{.Id}}' 2>/dev/null)" = "$new" ] || log "note: :latest moved while staging ran - promoting the image that passed; the newer one waits for the next update"
      kinds=$(printf '%s' "${VERDICT:-}" | sed -n 's/.*; \(new kinds this image declares: .*\)$/\1/p')   # #55: named in the message, even with NOTIFY_UPDATED=0
      if docker tag "$new" "$IMG_REPO:latest" && run_prod "$IMG_REPO:latest"; then
        if [ -n "$kinds" ]; then notify "Dedupearr updated, with a new kind of verdict" "The new version passed its staged check and is live. ${kinds:0:600}"
        elif [ "$NOTIFY_UPDATED" = 0 ]; then log "updated (no message, NOTIFY_UPDATED=0)"
        else notify "Dedupearr updated" "The new version passed its staged check and is live."; fi
      else notify "Dedupearr update did not start" "The new version passed its staged check but the app did not come up afterwards. See $LOG; 'dedupearr-deploy.sh rollback' starts the previous one." high; exit 1; fi
    else
      log "staging failed - production kept"; v=${VERDICT:-}; notify "Dedupearr update held back" "The new version did not pass its staged check, so the running one was kept. ${v:0:600}" high; exit 1
    fi ;;
  *) echo "usage: $0 run [image] | stage [image] | update | rollback"; exit 2 ;;
esac
