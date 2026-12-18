"""A fake Deluge, NZBGet, qBittorrent, rTorrent, Transmission, SABnzbd, Sonarr, Radarr and Plex in one small HTTP server, answering in the shapes the real
ones use (Deluge/NZBGet/qBittorrent/arrs recorded from a real server on 2026-11-12; rTorrent 0.16 XML-RPC, Transmission 4.1 RPC, SABnzbd 5.1 API and
the arrs' Download Clients list recorded 2026-11-18; Plex's library list and paged item list written 2026-11-22 from its documented JSON shapes,
not recorded from a real server). start(world, port) -> server; world = {"deluge": [torrents], "nzbget": [history], "qbit": [torrents],
"rtorrent": [...], "transmission": [...], "sab": [history], "arr": {app: [history records]}, "downloadclients": {app: [entries]}}.
A download-client entry whose host is "@mock" points at this server, so discovery from the arrs finds the fake clients.
Each torrent: {"id", "name", "save_path", "files": [relative paths], "state", "ratio", "seeding_time", "label", "finished"}; "added"/"completed"
(epoch) default to the seeding time before now, so a test sets them only to make a seeding clock look reset (#50).
world["_down"] = {"deluge", "qbit", ...}: those clients answer 503 at their own address, so a test can take one client down without changing
its address (D5: a changed address is another client)."""
import json, re, threading, time, urllib.parse, xmlrpc.client
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import os, random

def extra_files(DATA, blob):
    """Three situations only a client or an arr can explain, added to the fake disk: a software torrent, a finished usenet download, one still downloading."""
    return {"soft": blob(f"{DATA}/torrents/software/Some.App.2026/Some.App.2026.iso", 2, "someapp"),
            "usenet": blob(f"{DATA}/completed/tv/Show.S01E01.1080p.WEB/Show.S01E01.1080p.WEB.mkv", 2, "usenet-show"),
            "usenet_new": blob(f"{DATA}/completed/tv/Fresh.S01E02.1080p.WEB/Fresh.S01E02.1080p.WEB.mkv", 2, "usenet-fresh"),
            "usenet_failed": blob(f"{DATA}/incomplete/Big.Pack.2160p.#54/Big.Pack.Scene.03.2160p.mp4", 2, "usenet-failed"),   # same size as library files: the lookalike path
            "usenet_failed2": blob(f"{DATA}/incomplete/Big.Pack.2160p.#54/Big.Pack.Scene.04.2160p.mp4", 3, "usenet-failed-2"),
            "await_imp": blob(f"{DATA}/completed/tv/Later.Show.S02E01.1080p.WEB/Later.Show.S02E01.1080p.WEB.mkv", 4, "await-import"),   # #20: finished, Sonarr is about to import it
            "blocked_imp": blob(f"{DATA}/completed/movies/Odd.Film.2025.1080p.WEB/Odd.Film.2025.1080p.WEB.mkv", 5, "blocked-import"),   # #20: finished, Radarr cannot import it on its own   # a size nothing shares: the unmatched path
            # P2.3 (2026-11-18): rTorrent, Transmission and SABnzbd, found through Sonarr's Download Clients page
            "rt_seed": blob(f"{DATA}/torrents/movies/Old.Film.1999.1080p.BluRay/Old.Film.1999.1080p.BluRay.mkv", 7, "rt-seed"),   # rTorrent seeds it, no arr imported it
            "rt_left": blob(f"{DATA}/torrents/tv/Gone.Show.S02E03.1080p.WEB.mkv", 8, "rt-left"),   # rTorrent, past the rule, Sonarr's import replaced since: a leftover rTorrent must remove itself
            "tr_dl": blob(f"{DATA}/torrents/tv/Coming.Soon.S01E01.1080p.WEB.mkv", 9, "tr-dl"),   # Transmission is still downloading it
            "tr_pack1": blob(f"{DATA}/torrents/anime/Pack.Anime.S01/Pack.Anime.S01E01.1080p.mkv", 10, "tr-pack-1"),   # a private two-file torrent seeding in Transmission
            "tr_pack2": blob(f"{DATA}/torrents/anime/Pack.Anime.S01/Pack.Anime.S01E02.1080p.mkv", 11, "tr-pack-2"),
            "sab_done": blob(f"{DATA}/usenet/complete/Sab.Film.2024.1080p.WEB/Sab.Film.2024.1080p.WEB.mkv", 12, "sab-done"),   # SABnzbd finished it, Radarr imported it, the library moved on
            "sab_failed": blob(f"{DATA}/usenet/incomplete/Sab.Broken.2023.2160p/Sab.Broken.2023.2160p.mkv", 13, "sab-failed"),   # a failed SABnzbd job nobody imported
            # P2.5 (2026-11-22): library files the fake Plex does not show. Sizes nothing else has, so no download becomes their lookalike
            "px_outside": blob(f"{DATA}/media/kids/Small Film (2020)/Small Film (2020).mkv", 14, "px-outside", time.time() - 9 * 86400),   # a library folder no Plex library looks in
            "px_unindexed": blob(f"{DATA}/media/movies/Odd Name Film/odd_name_film_final_v2.mkv", 15, "px-unindexed", time.time() - 3 * 86400),   # inside Plex's film folder, three days old, not indexed
            "px_fresh": blob(f"{DATA}/media/tv/New Show/Season 01/New.Show.S01E01.1080p.mkv", 16, "px-fresh", time.time() - 3600),   # inside Plex's show folder, an hour old, not indexed yet: the day of grace
            "px_trailer": blob(f"{DATA}/media/movies/Heat (1995)/Trailers/Heat.1995.Trailer.mkv", 17, "px-trailer", time.time() - 30 * 86400),   # an extra Plex files under its film, not on its own
            "px_music": blob(f"{DATA}/media/music/Some Band/Some.Band.Live.2019.mkv", 18, "px-music", time.time() - 30 * 86400)}   # a concert film inside Plex's music library, which is not read

def world_for(P, DATA):
    """What the fake clients and arrs know about the fake disk (P = paths from fake_disk.build + extra_files)."""
    rel = lambda p: os.path.relpath(p, os.path.dirname(os.path.dirname(p)))
    return {"deluge": [
        {"id": "dup1", "name": "Dune.Part.Two.2024.2160p.WEB-DL", "save_path": f"{DATA}/torrents/movies", "files": [os.path.basename(P["dup_dl"])], "state": "Seeding", "ratio": 2.5, "seeding_time": 30 * 86400, "label": "movies"},
        {"id": "hdr1", "name": "Frieren.S01E01.1080p.BluRay", "save_path": f"{DATA}/torrents/anime", "files": [os.path.basename(P["hdr_dl"])], "state": "Seeding", "ratio": 0.02, "seeding_time": 2 * 86400, "label": "cleanuparr-unlinked", "private": True},
        {"id": "scary", "name": "Scary.Movie.2026.1080p.BluRay.x264-EniaHD", "save_path": f"{DATA}/torrents/movies", "files": [os.path.basename(P["other_dl"])], "state": "Seeding", "ratio": 1.31, "seeding_time": 3 * 86400, "label": "movies"},
        {"id": "soft", "name": "Some.App.2026", "save_path": f"{DATA}/torrents/software", "files": [rel(P["soft"])], "state": "Seeding", "ratio": 0.4, "seeding_time": 2 * 86400, "label": ""}],
        "nzbget": [{"id": 7, "name": "Show.S01E01.1080p.WEB", "dir": os.path.dirname(P["usenet"]), "label": "tv"},
                   {"id": 54, "name": "Big.Pack.2160p", "dir": os.path.dirname(P["usenet_failed"]), "label": "", "status": "FAILURE/HEALTH"},
                   {"id": 61, "name": "Later.Show.S02E01.1080p.WEB", "dir": os.path.dirname(P["await_imp"]), "label": "tv"},
                   {"id": 62, "name": "Odd.Film.2025.1080p.WEB", "dir": os.path.dirname(P["blocked_imp"]), "label": "movies"}],
        # each arr's queue (what Sonarr/Radarr return from /api/v3/queue, trimmed to the fields used): one waiting, one blocked
        "queue": {"sonarr": [{"title": "Later.Show.S02E01.1080p.WEB", "outputPath": os.path.dirname(P["await_imp"]), "trackedDownloadState": "importPending", "trackedDownloadStatus": "ok", "statusMessages": []}],
                  "radarr": [{"title": "Odd.Film.2025.1080p.WEB", "outputPath": os.path.dirname(P["blocked_imp"]), "trackedDownloadState": "importPending", "trackedDownloadStatus": "warning",
                              "statusMessages": [{"title": "Odd.Film.2025.1080p.WEB", "messages": ["Found matching movie via grab history, but release was matched to movie by ID. Manual Import required."]}]}]},   # a failed job whose partial files stayed in incomplete/ (seen on a real server 2026-11-12: 243 GB)
        "nzbget_queue": [{"id": 8, "name": "Fresh.S01E02.1080p.WEB", "dir": os.path.dirname(P["usenet_new"]), "label": "tv"}],
        "qbit": [],
        "rtorrent": [{"id": "A1B2C3D4E5F60718293A4B5C6D7E8F9012345678", "name": "Old.Film.1999.1080p.BluRay", "dir": os.path.dirname(P["rt_seed"]), "files": [os.path.basename(P["rt_seed"])], "label": "Software", "complete": 1, "ratio": 2500, "private": 0, "finished_ago": 40 * 86400},
                     {"id": "B1B2C3D4E5F60718293A4B5C6D7E8F9012345678", "name": "Gone.Show.S02E03.1080p.WEB.mkv", "dir": os.path.dirname(P["rt_left"]), "files": [os.path.basename(P["rt_left"])], "label": "tv-sonarr", "complete": 1, "ratio": 2000, "private": 1, "finished_ago": 30 * 86400}],
        "transmission": [{"id": 1, "hash": "272ec1f973608801bc707c4aa4f3e168c5b6bf79", "name": "Coming.Soon.S01E01.1080p.WEB.mkv", "dir": os.path.dirname(P["tr_dl"]), "files": [os.path.basename(P["tr_dl"])], "status": 4, "done": 0.4, "ratio": 0.0, "seeding": 0, "private": False, "labels": ["tv-sonarr"]},
                         {"id": 2, "hash": "33f13a0fe531738ef0c2316c4bfaf7fa7c3b4b98", "name": "Pack.Anime.S01", "dir": os.path.dirname(os.path.dirname(P["tr_pack1"])), "files": ["Pack.Anime.S01/" + os.path.basename(P["tr_pack1"]), "Pack.Anime.S01/" + os.path.basename(P["tr_pack2"])], "status": 6, "done": 1.0, "ratio": 0.3, "seeding": 3 * 86400, "private": True, "labels": []}],
        "sab": [{"nzo_id": "SABnzbd_nzo_done", "name": "Sab.Film.2024.1080p.WEB", "status": "Completed", "category": "movies", "storage": P["sab_done"], "path": os.path.dirname(P["sab_done"]).replace("/complete/", "/incomplete/")},
                {"nzo_id": "SABnzbd_nzo_fail", "name": "Sab.Broken.2023.2160p", "status": "Failed", "category": "movies", "storage": os.path.dirname(P["sab_failed"]), "path": os.path.dirname(P["sab_failed"]), "fail_message": "Download failed - Not on your server(s)"}],
        # each arr's Download Clients page (/api/v3/downloadclient, recorded shape: implementation, enable, priority, fields[{name, value}]; passwords come back as ********)
        "downloadclients": {"sonarr": [_dc("Deluge", True, 1, "/deluge"), _dc("Nzbget", True, 1, "/nzbget"), _dc("RTorrent", True, 2, "rtorrent/RPC2"), _dc("Transmission", True, 2, "/transmission/transmission/"), _dc("Sabnzbd", True, 1, "/sabnzbd")],
                            "radarr": [_dc("QBittorrent", False, 3, "/qbit"), _dc("RTorrent", False, 2, "RPC2", port=9), _dc("Flood", False, 1, "")]},
        "arr": {"sonarr": [{"eventType": "downloadFolderImported", "date": "2026-10-14T03:00:00Z", "sourceTitle": "Shogun.S01E05.1080p.WEB.h264-GRP", "data": {"droppedPath": P["unmatched"], "importedPath": f"{DATA}/media/tv/Shogun/Season 01/Shogun - S01E05 - Broken to the Fist WEBDL-1080p.mkv"}},
                           {"eventType": "downloadFolderImported", "date": "2026-11-01T03:00:00Z", "sourceTitle": "Show.S01E01.1080p.WEB", "data": {"droppedPath": P["usenet"], "importedPath": f"{DATA}/media/tv/Show/Season 01/Show - S01E01.mkv"}},
                           {"eventType": "downloadFolderImported", "date": "2026-10-20T03:00:00Z", "sourceTitle": "Gone.Show.S02E03.1080p.WEB", "data": {"droppedPath": P["rt_left"], "importedPath": f"{DATA}/media/tv/Gone Show/Season 02/Gone Show - S02E03.mkv"}}],
                "radarr": [{"eventType": "downloadFolderImported", "date": "2026-10-25T03:00:00Z", "sourceTitle": "Sab.Film.2024.1080p.WEB", "data": {"droppedPath": P["sab_done"], "importedPath": f"{DATA}/media/movies/Sab Film (2024)/Sab Film (2024).mkv"}}]},
        # P2.5: the fake Plex. Three libraries (films, shows over two folders, music); every library file of the fake disk is indexed except the planted
        # px_* ones and the second name of the library twin. Each item: {"title", "media": [[part files of one version], ...]}
        "plex": {"token": "plex-test-token", "sections": [
            {"key": "1", "type": "movie", "title": "Films", "locations": [f"{DATA}/media/movies"], "items": [{"title": os.path.basename(os.path.dirname(P[k])), "media": [[P[k]]]} for k in ("real_lib", "dup_lib", "other_lib", "twin_a")]},
            {"key": "2", "type": "show", "title": "Shows", "locations": [f"{DATA}/media/tv", f"{DATA}/media/anime"], "items": [{"title": os.path.basename(P[k]), "media": [[P[k]]]} for k in ("hdr_lib", "look_lib", "lib_only")]},
            {"key": "3", "type": "artist", "title": "Music", "locations": [f"{DATA}/media/music"], "items": []}]},
        # each arr's library folders, and Sonarr's anime flag per series (what a real Sonarr returns, trimmed to the fields used)
        "roots": {"sonarr": [f"{DATA}/media/tv", f"{DATA}/media/anime"], "radarr": [f"{DATA}/media/movies"]},
        "series": [{"id": 1, "title": "Frieren", "seriesType": "anime", "path": f"{DATA}/media/anime/Frieren"},
                   {"id": 2, "title": "Frieren", "seriesType": "standard", "path": f"{DATA}/media/tv/Frieren"},
                   {"id": 3, "title": "The Bear", "seriesType": "standard", "path": f"{DATA}/media/tv/The Bear"}]}

def _dc(impl, enable, priority, base, port=None, host="@mock"):
    """One entry of an arr's Download Clients list, in the recorded shape."""
    fields = [{"name": "host", "value": host}, {"name": "port", "value": port or "@port"}, {"name": "useSsl", "value": False}, {"name": "urlBase", "value": base or None},
              {"name": "username", "value": "test" if impl not in ("Deluge", "Sabnzbd") else None}, {"name": "password", "value": "********"}, {"name": "tvCategory", "value": "tv"}]
    if impl == "Sabnzbd": fields.append({"name": "apiKey", "value": "********"})
    return {"enable": enable, "protocol": "usenet" if impl in ("Nzbget", "Sabnzbd") else "torrent", "priority": priority, "removeCompletedDownloads": True, "removeFailedDownloads": True,
            "name": impl, "fields": fields, "implementationName": impl, "implementation": impl, "configContract": f"{impl}Settings", "infoLink": "", "tags": [], "id": priority}

def env_for(M):
    """The environment that points Dedupearr at a mock listening at M. rTorrent, Transmission and SABnzbd have no address here on purpose:
    Dedupearr finds them on Sonarr's Download Clients page (P2.0). Only SABnzbd's API key is set, because the arrs never share it.
    Plex (P2.5) is set like an arr: its address and its token."""
    return dict(PLEX_URL=f"{M}/plex", PLEX_TOKEN="plex-test-token", DELUGE_URL=f"{M}/deluge", DELUGE_PASSWORD="test", NZBGET_URL=f"{M}/nzbget", NZBGET_USER="test", NZBGET_PASSWORD="test", QBIT_URL=f"{M}/qbit", QBIT_USER="test", QBIT_PASSWORD="test",
                SABNZBD_APIKEY="test", SONARR_URL=f"{M}/sonarr", SONARR_APIKEY="test", RADARR_URL=f"{M}/radarr", RADARR_APIKEY="test")

def _mangle(obj, rnd, depth=0):
    """One random wound somewhere in a reply: a key gone, a null, a wrong type, a huge string, odd unicode."""
    if isinstance(obj, dict) and obj:
        k = rnd.choice(list(obj)); op = rnd.choice(["drop", "null", "str", "num", "list", "recurse", "recurse", "huge"])
        if op == "drop": obj.pop(k)
        elif op == "null": obj[k] = None
        elif op == "str": obj[k] = "nope \u202e"
        elif op == "num": obj[k] = -1
        elif op == "list": obj[k] = []
        elif op == "huge": obj[k] = "x" * 20000
        elif depth < 4: _mangle(obj[k], rnd, depth + 1)
    elif isinstance(obj, list) and obj:
        i = rnd.randrange(len(obj)); op = rnd.choice(["recurse", "recurse", "drop", "wrong"])
        if op == "drop": obj.pop(i)
        elif op == "wrong": obj[i] = rnd.choice([None, 3, "x", {}])
        elif depth < 4: _mangle(obj[i], rnd, depth + 1)
    return obj

def _plex(h, world, u, q):
    """Plex Media Server's two read calls, in its JSON shapes: GET /library/sections (MediaContainer.Directory[] with key, type, title, Location[].path)
    and GET /library/sections/<key>/all?type=1|4 (MediaContainer.Metadata[].Media[].Part[].file), paged by the X-Plex-Container-Start and
    X-Plex-Container-Size headers (then with totalSize and offset). The token must come in the X-Plex-Token header: 401 otherwise, and a token in
    the address is recorded as a fault. Without Accept: application/json Plex answers XML, and so does this.
    Knobs in world["plex"]: "prefix": (as Plex sees it, as the disk has it); "fail": {"key", "start", "how": "error" | "short"}: from that item on,
    that library's pages fail or come back empty."""
    px = world.get("plex") or {}; tok = px.get("token", "plex-test-token"); world["_plex_calls"] = world.get("_plex_calls", 0) + 1
    if "x-plex-token" in u.query.lower() or tok in h.path: world["_plex_token_in_url"] = True
    if h.headers.get("X-Plex-Token") != tok: return h._send(None, 401, b"<html><head><title>Unauthorized</title></head><body><h1>401 Unauthorized</h1></body></html>")
    if "application/json" not in (h.headers.get("Accept") or ""): return h._send(None, 200, b'<?xml version="1.0" encoding="UTF-8"?>\n<MediaContainer size="0"></MediaContainer>')
    seen = lambda p: px["prefix"][0] + p[len(px["prefix"][1]):] if px.get("prefix") and p.startswith(px["prefix"][1]) else p; secs = px.get("sections", [])
    if u.path == "/plex/library/sections":
        return h._send({"MediaContainer": {"size": len(secs), "allowSync": False, "title1": "Plex Library", "Directory": [
            {"allowSync": True, "art": "/:/resources/movie-fanart.jpg", "composite": f"/library/sections/{s['key']}/composite/1795000000", "filters": True, "refreshing": False, "thumb": "/:/resources/movie.png", "key": s["key"], "type": s["type"],
             "title": s["title"], "agent": {"movie": "tv.plex.agents.movie", "show": "tv.plex.agents.series", "artist": "tv.plex.agents.music"}.get(s["type"], "com.plexapp.agents.none"), "scanner": "Plex Movie" if s["type"] == "movie" else "Plex TV Series" if s["type"] == "show" else "Plex Music",
             "language": "en-US", "uuid": f"0f0e0d0c-0000-4000-8000-00000000000{n}", "updatedAt": 1795000000, "createdAt": 1790000000, "scannedAt": 1795000000, "content": True, "directory": True, "contentChangedAt": 4242, "hidden": 0,
             "Location": [{"id": 10 * n + k, "path": seen(loc)} for k, loc in enumerate(s["locations"], 1)]} for n, s in enumerate(secs, 1)]}})
    m = re.fullmatch(r"/plex/library/sections/([^/]+)/all", u.path); sec = next((s for s in secs if m and s["key"] == m.group(1)), None)
    if sec is None: return h._send(None, 404, b"<html><head><title>Not Found</title></head><body><h1>404 Not Found</h1></body></html>")
    world["_plex_asked"] = sorted(set(world.get("_plex_asked", [])) | {sec["key"]})
    items = sec.get("items", []) if q.get("type", [""])[0] == {"movie": "1", "show": "4"}.get(sec["type"]) else []
    paged = h.headers.get("X-Plex-Container-Size") is not None; start = int(h.headers.get("X-Plex-Container-Start") or 0); size = int(h.headers.get("X-Plex-Container-Size") or len(items) or 1)
    page = items[start:start + size]; fail = px.get("fail") or {}
    if fail.get("key") == sec["key"] and start >= fail.get("start", 0):
        if fail.get("how") == "error": return h._send(None, 500, b"<html><head><title>Internal Server Error</title></head><body><h1>500 Internal Server Error</h1></body></html>")
        page = []
    kind = "movie" if sec["type"] == "movie" else "episode"
    mc = {"size": len(page), **({"totalSize": len(items), "offset": start} if paged else {}), "allowSync": True, "art": "/:/resources/movie-fanart.jpg", "identifier": "com.plexapp.plugins.library", "librarySectionID": int(sec["key"]) if sec["key"].isdigit() else 0,
          "librarySectionTitle": sec["title"], "librarySectionUUID": "0f0e0d0c-0000-4000-8000-000000000001", "mediaTagPrefix": "/system/bundle/media/flags/", "mediaTagVersion": 1795000000, "thumb": "/:/resources/movie.png", "title1": sec["title"], "title2": "All", "viewGroup": kind, "viewMode": 65592}
    if page: mc["Metadata"] = [{"ratingKey": str(1000 + start + n), "key": f"/library/metadata/{1000 + start + n}", "guid": f"plex://{kind}/5d77{start + n:020d}", "type": kind, "title": it["title"], "librarySectionTitle": sec["title"], "librarySectionID": mc["librarySectionID"],
                                "addedAt": 1795000000, "updatedAt": 1795000000, **({"grandparentTitle": it["title"].split(".S0")[0], "parentIndex": 1, "index": start + n + 1} if kind == "episode" else {"year": 2020}),
                                "Media": [{"id": 2000 + 10 * (start + n) + v, "duration": 5400000, "bitrate": 8000, "width": 1920, "height": 1080, "aspectRatio": 1.78, "audioChannels": 6, "audioCodec": "eac3", "videoCodec": "h264", "videoResolution": "1080", "container": "mkv", "videoFrameRate": "24p",
                                           "Part": [{"id": 3000 + 100 * (start + n) + 10 * v + k, "key": f"/library/parts/{3000 + 100 * (start + n) + 10 * v + k}/1795000000/file.mkv", "duration": 5400000, "file": seen(f), "size": 1, "container": "mkv"} for k, f in enumerate(parts)]} for v, parts in enumerate(it["media"])]} for n, it in enumerate(page)]
    return h._send({"MediaContainer": mc})

def start(world, port=0, host="127.0.0.1", mangle_seed=None):
    rnd = random.Random(mangle_seed) if mangle_seed is not None else None
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def _send(self, obj, code=200, raw=None):
            if rnd is not None and raw is None and obj is not None and rnd.random() < 0.6: obj = _mangle(json.loads(json.dumps(obj)), rnd)
            b = raw if raw is not None else json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
            if getattr(self, "_cookie", None): self.send_header("Set-Cookie", self._cookie)
            self.end_headers(); self.wfile.write(b)
        def _body(self):
            n = int(self.headers.get("Content-Length") or 0); return self.rfile.read(n) if n else b""
        def _down(self):
            first = urllib.parse.urlparse(self.path).path.strip("/").split("/")[0]
            if first in world.get("_down", ()): self._send(None, 503, b"<html><body><h1>503 Service Unavailable</h1></body></html>"); return True
            return False
        def do_GET(self):
            if self._down(): return
            u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
            if u.path.startswith("/qbit/api/v2/torrents/info"): return self._send([{"hash": t["id"], "name": t["name"], "save_path": t["save_path"], "state": t["state"], "ratio": t["ratio"], "seeding_time": t["seeding_time"], "category": t.get("label", ""), "progress": 1.0 if t.get("finished", True) else 0.5,
                                                                                    "added_on": int(t.get("added") or time.time() - t["seeding_time"] - 3600), "completion_on": int(t.get("completed") or time.time() - t["seeding_time"]) if t.get("finished", True) else -1, **({"magnet_uri": t["magnet"]} if t.get("magnet") else {})} for t in world.get("qbit", [])])
            if u.path.startswith("/qbit/api/v2/torrents/files"):
                t = next((t for t in world.get("qbit", []) if t["id"] == q.get("hash", [""])[0]), None); return self._send([{"name": f, "size": 1, "progress": 1} for f in (t["files"] if t else [])])
            for app in ("sonarr", "radarr", "whisparr", "sportarr", "lidarr"):
                v = "v1" if app == "lidarr" else "v3"
                if u.path == f"/{app}/api/{v}/downloadclient":
                    if self.headers.get("X-Api-Key") != "test": return self._send({"error": "Unauthorized"}, 401)
                    host, port = self.server.server_address[:2]
                    lst = json.loads(json.dumps(world.get("downloadclients", {}).get(app, [])))
                    for e in lst:
                        for f in e["fields"]:
                            if f["value"] == "@mock": f["value"] = host
                            if f["value"] == "@port": f["value"] = port
                    return self._send(lst)
                if u.path == f"/{app}/api/{v}/rootfolder": return self._send([{"id": n + 1, "path": r} for n, r in enumerate(world.get("roots", {}).get(app, []))])
                if app == "sonarr" and u.path == "/sonarr/api/v3/series": return self._send(world.get("series", []))
                if u.path == f"/{app}/api/{v}/history":
                    if self.headers.get("X-Api-Key") != "test": return self._send({"error": "Unauthorized"}, 401)
                    recs = world.get("arr", {}).get(app, []); page = int(q.get("page", ["1"])[0]); size = int(q.get("pageSize", ["500"])[0])
                    return self._send({"page": page, "pageSize": size, "totalRecords": len(recs), "records": recs[(page - 1) * size: page * size]})
                if u.path == f"/{app}/api/{v}/queue":
                    if self.headers.get("X-Api-Key") != "test": return self._send({"error": "Unauthorized"}, 401)
                    recs = world.get("queue", {}).get(app, []); return self._send({"page": 1, "pageSize": 500, "totalRecords": len(recs), "records": recs})
                if u.path == f"/{app}/api/v3/system/status": return self._send({"appName": app, "version": "4.0.0"}) if self.headers.get("X-Api-Key") == "test" else self._send({"error": "Unauthorized"}, 401)
            if u.path == "/sabnzbd/api":   # SABnzbd 5.1, recorded 2026-11-18
                if q.get("apikey", [""])[0] != "test": return self._send({"status": False, "error": "API Key Incorrect"})
                mode = q.get("mode", [""])[0]
                if mode == "history": return self._send({"history": {"noofslots": len(world.get("sab", [])), "ppslots": 0, "day_size": "0 B", "week_size": "0 B", "month_size": "0 B", "total_size": "0 B", "last_history_update": 1, "version": "5.1.3",
                                                                     "slots": [{"completed": 1794992385, "name": h["name"], "nzb_name": h["name"] + ".nzb", "category": h["category"], "pp": "D", "script": "None", "report": "", "url": None, "status": h["status"], "nzo_id": h["nzo_id"],
                                                                                "storage": h["storage"], "path": h["path"], "script_line": "", "download_time": 0, "postproc_time": 0, "downloaded": 1, "completeness": None, "fail_message": h.get("fail_message", ""), "url_info": "",
                                                                                "bytes": 1, "meta": None, "series": None, "md5sum": "", "password": None, "duplicate_key": h["name"].lower(), "archive": False, "time_added": 1794992212, "size": "1 B", "action_line": "", "loaded": False, "retry": h["status"] == "Failed"} for h in world.get("sab", [])]}})
                if mode == "queue": return self._send({"queue": {"version": "5.1.3", "paused": False, "noofslots": len(world.get("sab_queue", [])), "status": "Downloading", "slots": [{"nzo_id": g["nzo_id"], "filename": g["name"], "labels": [], "cat": g.get("category", ""), "mbleft": "1", "mb": "2", "percentage": "50", "status": "Downloading"} for g in world.get("sab_queue", [])]}})
                if mode == "get_config": return self._send({"config": {"misc": {"download_dir": world.get("sab_incomplete", "Downloads/incomplete"), "complete_dir": "Downloads/complete"}}})
                world.setdefault("_writes", []).append(("SABnzbd", mode)); return self._send({"status": False, "error": "not implemented"})
            if u.path.startswith("/plex/"): return _plex(self, world, u, q)   # P2.5
            self._send({"error": "not found"}, 404)
        def _xml(self, result=None, fault=None):
            if rnd is not None and fault is None and rnd.random() < 0.6: result = _mangle(json.loads(json.dumps(result)), rnd)
            b = (xmlrpc.client.dumps(fault) if fault else xmlrpc.client.dumps((result,), methodresponse=True, allow_none=True)).encode()
            self.send_response(200); self.send_header("Content-Type", "text/xml"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        def do_POST(self):
            raw = self._body()
            if self._down(): return
            u = urllib.parse.urlparse(self.path)
            if u.path == "/deluge/json":
                r = json.loads(raw or b"{}"); m = r.get("method"); p = r.get("params") or []; res = None
                if m == "auth.login": res = (p[0] == "test"); self._cookie = "_session_id=abc; Path=/"
                elif m == "web.connected": res = world.setdefault("_deluge_connected", False)
                elif m == "web.get_hosts": res = [["ae16eb61ae16eb61", "127.0.0.1", 58846, "localclient"]]
                elif m == "web.connect": world["_deluge_connected"] = True; res = ["core.add_torrent_file"]
                elif m == "core.get_torrents_status":
                    res = {t["id"]: {"name": t["name"], "save_path": t["save_path"], "state": t["state"], "ratio": t["ratio"], "seeding_time": t["seeding_time"], "time_added": int(t.get("added") or time.time() - t["seeding_time"] - 3600),
                                     "completed_time": int(t.get("completed") or time.time() - t["seeding_time"]) if t.get("finished", True) else 0, "label": t.get("label", ""), "total_size": 1,
                                     "is_finished": t.get("finished", True), "private": t.get("private", False), "progress": 100.0 if t.get("finished", True) else 50.0, "files": [{"index": i, "path": f, "size": 1, "offset": 0} for i, f in enumerate(t["files"])]} for t in world.get("deluge", [])}
                elif m == "core.get_torrent_status": res = next(({"trackers": [{"url": u, "tier": 0} for u in t.get("trackers", [])]} for t in world.get("deluge", []) if t["id"] == p[0]), {})   # #24: read only, for the magnet link
                elif m == "core.remove_torrent" and world.get("_remove_fails"): return self._send({"result": None, "error": {"message": "Torrent is busy", "code": 4}, "id": r.get("id")})
                elif m == "core.remove_torrent": world.setdefault("_removed", []).append((p[0], p[1])); world["deluge"] = [t for t in world["deluge"] if t["id"] != p[0]]; res = True
                else: return self._send({"result": None, "error": {"message": f"unknown method {m}", "code": 2}, "id": r.get("id")})
                return self._send({"result": res, "error": None, "id": r.get("id")})
            if u.path == "/nzbget/jsonrpc":
                if self.headers.get("Authorization") != "Basic dGVzdDp0ZXN0": return self._send({}, 401, b"")   # test:test
                r = json.loads(raw or b"{}"); m = r.get("method")
                if m == "history": return self._send({"version": "1.1", "result": [{"NZBID": h["id"], "Name": h["name"], "Status": h.get("status", "SUCCESS/ALL"), "Category": h.get("label", ""), "FinalDir": h["dir"], "DestDir": h["dir"], "MarkStatus": "NONE", "FileSizeMB": 1, "HistoryTime": 1783706283, "Kind": "NZB"} for h in world.get("nzbget", [])]})
                if m == "listgroups": return self._send({"version": "1.1", "result": [{"NZBID": g["id"], "NZBName": g["name"], "DestDir": g["dir"], "Category": g.get("label", "")} for g in world.get("nzbget_queue", [])]})
                if m == "config": return self._send({"version": "1.1", "result": [{"Name": "MainDir", "Value": "/data"}, {"Name": "DestDir", "Value": "/data/completed"}]})
                if m == "editqueue": world.setdefault("_nz_edits", []).append(r.get("params")); return self._send({"version": "1.1", "result": True})
                return self._send({"version": "1.1", "error": {"name": "JSONRPCError", "code": -32601, "message": "Method not found"}})
            if u.path == "/rtorrent/RPC2":   # rTorrent 0.16 XML-RPC, recorded 2026-11-18: ratio in thousandths, i8 integers, files relative to d.directory
                params, m = xmlrpc.client.loads(raw); now = __import__("time").time()
                if m == "d.multicall2":
                    return self._xml([[t["id"], t["name"], t["dir"], t.get("label", ""), t.get("complete", 1), t.get("ratio", 0), t.get("private", 0), 1, 1, int(now - t["finished_ago"]) if t.get("complete", 1) else 0, 0] for t in world.get("rtorrent", [])])
                if m == "system.multicall":
                    out = []
                    for call in params[0]:
                        t = next((t for t in world.get("rtorrent", []) if t["id"] == call["params"][0]), None) if call.get("methodName") == "f.multicall" else None
                        out.append([[[f] for f in t["files"]]] if t else {"faultCode": -501, "faultString": "Could not find info-hash."})
                    return self._xml(out)
                if m in ("system.client_version", "system.listMethods"): return self._xml("0.16.25" if m == "system.client_version" else ["d.multicall2", "f.multicall", "system.multicall"])
                world.setdefault("_writes", []).append(("rTorrent", m)); return self._xml(fault=xmlrpc.client.Fault(-506, "method not defined"))
            if u.path == "/transmission/transmission/rpc":   # Transmission 4.1, recorded 2026-11-18: a 409 with the session id first
                if self.headers.get("X-Transmission-Session-Id") != "sid-test":
                    b = b"<h1>409: Conflict</h1>"; self.send_response(409); self.send_header("X-Transmission-Session-Id", "sid-test"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
                r = json.loads(raw or b"{}")
                if r.get("method") == "torrent-get":
                    return self._send({"arguments": {"torrents": [{"addedDate": int(t.get("added") or time.time() - t["seeding"] - 3600), "doneDate": int(t.get("completed") or time.time() - t["seeding"]) if t["done"] >= 1 else 0, "downloadDir": t["dir"], "error": 0, "errorString": "",
                                                                    "files": [{"begin_piece": 0, "bytesCompleted": 1, "end_piece": 1, "length": 1, "name": f} for f in t["files"]], "hashString": t["hash"], "id": t["id"], "isFinished": False,
                                                                    "isPrivate": t["private"], "labels": t.get("labels", []), "leftUntilDone": 0 if t["done"] >= 1 else 1000, "name": t["name"], "percentDone": t["done"], "secondsSeeding": t["seeding"],
                                                                    "status": t["status"], "totalSize": 1, "uploadRatio": t["ratio"]} for t in world.get("transmission", [])]}, "result": "success", "tag": r.get("tag")})
                world.setdefault("_writes", []).append(("Transmission", r.get("method"))); return self._send({"arguments": {}, "result": "method name not recognized"})
            if u.path == "/qbit/api/v2/auth/login":
                f = urllib.parse.parse_qs(raw.decode()); ok = f.get("username", [""])[0] == "test" and f.get("password", [""])[0] == "test"
                self._cookie = "SID=xyz; Path=/"; return self._send(None, 200 if ok else 403, b"Ok." if ok else b"Fails.")
            if u.path.startswith("/plex/"): world.setdefault("_writes", []).append(("Plex", u.path)); return self._send(None, 405, b"")   # Dedupearr only ever reads Plex
            if u.path == "/qbit/api/v2/torrents/delete": f = urllib.parse.parse_qs(raw.decode()); world.setdefault("_removed", []).append((f.get("hashes", [""])[0], f.get("deleteFiles", [""])[0])); return self._send(None, 200, b"")
            self._send({"error": "not found"}, 404)
    srv = ThreadingHTTPServer((host, port), H); threading.Thread(target=srv.serve_forever, daemon=True).start(); return srv

if __name__ == "__main__":   # python3 mock_clients.py <port> [fake disk root]: the demo runs this beside the app so its downloads have a client and an arr behind them
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import fake_disk
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765; root = sys.argv[2] if len(sys.argv) > 2 else ""
    if root:
        P = {k: v for k, v in fake_disk.build.__globals__.get("_last", {}).items()} if False else None
        P = fake_disk.build(root) if not os.path.exists(os.path.join(root, "media")) else fake_disk.paths(root)
        P.update(extra_files(root, fake_disk.blob)); w = world_for(P, root)
    else: w = {}
    s = start(w, port, "0.0.0.0" if root else "127.0.0.1"); print("mock clients on", s.server_address, "with" if root else "without", "a world"); threading.Event().wait()
