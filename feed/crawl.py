"""python -m feed.crawl --db state.sqlite --out site   Reads every source, merges copies, publishes files."""
import argparse, csv, gzip, hashlib, json, os, re, sqlite3, time, urllib.robotparser as rp
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit
import httpx
from . import adapters as A
from .dedupe import merge, when, emp_key
from .normalize import DATA, words
UA = "WorkboundJobsFeed/1.0 (+https://github.com/%s; contact: open an issue)" % os.environ.get("GITHUB_REPOSITORY", "jobs-feed")
now = lambda: datetime.now(timezone.utc)
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
class Blocked(Exception): pass
class Gone(Exception): pass

class Web:
    """One request at a time per host, a pause between them, and it stops when a host says no."""
    def __init__(s, client=None, pause=1.0): s.c = client or httpx.Client(headers={"User-Agent": UA}, timeout=30, follow_redirects=True); s.pause = pause; s.last = {}
    def get(s, url, **kw):
        host = urlsplit(url).netloc
        for attempt in range(4):
            wait = s.last.get(host, 0) + s.pause - time.monotonic()
            if wait > 0: time.sleep(wait)
            try: r = s.c.get(url, **kw)
            except httpx.TransportError:
                if attempt == 3: raise
                time.sleep(2 ** attempt * s.pause); continue
            finally: s.last[host] = time.monotonic()
            if r.status_code == 429:
                w = r.headers.get("retry-after", "30"); w = int(w) if w.isdigit() else 30
                if w > 300: raise Blocked("asked to wait %ss" % w)
                time.sleep(w * min(1, s.pause)); continue
            if r.status_code in (401, 403) or "cf-mitigated" in r.headers: raise Blocked(str(r.status_code))
            if r.status_code in (404, 410): raise Gone(str(r.status_code))
            if r.status_code >= 500:
                if attempt == 3: raise RuntimeError("server error %s" % r.status_code)
                time.sleep(2 ** attempt * s.pause); continue
            return r
        raise RuntimeError("gave up")

def read_board(web, b):
    s, t = b["system"], b["token"]
    if s == "greenhouse": return list(A.parse_greenhouse(t, web.get(f"https://boards-api.greenhouse.io/v1/boards/{t}/jobs?content=true").json()))
    if s == "lever":
        out, skip = [], 0
        while True:
            d = web.get(f"https://api.lever.co/v0/postings/{t}?mode=json&limit=100&skip={skip}").json(); out += list(A.parse_lever(t, d)); skip += 100
            if len(d) < 100: return out
    if s == "ashby": return list(A.parse_ashby(t, web.get(f"https://api.ashbyhq.com/posting-api/job-board/{t}?includeCompensation=true").json()))
    if s == "smartrecruiters":
        items, off = [], 0
        while True:
            d = web.get(f"https://api.smartrecruiters.com/v1/companies/{t}/postings?country=us&limit=100&offset={off}").json(); items += d.get("content", []); off += 100
            if off >= min(d.get("totalFound", 0), 400): break
        full = []
        for j in items:
            try: full.append(web.get(f"https://api.smartrecruiters.com/v1/companies/{t}/postings/{j['id']}").json())
            except Gone: pass
        return list(A.parse_smartrecruiters(t, full))
    if s == "careers_page": return read_careers(web, b)
    raise ValueError(s)

LANGS = "fr de es ru ja zh pt it pl ko nl tr cs sv da fi hu ro th vi ar he el uk nb sk bg hr".split()
def one_language(pages): # big sites list every job once per language. Keep one English page for each
    out, seen = [], set()
    for u, d in pages:
        seg = [x.lower() for x in urlsplit(u).path.split("/") if x]
        if any(x.split("-")[0].split("_")[0] in LANGS and re.fullmatch(r"[a-z]{2}([-_][a-z]{2})?", x) for x in seg[:3]): continue
        m = re.search(r"/job/([A-Za-z]*-?[\dA-Fa-f][\w-]{4,})/", u + "/"); k = m.group(1).lower() if m else u
        if k in seen: continue
        seen.add(k); out.append((u, d))
    return out

def read_careers(web, b, limit=250):
    base = b["careers"]; root = "{0.scheme}://{0.netloc}".format(urlsplit(base)); robots = rp.RobotFileParser(); 
    try: robots.parse(web.get(root + "/robots.txt").text.splitlines())
    except Gone: robots.parse([])
    ok = lambda u: robots.can_fetch(UA, u); old = web.pause; web_pause = robots.crawl_delay(UA)
    maps = (robots.site_maps() or [root + "/sitemap.xml"])[:3]; pages = []; seen = set()
    while maps and len(seen) < 12:
        m = maps.pop(0)
        if m in seen or not ok(m): continue
        seen.add(m)
        try: r = web.get(m); body = gzip.decompress(r.content) if m.endswith(".gz") and r.content[:2] == b"\x1f\x8b" else r.content
        except Gone: continue
        sub, pg = A.sitemap_urls(body); maps += [x for x in sub if re.search(r"job|career|position|en[-_]?us|sitemap", x, re.I)][:10]; pages += pg
    pages.sort(key=lambda p: p[1] or "", reverse=True); pages = one_language(pages); out = []
    for u, _ in pages[:limit]:
        if not ok(u): continue
        if web_pause and web_pause > web.pause: time.sleep(web_pause - web.pause)
        try: out += list(A.parse_jsonld(b["name"], u, web.get(u).text))
        except Gone: pass
        if len(out) == 0 and pages.index((u, _)) >= 15: break       # no JobPosting data here; do not keep asking
    return out

SCHEMA = """create table if not exists postings(key text primary key, employer text, system text, token text, data text, first_seen text, last_seen text, missed int default 0, closed_at text, fp text);
create table if not exists boards(key text primary key, ok_at text, fails int default 0, blocked_until text, jobs int default 0, note text, last_try text);
create index if not exists fpi on postings(fp);"""

def employers():
    with open(DATA / "employers.csv", newline="") as f: return list(csv.DictReader(f))
def fp(p): return emp_key(p["employer"]) + "|" + " ".join(sorted(set(words(p["title"])))) + "|" + ",".join(sorted((l["c"] or l["r"] or "") for l in p["locs"]))
def bkey(b): return "%s:%s" % (b["system"], b["token"] or b["name"])

def store(db, b, ps, t):
    """Saves one complete read. Holds the update if the count collapses, because that usually means a broken source."""
    k = bkey(b); row = db.execute("select jobs, fails from boards where key=?", (k,)).fetchone(); had = row[0] if row else 0
    if had >= 10 and len(ps) < had * .4 and (row[1] or 0) < 3:
        db.execute("update boards set fails=fails+1, note=?, last_try=? where key=?", (f"count fell from {had} to {len(ps)}; kept the old list", iso(t), k)); return "held"
    seen = set()
    for p in ps:
        p["employer"] = b["name"]; key = f"{p['system']}:{p['token']}:{p['ext']}"; seen.add(key); f = fp(p)
        db.execute("insert into postings values(?,?,?,?,?,?,?,0,null,?) on conflict(key) do update set data=excluded.data,last_seen=excluded.last_seen,missed=0,closed_at=null,fp=excluded.fp", (key, b["name"], b["system"], b["token"] or b["name"], json.dumps(p), iso(t), iso(t), f))
    for key, m in db.execute("select key, missed from postings where system=? and token=? and closed_at is null", (b["system"], b["token"] or b["name"])).fetchall():
        if key not in seen: db.execute("update postings set missed=?, closed_at=? where key=?", (m + 1, iso(t) if m + 1 >= 2 else None, key))
    db.execute("insert into boards values(?,?,0,null,?,null,?) on conflict(key) do update set ok_at=excluded.ok_at,fails=0,blocked_until=null,jobs=excluded.jobs,note=null,last_try=excluded.last_try", (k, iso(t), len(ps), iso(t))); return "ok"

def crawl(db, web, bs, t, slow=False, pool=8):
    todo = []
    for b in bs:
        r = db.execute("select blocked_until, last_try from boards where key=?", (bkey(b),)).fetchone()
        if r and r[0] and r[0] > iso(t): continue
        if b["system"] in ("careers_page", "smartrecruiters") and r and r[1] and when(r[1]) > t - timedelta(hours=20): continue
        todo.append(b)
    def work(group):
        w = Web(web.c, web.pause); res = []
        for b in group:
            try: res.append((b, read_board(w, b), None))
            except Exception as e: res.append((b, None, e))
        return res
    groups = {}
    for b in todo: groups.setdefault(b["system"] if b["system"] != "careers_page" else b["careers"], []).append(b)
    with ThreadPoolExecutor(pool) as ex:
        for res in ex.map(work, groups.values()):
            for b, ps, e in res:
                if e is None: store(db, b, ps, t); continue
                note = f"{type(e).__name__}: {e}"[:160]; until = iso(t + timedelta(days=7)) if isinstance(e, Blocked) else None
                db.execute("insert into boards(key,fails,blocked_until,note,last_try) values(?,1,?,?,?) on conflict(key) do update set fails=fails+1,blocked_until=excluded.blocked_until,note=excluded.note,last_try=excluded.last_try", (bkey(b), until, note, iso(t)))
                if isinstance(e, Gone) and db.execute("select fails from boards where key=?", (bkey(b),)).fetchone()[0] >= 3:
                    db.execute("update postings set closed_at=? where system=? and token=? and closed_at is null", (iso(t), b["system"], b["token"]))
    db.commit()

def usajobs(db, web, t):
    k, m = os.environ.get("USAJOBS_KEY"), os.environ.get("USAJOBS_EMAIL")
    if not (k and m): return
    ps, page = [], 1
    while page <= 20:
        d = web.get("https://data.usajobs.gov/api/search", params={"ResultsPerPage": 500, "Page": page}, headers={"Authorization-Key": k, "User-Agent": m, "Host": "data.usajobs.gov"}).json(); got = list(A.parse_usajobs(d)); ps += got; page += 1
        if len(got) < 500: break
    by = {}
    for p in ps: by.setdefault(p["employer"], []).append(p)
    for n, x in by.items():
        for p in x: p["token"] = n
        store(db, dict(name=n, system="usajobs", token=n), x, t)
    db.commit()

AI = {"greenhouse": "supported", "ashby": "supported", "lever": "assisted"}
def compact(p, first, reposts):
    d = when(p.get("posted")); o = dict(id=f"{p['system']}:{p['token']}:{p['ext']}", t=p["title"], e=p["employer"], sys=p["system"], tok=p["token"], ext=p["ext"], url=p["url"], loc=p["locs"][:8], wp=p["wp"], lvl=p["lvl"], emp=p["emp"], occ=p["occ"],
        sk=p["skills"][:16], must=p["must"], posted=iso(d) if d else first, first=first, ai=AI.get(p["system"], "link_only") if p["lang"] == "en" else "link_only")
    if p.get("pay"): o["pay"] = p["pay"]
    if p.get("also"): o["also"] = p["also"]
    if reposts: o["re"] = reposts
    if p.get("req"): o["req"] = str(p["req"])
    if p["lang"] != "en": o["lang"] = p["lang"]
    return o

def publish(db, out, t, cfg):
    out = Path(out) / "v1"; out.mkdir(parents=True, exist_ok=True); ps = []; first = {}
    for key, data, fs in db.execute("select key,data,first_seen from postings where closed_at is null"):
        p = json.loads(data)
        if p.get("closes") and when(p["closes"]) and when(p["closes"]) < t: continue
        ps.append(p); first[f"{p['system']}:{p['token']}:{p['ext']}"] = fs
    old = {}
    for f, n in db.execute("select fp,count(*) from postings where closed_at is not null and closed_at>? group by fp", (iso(t - timedelta(days=150)),)): old[f] = n
    jobs = merge(ps); files = {}; kept = 0
    for p in jobs:
        for co in cfg["countries"]:
            here = [l for l in p["locs"] if l["co"] == co]
            if not here and not (p["wp"] == "remote" and (not p["locs"] or all(l["co"] is None and re.fullmatch(r"(?i)worldwide|global|anywhere|", l["c"] or "") for l in p["locs"]))): continue
            q = dict(p, locs=here or p["locs"]); kept += 1; c = compact(q, first[f"{p['system']}:{p['token']}:{p['ext']}"], old.get(fp(p), 0))
            for oc in p["occ"] or ["other"]: files.setdefault(f"{co.lower()}/{oc}.json.gz", []).append(c)
    man = {"at": iso(t), "files": {}, "jobs": kept}
    def put(name, obj, gz=True):
        raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode(); b = gzip.compress(raw, 9, mtime=0) if gz else raw; q = out / name; q.parent.mkdir(parents=True, exist_ok=True); q.write_bytes(b); man["files"][name] = {"h": hashlib.sha256(raw).hexdigest()[:16], "n": len(b)}
    for n, js in files.items(): js.sort(key=lambda j: j["posted"], reverse=True); put(n, js)
    put("titles.json.gz", json.loads((DATA / "titles.json").read_text())); put("extract.json.gz", json.loads((DATA / "extract.json").read_text()))
    counts = dict(db.execute("select token||'|'||system,count(*) from postings where closed_at is null group by 1").fetchall())
    put("employers.json.gz", [dict(n=e["name"], s=e["system"], t=e["token"], c=e["careers"], j=counts.get((e["token"] or e["name"]) + "|" + e["system"], 0)) for e in employers()])
    put("config.json", cfg, False)
    bad = [dict(board=k, fails=f, blocked_until=b, note=n) for k, f, b, n in db.execute("select key,fails,blocked_until,note from boards where fails>0 order by fails desc")]
    st = {"at": iso(t), "jobs": kept, "postings": len(ps), "boards_ok": db.execute("select count(*) from boards where fails=0").fetchone()[0], "problems": bad}
    put("status.json", st, False); (out / "manifest.json").write_text(json.dumps(man, separators=(",", ":"))); return st

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--db", default="state.sqlite"); ap.add_argument("--out", default="site"); ap.add_argument("--only"); ap.add_argument("--names", help="just these employers, separated by commas"); a = ap.parse_args()
    db = sqlite3.connect(a.db); db.executescript(SCHEMA); t = now(); cfg = json.loads((DATA / "config.json").read_text()); web = Web()
    bs = [b for b in employers() if (not a.only or b["system"] in a.only.split(",")) and (not a.names or b["name"] in a.names.split(","))]; before = db.execute("select count(*) from postings where closed_at is null").fetchone()[0]
    crawl(db, web, bs, t, pool=16 if a.names else 8)
    try: usajobs(db, web, t)
    except Exception as e: print("usajobs:", type(e).__name__, e)
    db.execute("update postings set data=json_set(data,'$.body','') where closed_at is not null and closed_at<?", (iso(t - timedelta(days=30)),)); db.execute("delete from postings where closed_at<?", (iso(t - timedelta(days=200)),)); db.commit(); db.execute("vacuum")
    st = publish(db, a.out, t, cfg); alarm = []
    if before and st["postings"] < before * .4: alarm.append(f"Open postings fell from {before} to {st['postings']}.")
    if st["jobs"] == 0: alarm.append("No jobs were published.")
    for p in st["problems"]:
        if p["fails"] in (4, 28): alarm.append(f"{p['board']} has failed {p['fails']} times in a row ({p['note']}).")
    Path("alarm.md").write_text("\n".join("- " + x for x in alarm)); print(json.dumps({k: v for k, v in st.items() if k != "problems"}), "problems:", len(st["problems"]))
if __name__ == "__main__": main()
