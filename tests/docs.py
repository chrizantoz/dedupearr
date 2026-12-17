"""The docs say what the code does: the phase, the Unraid template, the safety claims and the links.
- README's "Phase N of 4" and docs/RELEASING.md's example version follow PHASE in dedupearr.py (About shows it).
- docs/unraid-template.xml is valid XML; every variable in it is one the app reads; every setting the app reads is in it;
  a default written there is the app's own default.
- No doc or page says that nothing can change a file (true in phase 1, not since the fixes arrived).
- Every relative link in the Markdown docs and the landing page names a file that exists, and every #anchor a heading in it.
Run: python tests/docs.py   Exit 1 on failure."""
import os, re, sys, tempfile, atexit, shutil, subprocess
import xml.etree.ElementTree as ET
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
os.environ.update(CONFIG_DIR=tempfile.mkdtemp(prefix="dedupearr-docs-"), SCAN_ROOTS="/nonexistent")
atexit.register(shutil.rmtree, os.environ["CONFIG_DIR"], ignore_errors=True)   # removed when the test ends (#36)
import dedupearr as d  # noqa: E402
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f: return f.read()

# --- the phase ---------------------------------------------------------------------------------------------------
readme = read("README.md")
said = re.findall(r"Phase (\d) of 4", readme)
check("README says which phase it is in, once", len(said) == 1, said)
check("README's phase is PHASE in dedupearr.py (the About tab shows it)", said and int(said[0]) == d.PHASE, f"README {said}, PHASE {d.PHASE}")
rel = read("docs/RELEASING.md")
ex = re.findall(r"scripts/release\.sh v(\d+)\.(\d+)\.(\d+)", rel)
check("docs/RELEASING.md's example version is in this phase (phase N ships as v0.N.x)", ex and all(m == "0" and int(n) == d.PHASE for m, n, _ in ex), ex)
c_ = d.db(); check("the About answer carries the phase", d.about(c_).get("phase") == d.PHASE); c_.close()

# --- the Unraid template -----------------------------------------------------------------------------------------
src = read("dedupearr.py")
READ = {}   # every environment variable the code reads -> its default as written in the code (None: worked out, or empty)
for pat in (r'_env\("([A-Z][A-Z0-9_]+)"(?:\s*,\s*"([^"]*)")?', r'os\.environ\.get\("([A-Z][A-Z0-9_]+)"(?:\s*,\s*"([^"]*)")?',
            r'_list\("([A-Z][A-Z0-9_]+)"(?:\s*,\s*"([^"]*)")?', r'_envset\("([A-Z][A-Z0-9_]+)"()'):
    for m in re.finditer(pat, src): READ.setdefault(m.group(1), m.group(2) or None)
for app in d.ARRS: READ.setdefault(app.upper() + "_URL", None); READ.setdefault(app.upper() + "_APIKEY", None)   # read by name through ARRS
for names in d.CONN_GROUPS.values():
    for n in names: READ.setdefault(n, None)   # the Setup tab's connections, each also a container setting
NOT_FOR_USERS = {"CONFIG_DIR", "PORT", "APP_VERSION", "APP_REVISION", "SANDBOX", "SANDBOX_RATE"}   # the image, the port mapping and the public demo set these
CONTAINER_ONLY = {"TZ"}   # the container's own, not read by the app
try: tree = ET.parse(os.path.join(ROOT, "docs/unraid-template.xml")); ok = True
except ET.ParseError as e: tree, ok = None, e
check("the Unraid template is valid XML", ok is True, ok)
if tree is not None:
    root = tree.getroot()
    var = {c.get("Target"): c for c in root.iter("Config") if c.get("Type") == "Variable"}
    check("the template's variables are each listed once", len(var) == len([c for c in root.iter("Config") if c.get("Type") == "Variable"]))
    unknown = sorted(set(var) - set(READ) - CONTAINER_ONLY)
    check("every variable in the template is one the app reads", not unknown, unknown)
    missing = sorted(set(READ) - NOT_FOR_USERS - set(var))
    check("every setting the app reads is in the template", not missing, missing)
    wrong = sorted(f"{k}: template {c.get('Default')!r}, code {READ[k]!r}" for k, c in var.items() if k in READ and c.get("Default") and READ[k] is not None and c.get("Default") != READ[k])
    check("a default written in the template is the app's own default", not wrong, wrong)
    drift = sorted(k for k, c in var.items() if c.get("Default") and (c.text or "") != c.get("Default"))
    check("each template variable starts at its default", not drift, drift)
    ports = [c for c in root.iter("Config") if c.get("Type") == "Port"]
    check("the template maps the app's port", any(c.get("Target") == str(d.HTTP_PORT) for c in ports), [c.get("Target") for c in ports])
    data = next((c for c in root.iter("Config") if c.get("Type") == "Path" and c.get("Target") == "/data"), None)
    check("the template's data path says fixes need it writable", data is not None and "FIX_MODE=on" in (data.get("Description") or ""))
    sup = (root.findtext("Support") or "").strip()
    check("the template's support link is Dedupearr's own", "dedupearr" in sup.lower(), sup)
    tz = next((c for c in root.iter("Config") if c.get("Target") == "TZ"), None)
    check("the template's time zone is a neutral example", tz is not None and tz.get("Default") == "America/New_York", tz.get("Default") if tz is not None else None)

# --- safety claims -----------------------------------------------------------------------------------------------
DOCS = ["README.md", "FEATURES.md", "CONTRIBUTING.md", "SECURITY.md"] + sorted("docs/" + f for f in os.listdir(os.path.join(ROOT, "docs")) if f.endswith(".md"))
with tempfile.TemporaryDirectory() as site:
    subprocess.run([sys.executable, os.path.join(ROOT, "uibot", "make_site.py"), site], check=True, capture_output=True)
    with open(os.path.join(site, "index.html"), encoding="utf-8") as f: landing = f.read()
pages = {p: read(p) for p in DOCS}; pages["landing page"] = landing; pages["docs/unraid-template.xml"] = read("docs/unraid-template.xml"); pages["ui.html"] = read("ui.html")
for svg in ("docs/how-it-works.svg", "docs/how-it-works-dark.svg"): pages[svg] = read(svg)   # the picture on the README and the landing page
STALE = re.compile(r"no (code )?path that (moves|changes|links|deletes)|changes nothing at all|phase 1 is read-only|has no fix buttons|is read-only: it looks|nothing is connected in phase 1|phase 2 asks|until phase 3|when (fixes|phase 3) arrives?", re.I)
for name, text in pages.items():
    hits = sorted({m.group(0) for m in STALE.finditer(text)})
    check(f"{name}: no claim that nothing can change a file, and no promise of a phase that has arrived", not hits, hits)

# --- links -------------------------------------------------------------------------------------------------------
def slug(h): return re.sub(r"[^\w\- ]", "", re.sub(r"<[^>]+>|`|\*\*?", "", h).strip().lower()).replace(" ", "-")
def anchors(rel_path):
    with open(os.path.join(ROOT, rel_path), encoding="utf-8") as f: text = f.read()
    out, seen = set(), {}
    for h in re.findall(r"^#{1,6} +(.+?)\s*$", re.sub(r"```.*?```", "", text, flags=re.S), re.M):
        s = slug(h); n = seen.get(s, 0); seen[s] = n + 1; out.add(s if n == 0 else f"{s}-{n}")
    return out
REPO = "https://github.com/chrizantoz/dedupearr/blob/main/"
bad = []
for p in DOCS:
    text = re.sub(r"```.*?```", "", pages[p], flags=re.S)
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if target.startswith(REPO): target, base = target[len(REPO):], ""
        elif re.match(r"[a-z]+:", target): continue
        else: base = os.path.dirname(p)
        path, _, frag = target.partition("#")
        full = os.path.normpath(os.path.join(base, path)) if path else p
        if not os.path.exists(os.path.join(ROOT, full)): bad.append(f"{p}: {target}"); continue
        if frag and full.endswith(".md") and frag.lower() not in anchors(full): bad.append(f"{p}: {target} (no such heading)")
for target in re.findall(r'href="' + re.escape(REPO) + r'([^"#]+)', landing):
    if not os.path.exists(os.path.join(ROOT, target)): bad.append(f"landing page: {target}")
check("every relative link in the docs and the landing page names a file and heading that exist", not bad, bad)

n_bad = results.count(False); print(f"\n{len(results) - n_bad} passed, {n_bad} failed"); sys.exit(1 if n_bad else 0)
