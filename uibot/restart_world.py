"""The restart world (#22) for uibot/restart_bot.js: the fake disk and the fake clients in one process that stays up, the real app in another that
the bot kills and starts again against the same config folder. Lesson of #17: what the clients said must survive a restart.
  python3 restart_world.py mocks <dir>             build the fake disk in <dir>/data, start the fake clients, write <dir>/world.json, stay up
  python3 restart_world.py app <dir> <port>        the app as with --daemon (CONFIG_DIR=<dir>/config, FIX_MODE=on), the fake clients from world.json
  RESTART_WORLD_DIE_MOVING=<path>: the app kills itself the moment that file has moved into the holding bin, before the move is recorded as done (#47)"""
import json, os, signal, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, os.path.join(ROOT, "tests")); sys.path.insert(0, ROOT)
import fake_disk, mock_clients  # noqa: E402

mode, top = sys.argv[1], os.path.abspath(sys.argv[2]); DATA = os.path.join(top, "data")
if mode == "mocks":
    P = fake_disk.build(DATA); P.update(mock_clients.extra_files(DATA, fake_disk.blob))
    srv = mock_clients.start(mock_clients.world_for(P, DATA), 0)
    json.dump({"port": srv.server_address[1], "paths": P, "planted": fake_disk.PLANTED}, open(os.path.join(top, "world.json.tmp"), "w")); os.replace(os.path.join(top, "world.json.tmp"), os.path.join(top, "world.json"))
    while True: time.sleep(3600)
w = json.load(open(os.path.join(top, "world.json")))
at = time.localtime(time.time() + 12 * 3600)   # the nightly scan is half a day away: nothing but the first start scans
os.environ.update(CONFIG_DIR=os.path.join(top, "config"), SCAN_ROOTS=DATA, PORT=sys.argv[3], FIX_MODE="on", MIN_SIZE_MB="1", HASH_BUDGET_MB="100", CLIENT_TIMEOUT="5",
                  SEED_MIN_RATIO="1.0", SEED_MIN_DAYS="14", SEED_RULE="both", SCAN_TIME=f"{at.tm_hour:02d}:{at.tm_min:02d}", **mock_clients.env_for(f"http://127.0.0.1:{w['port']}"))
fake_disk.PLANTED.update({p: tuple(v) for p, v in w["planted"].items()})
import dedupearr  # noqa: E402
fake_disk.planted_times(dedupearr)
if (trap := os.environ.get("RESTART_WORLD_DIE_MOVING")):
    real_rename = os.rename
    def rename(src, dst, *a, **k):
        real_rename(src, dst, *a, **k)
        if src == trap and dst.startswith(dedupearr.HOLDING_DIR + os.sep): os.kill(os.getpid(), signal.SIGKILL)   # a container killed mid-fix
    os.rename = rename
sys.argv = [dedupearr.__file__, "--daemon"]; sys.exit(dedupearr.main())
