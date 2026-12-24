import gzip, json, sqlite3
from datetime import timedelta
import httpx, pytest
from feed import crawl as C, adapters as A
from feed.dedupe import merge, same
from feed.normalize import occupations, level, places, musts, pay_from_text, skills, text

GH = {"jobs": [
 {"absolute_url": "https://boards.greenhouse.io/figma/jobs/1?gh_jid=1", "location": {"name": "San Francisco, CA • New York, NY • United States"}, "id": 1, "updated_at": "2026-12-14T11:00:08-05:00", "requisition_id": "2775", "title": "Data Analyst", "company_name": "Figma", "first_published": "2026-12-14T11:00:08-05:00",
  "content": "&lt;p&gt;You will build reports in SQL and Tableau with the finance team and you will own the roadmap for our dashboards.&lt;/p&gt;&lt;li&gt;5+ years of experience in analytics&lt;/li&gt;&lt;div&gt;&lt;span&gt;$153,000&lt;/span&gt;&lt;span&gt;&amp;mdash;&lt;/span&gt;&lt;span&gt;$296,000 USD&lt;/span&gt;&lt;/div&gt;&lt;li&gt;Candidates may submit up to 5 applications during any rolling 30-day period.&lt;/li&gt;"},
 {"absolute_url": "https://boards.greenhouse.io/figma/jobs/2", "location": {"name": "London, England"}, "id": 2, "updated_at": "2026-12-01T00:00:00Z", "requisition_id": "9", "title": "Account Executive", "content": "x"}]}
LEVER = [{"id": "aa", "text": "Registered Nurse - ICU", "hostedUrl": "https://jobs.lever.co/acme/aa", "createdAt": 1765000000000, "workplaceType": "onsite", "categories": {"location": "Seattle, WA", "commitment": "Full time", "allLocations": ["Seattle, WA"]}, "description": "<p>Care for the patients in our unit and work with the team. Active RN license and BLS.</p>", "lists": [{"text": "Needs", "content": "<li>2 years of experience</li>"}], "additional": "We cannot sponsor visas.", "salaryRange": {"min": 45, "max": 62, "currency": "USD", "interval": "per-hour-wage"}}]
ASHBY = {"jobs": [{"id": "p1", "title": "Product Engineer", "location": "North America", "secondaryLocations": [], "isListed": True, "isRemote": True, "workplaceType": "Remote", "employmentType": "FullTime", "publishedAt": "2026-12-10T00:00:00Z", "jobUrl": "https://jobs.ashbyhq.com/linear/p1", "descriptionHtml": "<p>Build the product with the team and own it. TypeScript and React.</p>", "compensation": {"summaryComponents": [{"compensationType": "Salary", "minValue": 174000, "maxValue": 245000, "currencyCode": "USD", "interval": "1 YEAR"}]}}, {"id": "p2", "title": "Hidden", "isListed": False}]}
PAGE = '<html><script type="application/ld+json">{"@context":"https://schema.org","@type":"JobPosting","title":"Data Analyst","datePosted":"2026-12-13","identifier":{"@type":"PropertyValue","value":"2775"},"hiringOrganization":{"name":"Figma"},"jobLocation":{"@type":"Place","address":{"addressLocality":"San Francisco","addressRegion":"CA","addressCountry":"US"}},"description":"Reports"}</script></html>'

def test_words():
    assert occupations("Senior Data Analyst, Clinic Operations") == ["data-analyst"]
    assert occupations("Staff Nurse (RN)")[0] == "registered-nurse"
    assert occupations("Underwater Basket Weaver") == []
    assert level("Program Manager") == "mid" and level("Engineering Manager") == "manager" and level("Sr. Accountant") == "senior"
    assert skills("SQL, Go and Power BI. Go to our site") == ["SQL", "Go", "Power BI"] and "R" not in skills("Our research team")
def test_job_types():
    for t, want in [('Account Manager', 'account-manager'), ('Customer Success Manager', 'customer-success'), ('Front Desk Receptionist', 'receptionist'), ('Nurse Recruiter', 'recruiter'), ('Sales Development Representative', 'sales-development-representative'), ('Executive Assistant to the CEO', 'executive-assistant'), ('Data Analyst, Sales', 'data-analyst')]: assert occupations(t)[0] == want, t

def test_one_language():
    from feed.crawl import one_language as f
    u = "https://careers.x.com/"; got = [p for p, _ in f([(u + "us/en/job/R-296475/Director", ""), (u + "ca/fr/job/R-296475/Directeur", ""), (u + "global/en/job/R-296475/Director", ""), (u + "fr/ing/job/F26033824A54__fr", ""), (u + "job/phoenix/advisor/33727/100127296144", ""), (u + "job/phoenix/advisor/33727/100127296145", "")])]
    assert got == [u + "us/en/job/R-296475/Director", u + "job/phoenix/advisor/33727/100127296144", u + "job/phoenix/advisor/33727/100127296145"]

def test_places():
    assert [l["c"] for l in places("San Francisco, CA • New York, NY • United States")[0]] == ["San Francisco", "New York"]
    assert places("London, England")[0][0]["co"] is None and places("Tbilisi, Georgia")[0][0]["co"] is None
    assert places("Remote - US") == ([{"c": None, "r": None, "co": "US"}], True)
def test_musts_and_pay():
    m = musts("Must have an active RN license. We are unable to sponsor visas. Up to 5 applications during any rolling 30-day period. Bachelor's degree required.")
    assert m["nospons"] and m["lic"] == ["RN license"] and m["lim"] == [5, 30] and m["deg"] == "bachelor"
    assert "deg" not in musts("Bachelor's degree required or equivalent experience")
    assert pay_from_text("$22.50 - $28 per hour")["per"] == "hour" and pay_from_text("$90K - $120K") == {"min": 90000, "max": 120000, "cur": "USD", "per": "year"} and pay_from_text("raised $5 to $10 million") is None
def test_adapters():
    g = list(A.parse_greenhouse("figma", GH)); assert g[0]["pay"]["max"] == 296000 and g[0]["must"]["yrs"] == 5 and g[0]["must"]["lim"] == [5, 30] and "<" not in g[0]["body"]
    l = list(A.parse_lever("acme", LEVER))[0]; assert l["pay"]["per"] == "hour" and l["must"]["nospons"] and l["wp"] == "onsite" and l["occ"] == ["registered-nurse"]
    a = list(A.parse_ashby("linear", ASHBY)); assert len(a) == 1 and a[0]["wp"] == "remote" and a[0]["pay"]["min"] == 174000
    assert list(A.parse_jsonld("Figma", "https://x/job/1", PAGE))[0]["req"] == "2775"

def job(**k):
    d = dict(system="greenhouse", token="acme", ext="1", title="Data Analyst", body="We need a data analyst to build weekly reports for the clinics in our network", loc="Seattle, WA", url="https://a/1", posted="2026-12-10", employer="Acme Inc"); d.update(k); from feed.normalize import finish; return dict(finish(d), employer=d["employer"])
def test_dedupe():
    site = job(system="careers_page", token="Acme", ext="z", url="https://acme.com/job/1?utm_source=x", employer="Acme", posted="2026-12-11")
    m = merge([site, job()]); assert len(m) == 1 and m[0]["system"] == "greenhouse" and m[0]["also"] == 1
    assert len(merge([job(req="A1"), job(ext="2", req="A2", url="https://a/2")])) == 2                              # two openings on one board
    assert len(merge([job(title="Senior Data Analyst"), site])) == 2                                                # level differs
    assert len(merge([job(), dict(site, employer="Other Co")])) == 2                                                # employer differs
    assert len(merge([job(loc="Toronto, Canada", req="X9"), dict(site, req="X9")])) in (1, 2)
    assert not same(job(emp="contract"), dict(site, url="https://q/2"))

def net(routes):
    def h(req):
        u = str(req.url)
        for k, v in routes.items():
            if k in u: return v(req) if callable(v) else httpx.Response(200, json=v) if not isinstance(v, (str, int)) else httpx.Response(v) if isinstance(v, int) else httpx.Response(200, text=v)
        return httpx.Response(404)
    return C.Web(httpx.Client(transport=httpx.MockTransport(h)), pause=0)
@pytest.fixture
def db(): d = sqlite3.connect(":memory:", check_same_thread=False); d.executescript(C.SCHEMA); return d
B = [dict(name="Figma", system="greenhouse", token="figma", careers=""), dict(name="Acme", system="lever", token="acme", careers=""), dict(name="Linear", system="ashby", token="linear", careers=""), dict(name="Nope", system="ashby", token="nope", careers=""), dict(name="Shut", system="lever", token="shut", careers=""),
     dict(name="Figma", system="careers_page", token="", careers="https://figma.example")]
R = {"boards/figma/": GH, "postings/acme": LEVER, "job-board/linear": ASHBY, "postings/shut": 403, "example/robots.txt": "User-agent: *\nDisallow: /private\nSitemap: https://figma.example/sitemap.xml", "example/sitemap.xml": '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://figma.example/job/1234/data-analyst</loc></url><url><loc>https://figma.example/private/job/99/secret</loc></url></urlset>', "example/job/1234": PAGE, "private": 500}
def test_whole_run(db, tmp_path):
    t = C.now(); C.crawl(db, net(R), B, t); st = C.publish(db, tmp_path, t, {"countries": ["US"]})
    man = json.loads((tmp_path / "v1/manifest.json").read_text()); assert "us/data-analyst.json.gz" in man["files"] and st["jobs"] == 3
    j = json.loads(gzip.decompress((tmp_path / "v1/us/data-analyst.json.gz").read_bytes())); assert len(j) == 1 and j[0]["also"] == 1 and j[0]["ai"] == "supported" and j[0]["sys"] == "greenhouse"
    assert all("London" not in json.dumps(json.loads(gzip.decompress((tmp_path / "v1" / f).read_bytes()))) for f in man["files"] if f.startswith("us/"))
    pb = {p["board"]: p for p in st["problems"]}; assert pb["lever:shut"]["blocked_until"] and pb["ashby:nope"]["fails"] == 1
    hits = []; C.crawl(db, net({"": lambda r: hits.append(str(r.url)) or httpx.Response(200, json=[])}), [B[4]], t); assert not hits      # a blocked host is left alone
def test_closing_and_reposts(db, tmp_path):
    t = C.now(); C.crawl(db, net(R), B[:1], t); empty = {"boards/figma/": {"jobs": GH["jobs"][1:]}}
    C.crawl(db, net(empty), B[:1], t); assert C.publish(db, tmp_path, t, {"countries": ["US"]})["jobs"] == 1       # one miss is not enough
    C.crawl(db, net(empty), B[:1], t); assert C.publish(db, tmp_path, t, {"countries": ["US"]})["jobs"] == 0
    again = {"boards/figma/": {"jobs": [dict(GH["jobs"][0], id=77, absolute_url="https://boards.greenhouse.io/figma/jobs/77")]}}
    C.crawl(db, net(again), B[:1], t); C.publish(db, tmp_path, t, {"countries": ["US"]})
    assert json.loads(gzip.decompress((tmp_path / "v1/us/data-analyst.json.gz").read_bytes()))[0]["re"] == 1
def test_sudden_drop_is_held(db):
    t = C.now(); many = {"jobs": [dict(GH["jobs"][0], id=i, absolute_url=f"https://b/{i}") for i in range(20)]}
    C.crawl(db, net({"figma": many}), B[:1], t); C.crawl(db, net({"figma": {"jobs": []}}), B[:1], t)
    assert db.execute("select count(*) from postings where missed=0 and closed_at is null").fetchone()[0] == 20 and "fell from 20" in db.execute("select note from boards").fetchone()[0]
