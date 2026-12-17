# How Dedupearr is tested

Same approach as Auditarr: bots that behave like a careful user and a careless network, a fake disk with every situation planted, and gates that stop a bad build before anyone sees it. Everything below runs on every push (`.github/workflows/ci.yml`); the whole run takes about four minutes.

| | Category | What runs | Catches |
| --- | --- | --- | --- |
| 📏 | **Code quality** | `tests/same_python.py` (CI tests on the Python the image runs, read from the `Dockerfile`), `py_compile`, `pyflakes`, `ruff` (pycodestyle, pyflakes, bugbear, simplify) | code that works on one Python and breaks on the image's, unused imports, undefined names, mutable defaults, except-pass, dead code |
| 🧪 | **Backend tests** | `tests/verdicts.py` on the fake disk (`tests/fake_disk.py`), `tests/plain_language.py`, `tests/api.py` | a wrong verdict, a sentence with a raw code or a path in it, an endpoint that changed shape |
| 🧫 | **Fake client stack** | `tests/mock_clients.py`: a Deluge, NZBGet, qBittorrent, rTorrent (XML-RPC), Transmission, SABnzbd, Sonarr, Radarr and Plex in one process, answering in the recorded real shapes (rTorrent, Transmission and SABnzbd recorded 2026-11-18 from real ones), including each arr's Download Clients page, so discovery is tested too; the fake clients record any write call, and the tests demand there is none; `tests/clients.py` proves every client-aware verdict and the seeding rule; the same stack runs inside the public demo, and `tests/sandbox_mode.py` starts the playground the way `sandbox/run.sh` does and checks every example is there | a reader that misreads a client, a verdict that guesses about seeding |
| 📺 | **Plex reader** | `tests/plex.py`: the pretend Plex in the fake stack (libraries, their folders, the paged list of files; written from Plex's documented answers, not recorded). Each Plex verdict, the day of grace (counted from when the file got there, so an old file imported today gets its day), files that keep a more specific verdict, paging, the order Plex lists libraries in, a path-mapped Plex, Plex down, a refused token, one failed or empty page (then no Plex verdict at all), music libraries skipped, and the token in no log line, address or page answer | a file called invisible from half an answer, a token that leaks, a verdict that depends on the order of an answer |
| 🙈 | **Folders the scan skips** | `tests/skip_folders.py`: Skip this folder on the fake disk with the fake stack. The scan never lists a skipped folder (a spy on the disk listing), its rows close at once and exactly those come back, a download linked into it, imported into it or sharing a torrent with it is never free, every fix refuses it by name before any lock, the container's list wins, and the write gate holds | a skip that hides a file elsewhere behind a "free" verdict, or a fix inside a folder you skipped |
| ⚙️ | **Settings and setup** | `tests/settings.py`: the container's value wins and is locked, a saved rule changes the next scan and survives a restart, bad values are refused in words, passwords never come back, a new address forgets the old password, without a sign-in only your own network may write, the demo never; the shared-mount test on one mount, two mounts and an arr importing between two folders | a page that could switch fixes on, leak a key to another address, or lose a setting on restart |
| 🔐 | **Sign-in and changes** | `tests/auth.py`: who gets past the sign-in (a cookie, the container itself, the home network, a proxy's `Remote-User`) and who may change anything. Every change must be JSON from a page at Dedupearr's own address (a text/plain post from another site, a page at another address or port, `Origin: null`, the browser saying cross-site: refused); without a sign-in only your own network may change anything, fixes, Delete all now and Put back like the settings; a reverse proxy on the same machine is never the container itself, even when it adds no header of its own | a page elsewhere that empties the holding bin through your browser, a fix through a domain nobody signed in to |
| 🎲 | **Fuzzing** | `tests/fuzz_disk.py` (random folder trees; the verdict rules are checked as invariants; every third tree skips a folder, and no file in it may be scanned, nor any download with a name in it look free), `tests/fuzz_clients.py` (the fake clients answer with wounded JSON; the scan must finish and the rules hold), `uibot/fuzz_ui.js` (hundreds of mangled API answers fed to the page) | a crash on an unexpected disk layout or a half client answer, a page that breaks on a half answer |
| 🔀 | **Folder order** | `tests/scan_order.py`: the same fake disk scanned with every folder listed A to Z, then Z to A; each file's verdict, kind, twin and evidence must match | an answer that is right on one file system and wrong on another (#33) |
| 🌪️ | **Chaos** | `tests/chaos.py`: unlistable folder, unreadable file during checksumming, missing scan root, broken symlink, empty root | a scan that dies on one bad folder, a guess instead of a careful verdict |
| 🧬 | **Mutation** | `tests/mutation_check.py`: 109 deliberate bugs planted one at a time (hardlinks ignored, waste not counted, bins never expire, a change taken from another site, Doctor Who 1963 taken for 2005, …); the suite must fail each time | a test suite that would not notice a real regression |
| ⏱️ | **Performance budget** | `tests/perf_budget.py`: judging 60,000 files under 8 s, the page's state under 4 s | a quadratic loop that only shows on a big library |
| 🤖 | **UI bot** | `uibot/ui_bot.js` in jsdom with recorded real answers (`uibot/fixtures/`): every filter, tile, search, Ignore, Scan now, Space, About; checks are data-relative | a button that does nothing, a count that does not match the data, a raw code on screen |
| 🧩 | **Edge worlds** | `uibot/edge_fixtures.py` → tidy library, empty library, 3,000 rows, app unreachable, failed scan, fixes on, a fix running, skipped folders, skipped folders set on the container; the UI bot runs on each | a page that only works on a messy library |
| 🔍 | **Bot lints** | `uibot/lint_checks.py` (no fixed counts in checks; a failed test never prints a password, key or connection; every test removes its temporary folder; no committed link leaves the repo), `uibot/lint_buttons.py` (every button is pressed by some bot) | a check that passes by accident, a button nobody tests |
| 🌐 | **Real browser** | `uibot/browser_bot.js`: Playwright Chromium, phone and desktop, screenshots, the tasks a person would try ("how much can I get back?", "which files are stored twice and why?", "stop showing this one") | layout that scrolls sideways on a phone, a flow a real person gets stuck in |
| 🚦 | **Update script** | `tests/deploy_promote.py`, `tests/deploy_rollback.py`, `tests/deploy_gate.py` run the whole of `docs/dedupearr-deploy.sh` against a fake Docker host (`tests/deploy_harness.py`): staging runs the exact image id that was pulled and production gets that same image even when `:latest` moves meanwhile; a rollback target (registry digest, else a local `:previous` tag) is recorded and `rollback` starts it; a new kind of verdict holds the release unless the staged image's own label declares it (`NEW_KINDS`), a label on another image never counts, and the files behind a new kind are named; a failing page bot holds it too; staging never gets `FIX_MODE` from the settings file | a build that goes live without being staged, an update with no way back, a correct new verdict held back or a wrong one let through |
| 🛡️ | **Image scan** | `docker build` + Trivy, CRITICAL and HIGH, fail the build | a known vulnerability in the base image |
| 📦 | **Delivery** | image pushed to GHCR only when every step above is green; tagged `latest`, the commit, and the version on a release | shipping an untested build |

## Running it yourself

```bash
python3 tests/plain_language.py && python3 tests/verdicts.py && python3 tests/api.py && python3 tests/plex.py && python3 tests/skip_folders.py
python3 tests/fuzz_disk.py 25 && python3 tests/chaos.py && python3 tests/perf_budget.py && python3 tests/mutation_check.py all
cd uibot && npm install && node ui_bot.js ../ui.html fixtures && node fuzz_ui.js ../ui.html fixtures 300
python3 lint_checks.py && python3 lint_buttons.py && python3 edge_fixtures.py && for c in tidy empty huge down errors live busy skipped skiplocked; do node ui_bot.js ../ui.html fixtures-edge/$c; done
npx playwright install chromium-headless-shell && node browser_bot.js ../ui.html fixtures          # screenshots land in uibot/screens/
node browser_bot.js ../ui.html http://your-server:3092                                            # the same personas against a running Dedupearr (reads only; ALLOW_WRITES=1 to let it press Ignore and undo it)
```

## Rules the tests enforce

- A check never hard-codes a count of three or more without a `// fixed:` reason; it derives the number from the data.
- Every sentence a person reads ends with a full stop, names no raw code and no path, and says what happens next.
- A verdict exists only when the evidence supports it: a hardlink needs a shared inode across library and download, "Stored twice" needs identical content, "Looks alike" needs content that differs.
- A second scan of an unchanged disk changes nothing.
- The scan never dies because one folder or file misbehaves; it logs the problem, judges what it can, and the About page lists the errors.

## The gate before each phase

No phase starts until the bots cover the phase before it: the fake stack answers for every new connection, the fuzzers wound every new answer, the page bot checks every new chip and filter against the data, and the browser bot has a persona for the new question a person would ask. Phase 2's gate (clients, seeding rule, "can go now") is in place. Phase 3's gate, before the first fix: the fake clients accept and record remove calls, a dry run must leave disk and clients untouched, every fix has an undo test, a fix during a scan is guarded, the nightly bot runs against production with the drift guard, and a staged soak precedes each promotion.

## Still to come (phase 3 and later)

- 🌙 Nightly UI bot against the production container, with the bot built from the same commit (Auditarr's drift guard).
- 🚦 The public demo as a nightly canary. (The staged soak before promotion is `docs/dedupearr-deploy.sh update`, see above.)
