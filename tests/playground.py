"""The playground in one process (sandbox/run.sh runs this): the fake disk, the fake clients and arrs beside it, and the real app as with --daemon.
Run: python3 tests/playground.py [fake disk root, default /data] [port for the fake clients, default 8765]

One process on purpose (D9, 2026-12-16): the app counts a file's time in a recycle bin and Plex's day of grace from when the file got to its place
(#48, D7), and on a fake disk built a second ago every file got there a second ago. Here the app believes the dates the fake disk planted
(fake_disk.planted_times), as the tests do, so the playground keeps its old recycle-bin file and its Plex examples."""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); sys.path.insert(0, os.path.dirname(HERE))
import fake_disk, mock_clients  # noqa: E402

root = sys.argv[1] if len(sys.argv) > 1 else "/data"; port = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
P = fake_disk.build(root) if not os.path.exists(os.path.join(root, "media")) else fake_disk.paths(root)   # a fresh tmpfs every start; an existing disk is kept, as mock_clients.py does
P.update(mock_clients.extra_files(root, fake_disk.blob))
mock_clients.start(mock_clients.world_for(P, root), port, "0.0.0.0")   # the same world, address and port as mock_clients.py <port> <root>
import dedupearr  # noqa: E402
fake_disk.planted_times(dedupearr)
sys.argv = [dedupearr.__file__, "--daemon"]; sys.exit(dedupearr.main())
