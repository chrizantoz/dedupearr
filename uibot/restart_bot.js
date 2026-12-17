// Dedupearr restart bot (#22, the lesson of #17: what the download clients said must survive a restart). The real app on the fake disk with the
// fake clients (uibot/restart_world.py), a real headless Chromium. The bot records what the page shows, kills the app (as a container recreate
// does), starts it again on the same config folder while the fake clients stay up, reloads, and demands the same answers without a new scan.
// Then a fix is cut short: the app dies the moment a file has moved into the holding bin, before the move is recorded (#47). After the next
// start that file must be in the holding bin with Put back, and Put back must return it. Usage: node restart_bot.js      Exit 1 on any failure.
const fs = require("fs"), os = require("os"), path = require("path"), net = require("net"), { spawn } = require("child_process");
const { chromium } = require("playwright");
const PY = process.env.PYTHON || "python3", WORLD = path.join(__dirname, "restart_world.py");
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), "dedupearr-restart-")); const procs = new Set();
const cleanup = () => { for (const p of procs) try { p.kill("SIGKILL"); } catch (e) { /* gone */ } fs.rmSync(TMP, { recursive: true, force: true }); };
process.on("exit", cleanup); for (const s of ["SIGINT", "SIGTERM"]) process.on(s, () => process.exit(1));
const results = []; const check = (name, cond, info = "") => results.push([!!cond, name, String(info).slice(0, 300)]);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const freePort = () => new Promise(r => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => r(p)); }); });
const run = (args, env = {}) => { const p = spawn(PY, [WORLD, ...args], { env: { ...process.env, PYTHONUNBUFFERED: "1", ...env }, stdio: ["ignore", "ignore", "pipe"] }); p.err = ""; p.stderr.on("data", d => { p.err = (p.err + d).slice(-2000); }); procs.add(p); p.on("exit", () => procs.delete(p)); return p; };
const kill = p => new Promise(r => { if (p.exitCode !== null || p.signalCode) return r(); p.once("exit", r); p.kill("SIGKILL"); });   // no clean stop: the worst a container recreate does
async function api(base, u, body) {
  const r = await fetch(base + u, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  return { status: r.status, json: await r.json().catch(() => ({})) };
}
async function until(what, f, ms = 90000) { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { const v = await f(); if (v) return v; } catch (e) { /* not up yet */ } await sleep(300); } throw new Error("timed out waiting for " + what); }
// everything a person can read on the page about the last scan, tab by tab
async function snapshot(page, base) {
  await page.goto(base); await page.locator("nav button[data-tab=files]").click(); await page.waitForSelector("#rows tr");
  await page.locator("#chips button[data-filter=all]").click(); await page.waitForTimeout(150);
  const files = await page.evaluate(() => { const t = s => [...document.querySelectorAll(s)].map(e => e.textContent.replace(/\s+/g, " ").trim());
    return { lead: t("#lead")[0], tiles: t("#tiles .tile"), chips: t("#chips button"), skipNow: t("#skip-now")[0], banner: t("#banner")[0],
             rows: Object.fromEntries([...document.querySelectorAll("#rows tr[id^=r-]")].map(tr => [tr.querySelector("td .path").textContent, tr.textContent.replace(/\s+/g, " ").trim()])) }; });
  await page.locator("nav button[data-tab=actions]").click(); await page.waitForSelector("#hold-rows tr");
  const actions = await page.evaluate(() => ({ lead: document.querySelector("#hold-lead").textContent, held: [...document.querySelectorAll("#hold-rows tr")].map(tr => tr.textContent.replace(/\s+/g, " ").trim()) }));
  await page.locator("nav button[data-tab=setup]").click(); await page.waitForFunction(() => !/Loading/.test(document.querySelector("#mount-lead").textContent), null, { timeout: 15000 });
  const setup = await page.evaluate(() => { const t = s => [...document.querySelectorAll(s)].map(e => e.textContent.replace(/\s+/g, " ").trim()); return { skip: t("#skip-list li"), found: t("#found-rows tr"), notes: t("#found-notes li"), conns: t("#conns .conn-head") }; });
  await page.locator("nav button[data-tab=about]").click(); await page.waitForSelector("#health li");
  const about = await page.evaluate(() => ({ health: [...document.querySelectorAll("#health li")].map(e => e.textContent.trim()), runs: document.querySelectorAll("#runs tr").length }));
  const st = (await api(base, "api/state")).json;
  return { files, actions, setup, about, lastRun: st.last_run && st.last_run.id, clients: Object.keys(st.clients || {}).sort() };
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const firstDiff = (a, b) => { if (Array.isArray(a) && Array.isArray(b)) { const i = a.findIndex((x, k) => !same(x, b[k])); return i < 0 ? `length ${a.length} vs ${b.length}` : `${JSON.stringify(a[i])} vs ${JSON.stringify(b[i])}`; }
  if (a && b && typeof a === "object") { const k = [...new Set([...Object.keys(a), ...Object.keys(b)])].find(k => !same(a[k], b[k])); return k === undefined ? "same" : `${k}: ${firstDiff(a[k], b[k])}`; } return `${JSON.stringify(a)} vs ${JSON.stringify(b)}`; };
(async () => {
  let browser;
  try {
    const mocks = run(["mocks", TMP]); const W = await until("the fake disk and clients", () => fs.existsSync(path.join(TMP, "world.json")) && JSON.parse(fs.readFileSync(path.join(TMP, "world.json"), "utf8")), 60000);
    const P = W.paths, port = String(await freePort()), base = `http://127.0.0.1:${port}/`;
    const start = (env = {}) => run(["app", TMP, port], env);
    let app = start();
    const first = await until("the first scan", async () => { const s = (await api(base, "api/state")).json; return s.last_run && s.last_run.note === "ok" && !s.scanning.on && s; });
    check("the first start scanned the fake disk and heard from the fake clients", Object.keys(first.clients).length > 0 && first.items.length > 0, Object.keys(first.clients));
    // what a person did before the restart: ignored a row, skipped a folder, and a fix moved an orphan to the holding bin
    const ign = first.items.find(i => i.needs_you && i.path !== P.look_dl && i.path !== P.bin_old && !i.skip_dir);
    const skipDir = (first.items.find(i => i.skip_dir && i.path !== P.look_dl && i.path !== P.bin_old) || {}).skip_dir;
    check("before the restart: Ignore, Skip this folder and a fix that moves the orphan all worked",
      ign && skipDir && (await api(base, "api/ignore", { path: ign.path })).status === 200 && (await api(base, "api/skip", { folder: skipDir })).status === 200 && (await api(base, "api/fix", { path: P.look_dl })).json.held_id > 0, `${ign && ign.path} | ${skipDir}`);
    browser = await chromium.launch(); const page = await browser.newPage({ viewport: { width: 1280, height: 900 } }); const jsErrors = []; page.on("pageerror", e => jsErrors.push(String(e)));
    const S1 = await snapshot(page, base);
    check("before the restart the page shows the clients on About, the held orphan, the ignored row and the skipped folder",
      S1.clients.every(n => S1.about.health.some(h => h.includes(n))) && S1.actions.held.some(h => h.includes(P.look_dl) && /Put back/.test(h)) && /ignored/.test(S1.files.rows[ign.path] || "") && S1.setup.skip.some(s => s.includes(skipDir)), JSON.stringify(S1.about.health).slice(0, 200));
    // restart 1: killed mid-session, started again on the same config folder; the fake clients stay up
    await kill(app); app = start(); await until("the app after the restart", async () => (await api(base, "api/state")).status === 200, 60000);
    const S2 = await snapshot(page, base);
    check("after the restart: no new scan (the same last scan, the same list of scans)", S2.lastRun === S1.lastRun && S2.about.runs === S1.about.runs, `${S1.lastRun} -> ${S2.lastRun}`);
    for (const [k, label] of [["files", "Files tab: the lead, tiles, filter counts and every row with its sentence and evidence"], ["actions", "Actions tab: the holding bin"], ["setup", "Setup tab: the skipped folder, what the arrs list, each client's last answer"], ["about", "About: every health line, the client list among them"]])
      check(`after the restart the page gives the same answers: ${label}`, same(S1[k], S2[k]), firstDiff(S1[k], S2[k]));
    check("after the restart About still names every client the last scan asked (#17)", same(S1.clients, S2.clients) && S2.clients.every(n => S2.about.health.some(h => h.includes(n))), firstDiff(S1.clients, S2.clients));
    // restart 2: a fix cut short. The app dies the moment the old recycle-bin file is in the holding bin, before the move is recorded as done
    await kill(app); app = start({ RESTART_WORLD_DIE_MOVING: P.bin_old }); await until("the app with the trap set", async () => (await api(base, "api/state")).status === 200, 60000);
    const cut = await api(base, "api/fix", { path: P.bin_old }).then(r => r.status, () => "connection lost");
    await until("the app to die mid-move", () => app.exitCode !== null || app.signalCode, 15000);
    check("the fix was cut short: the app died with the file in the holding bin and its move not yet recorded", cut === "connection lost" && app.signalCode === "SIGKILL" && !fs.existsSync(P.bin_old), `${cut} ${app.signalCode}`);
    app = start(); await until("the app after the cut-short fix", async () => (await api(base, "api/state")).status === 200, 60000);
    const S3 = await snapshot(page, base);
    check("after the cut-short fix and a restart: still no new scan", S3.lastRun === S1.lastRun && S3.about.runs === S1.about.runs, `${S1.lastRun} -> ${S3.lastRun}`);
    const mine = S3.actions.held.find(h => h.includes(P.bin_old));
    check("the fix in progress is not lost: the file is in the holding bin, says its move was finished afterwards, and offers Put back", mine && /finished afterwards/.test(mine) && /Put back/.test(mine), mine || JSON.stringify(S3.actions.held).slice(0, 200));
    check("the file held before is still in the holding bin", S1.actions.held.every(h => S3.actions.held.includes(h)), firstDiff(S1.actions.held, S3.actions.held));
    const want = { ...S1.files.rows }; delete want[P.bin_old];
    check("every other row comes back word for word; only the moved file left the list", same(want, S3.files.rows), firstDiff(want, S3.files.rows));
    check("About and Setup still say what the clients said, and the skipped folder", same(S1.about.health, S3.about.health) && same(S1.setup, S3.setup), firstDiff(S1.about.health, S3.about.health) + " | " + firstDiff(S1.setup, S3.setup));
    await page.locator("nav button[data-tab=actions]").click(); await page.locator("#hold-rows tr", { hasText: P.bin_old }).locator("button[data-restore]").click();
    await page.waitForFunction(() => /Put back in its old place/.test(document.querySelector("#toast").textContent), null, { timeout: 10000 }).catch(() => {});
    check("Put back, pressed on the page, returns the cut-short file to its old place", fs.existsSync(P.bin_old) && /Put back in its old place/.test(await page.textContent("#toast")), await page.textContent("#toast"));
    check("no JavaScript errors across the restarts", jsErrors.length === 0, jsErrors.join(" | "));
    await kill(app); await kill(mocks);
  } catch (e) { check("the restart world ran to the end", false, String(e).split("\n")[0] + " " + [...procs].map(p => p.err).join(" ").slice(-300)); }
  if (browser) await browser.close();
  for (const [ok, name, info] of results) console.log((ok ? "PASS " : "FAIL ") + name + (ok ? "" : "  [" + info + "]"));
  const bad = results.filter(r => !r[0]).length; console.log(`\n${bad} failure(s) of ${results.length}`); process.exit(bad ? 1 : 0);
})();
