"""Visits every company in data/fortune1000.csv: home page, careers page, job search page, and notes which hiring system it links to.
python tools/find_boards.py found.jsonl [more.json or -] [startups.csv]     more.json: {company: [more addresses to try]}. Reads robots.txt first, sends its own name, and stops at a site that refuses. Run again to pick up where it left off."""
import asyncio, csv, html, json, re, sys, time, urllib.robotparser as rp
from pathlib import Path
from urllib.parse import urljoin, urlsplit
import httpx
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); from feed.crawl import UA
W = r"[A-Za-z0-9][\w.-]*"
FIND = [("workday", r"https?://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:wday/cxs/[\w-]+/)?(?:[a-z]{2}-[A-Za-z]{2}/)?([\w-]+)"), ("workday", r"https?://()(wd\d+)\.myworkdaysite\.com/(?:[a-z]{2}-[A-Z]{2}/)?recruiting/([\w-]+/[\w-]+)"),
    ("greenhouse", r"(?:boards|job-boards|boards-api)(?:\.eu)?\.greenhouse\.io/(?:v1/boards/)?(?:embed/job_board(?:/js)?\?for=)?([\w-]+)"), ("lever", r"jobs\.(?:eu\.)?lever\.co/([\w.-]+)"), ("ashby", r"jobs\.ashbyhq\.com/([\w.%-]+)"),
    ("smartrecruiters", r"(?:careers|jobs)\.smartrecruiters\.com/([\w-]+)"), ("oracle", r"https?://([\w-]+(?:\.fa)?(?:\.[\w-]+)?\.oraclecloud\.com)/hcmUI/CandidateExperience(?:/[\w-]+/sites/([\w-]+))?"), ("icims", r"https?://([\w-]+)\.icims\.com"),
    ("successfactors", r"https?://(career\d*\.(?:successfactors|sapsf)\.(?:com|eu))/(?:careers?|sfcareer/\w+)\?(?:[^\"'\s]*?)company=(\w+)"), ("jobs2web", r"(rmkcdn|jobs2web|/services/rss/job|/platform/js/j2w)"), ("phenom", r"(phenompeople\.com|phenom-feeds|phApp\.)"), ("eightfold", r"https?://([\w-]+)\.eightfold\.ai"),
    ("ukg", r"(https?://recruiting\d?\.ultipro\.(?:com|ca)/\w+/JobBoard/[\w-]+)"), ("adp", r"(https?://(?:workforcenow|recruiting|myjobs|jobs)\.adp\.com/[^\"'\s<>]+)"), ("paylocity", r"recruiting\.paylocity\.com/[Rr]ecruiting/[Jj]obs/All/([\w-]+)"), ("jobvite", r"(?:jobs|careers)\.jobvite\.com/(?:careers/)?([\w-]+)"),
    ("taleo", r"https?://([\w-]+\.taleo\.net/careersection/[\w-]+)"), ("dayforce", r"(?:jobs|www|us\d+)\.dayforcehcm\.com/(?:[a-z]{2}-[A-Z]{2}/)?(?:CandidatePortal/[\w-]+/)?([\w-]+(?:/[\w-]+)?)"), ("avature", r"https?://([\w-]+)\.avature\.net"), ("brassring", r"(https?://[\w.-]*brassring\.com/[^\"'\s<>]+)"),
    ("workable", r"apply\.workable\.com/([\w-]+)"), ("paycom", r"(https?://www\.paycomonline\.net/[^\"'\s<>]+)"), ("bamboohr", r"https?://([\w-]+)\.bamboohr\.com"), ("rippling", r"ats\.rippling\.com/([\w-]+)"), ("cornerstone", r"https?://([\w-]+)\.csod\.com"), ("radancy", r"(tbcdn\.talentbrew\.com|radancy\.net|services\.tmpwebeng)"), ("jibe", r"(app\.jibecdn\.com|jibeapply\.com)"), ("clinch", r"(clinchtalent\.com)"), ("happydance", r"(happydance)"), ("symphony", r"(symphonytalent|smashfly)"), ("attrax", r"(attraxcdn|attrax\.co)")]
FIND = [(s, re.compile(r)) for s, r in FIND]
NOT = {"workday": {"wday"}, "greenhouse": {"embed", "v1", "js"}, "icims": {"www", "cdn", "media", "login", "api", "cdn31", "cdn01"}, "eightfold": {"www", "static", "app"}, "avature": {"www"}, "smartrecruiters": {"job-widget", "static", "sr-jobs"}, "bamboohr": {"www"}, "cornerstone": {"www"}, "ashby": {"api"}, "jobvite": {"__assets__", "support"}}
CAREER = re.compile(r"career|\bjobs?\b|join[-_ ]?(us|our)|work[-_ ]?(with|for|at)|employment|vacanc|hiring|talent", re.I); SEARCH = re.compile(r"(search|view|see|find|browse|explore|all|open|current|apply)[^<]{0,25}(job|career|position|opening|opportunit|role)|job[-_ ]?(search|opening|opportunit)|openings|search-results", re.I)
BAD = re.compile(r"\.(pdf|jpg|png|svg|css|js|zip|docx?)($|\?)|^(mailto|tel|javascript)|facebook|linkedin|twitter|instagram|youtube|glassdoor|indeed\.com|/news|/press|/blog|privacy", re.I)

def scan(t):
    t = html.unescape(t).replace("\\/", "/").replace("%2F", "/").replace("%3A", ":"); out = []
    for s, r in FIND:
        for m in r.finditer(t):
            g = "|".join(x or "" for x in m.groups()).strip("|. ")
            if m.group(1).lower() in NOT.get(s, ()) or [s, g] in out: continue
            out.append([s, g])
            if len(out) > 60: return out
    return out

class Site:
    def __init__(s, c): s.c = c; s.robots = {}; s.last = {}
    async def ok(s, u):
        root = "{0.scheme}://{0.netloc}".format(urlsplit(u))
        if root not in s.robots:
            r = rp.RobotFileParser()
            try:
                x = await s.c.get(root + "/robots.txt")
                if x.status_code in (401, 403, 429): r = None
                else: r.parse(x.text.splitlines() if x.status_code == 200 and "<html" not in x.text[:500].lower() else [])
            except Exception: r.parse([])
            s.robots[root] = r
        r = s.robots[root]; return "refused" if r is None else "ok" if r.can_fetch(UA, u) else "robots"
    async def get(s, u):
        k = await s.ok(u)
        if k != "ok": return k, None
        try: r = await s.c.get(u)
        except httpx.HTTPError as e: return "down", None
        if r.status_code in (401, 403, 429) or "cf-mitigated" in r.headers: return "refused", None
        return ("ok", r) if r.status_code == 200 else (str(r.status_code), None)

async def company(c, x, budget=9, more=()):
    s = Site(c); d = x["site"]; seen = set(); sys_ = []; notes = []; page = ""; pages = []
    todo = [(5, "https://www." + d), (4, f"https://careers.{d}"), (4, f"https://jobs.{d}"), (6, f"https://www.{d}/careers")]
    if more: todo = [(-1, u) for u in more]; budget = len(more) + 7; brand = re.sub(r"[^a-z0-9]", "", re.split(r"[ .,&'’-]", x["name"].lower())[0])
    while todo and budget:
        todo.sort(); p, u = todo.pop(0); u = u.split("#")[0]
        if u.rstrip("/") in seen: continue
        seen.add(u.rstrip("/")); budget -= 1; k, r = await s.get(u); notes.append(f"{k} {u}"[:160])
        if not r: continue
        t = r.text[:3_000_000]; final = str(r.url); seen.add(final.rstrip("/")); own = d.split(".")[0] in urlsplit(final).netloc or p < 5
        if not own or (more and brand not in re.sub(r"[^a-z0-9]", "", t[:400000].lower())): continue   # a guessed address has to name the company
        for f in scan(t + " " + final):
            if f not in [y[:2] for y in sys_]: sys_.append(f + [final])
        if CAREER.search(final): pages.append(final); page = page or final
        for m in re.finditer(r"<a\b[^>]*?href\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", t, re.S | re.I):
            h, w = html.unescape(m.group(1)).strip(), re.sub(r"<[^>]+>|\s+", " ", m.group(2))[:120]
            if BAD.search(h) or not (CAREER.search(h) or CAREER.search(w) or SEARCH.search(w)): continue
            n = urljoin(final, h)
            if n.startswith("http") and n.split("#")[0].rstrip("/") not in seen: todo.append((0 if SEARCH.search(w) or SEARCH.search(h) else 1 if CAREER.search(final) else 2, n))
        todo = sorted(set(todo))[:40]
        if any(y[0] not in ("radancy", "phenom", "jobs2web", "jibe", "clinch", "happydance", "symphony", "attrax") for y in sys_) and len(seen) >= (6 if not more else len(more)): break
    return dict(x, systems=sys_, page=page, pages=pages[:6], notes=notes)

async def main(out, more=None, names="fortune1000.csv", minutes=9):
    more = json.loads(Path(more).read_text()) if more and more != "-" else {}; out = Path(out); done = {json.loads(l)["name"] for l in out.read_text(encoding="utf8").splitlines()} if out.exists() else set()
    rows = [r for r in csv.DictReader(open(Path(__file__).resolve().parents[1] / "data" / names, encoding="utf8")) if r["name"] not in done and (not more or r["name"] in more)]; q = asyncio.Queue(); [q.put_nowait(r) for r in rows]; n = 0; end = time.time() + minutes * 60
    async with httpx.AsyncClient(headers={"User-Agent": UA, "Accept": "text/html,*/*"}, timeout=httpx.Timeout(12, pool=60), follow_redirects=True, limits=httpx.Limits(max_connections=120)) as c:
        with open(out, "a", encoding="utf8") as f:
            async def work():
                nonlocal n
                while not q.empty() and time.time() < end:
                    x = q.get_nowait()
                    try: r = await asyncio.wait_for(company(c, x, more=more.get(x["name"], ())), 150)
                    except Exception as e: r = dict(x, systems=[], page="", pages=[], notes=[type(e).__name__])
                    f.write(json.dumps(r, ensure_ascii=False) + "\n"); f.flush(); n += 1
            await asyncio.gather(*[work() for _ in range(70 if more else 50)])
    print(n, "done,", q.qsize(), "left")
if __name__ == "__main__": asyncio.run(main(*sys.argv[1:4]))
