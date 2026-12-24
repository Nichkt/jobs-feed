"""Turns raw postings into one common shape. The same data files drive the phone app."""
import html, json, re
from pathlib import Path
DATA = Path(__file__).parent.parent / "data"
TITLES = json.loads((DATA / "titles.json").read_text())
EX = json.loads((DATA / "extract.json").read_text())
_SK = [(s[0], re.compile(r"(?<![\w+#.])(" + "|".join(re.escape(a) for a in s[1:]) + r")(?![\w+#])", re.I if len(s[0]) > 2 else 0)) for s in EX["skills"]]
# one and two letter names (Go, R) only count with their exact capitals or a longer alias
_SK = [(n, re.compile(rx.pattern.replace("(" + re.escape(n.lower()), "(" + re.escape(n)), 0) if len(n) <= 2 else rx) for n, rx in _SK]
STATES = dict(zip("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split(),
  "Alabama,Alaska,Arizona,Arkansas,California,Colorado,Connecticut,Delaware,Florida,Georgia,Hawaii,Idaho,Illinois,Indiana,Iowa,Kansas,Kentucky,Louisiana,Maine,Maryland,Massachusetts,Michigan,Minnesota,Mississippi,Missouri,Montana,Nebraska,Nevada,New Hampshire,New Jersey,New Mexico,New York,North Carolina,North Dakota,Ohio,Oklahoma,Oregon,Pennsylvania,Rhode Island,South Carolina,South Dakota,Tennessee,Texas,Utah,Vermont,Virginia,Washington,West Virginia,Wisconsin,Wyoming,District of Columbia".split(",")))
BYNAME = {v.lower(): k for k, v in STATES.items()}
US = re.compile(r"\b(united states|usa|u\.s\.a?\.?|us|north america|americas)\b", re.I)
BIG = {"san francisco": "CA", "new york": "NY", "new york city": "NY", "nyc": "NY", "seattle": "WA", "los angeles": "CA", "chicago": "IL", "boston": "MA", "austin": "TX", "denver": "CO", "atlanta": "GA", "miami": "FL", "washington dc": "DC", "washington, d.c.": "DC", "bay area": "CA", "palo alto": "CA", "mountain view": "CA", "san jose": "CA", "dallas": "TX", "houston": "TX", "philadelphia": "PA", "san diego": "CA", "phoenix": "AZ"}

def text(h):
    h = html.unescape(html.unescape(h or ""))
    h = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", h, flags=re.I)
    return re.sub(r"[ \t\xa0]+", " ", re.sub(r"\n\s*\n+", "\n", re.sub(r"<[^>]+>", "", h))).strip()

def words(t):
    t = re.sub(r"\((m/f/d|f/m/d|m/w/d|h/f|all genders)[^)]*\)", " ", t.lower())
    t = re.sub(r"\([^)]*\)|\b[a-z]*\d{4,}\b", " ", t)
    return re.findall(r"[a-z0-9+#&]+", t)

LEVEL_WORDS = {"senior", "sr", "junior", "jr", "lead", "staff", "principal", "ii", "iii", "iv", "i", "intern", "associate", "entry", "level", "head", "of"}
def _has(small, big): return any(big[i:i + len(small)] == small for i in range(len(big) - len(small) + 1))

TECH_END = {"engineer", "engineering", "developer", "architect", "scientist", "programmer", "administrator"}
_TW = [(o["id"], aw, [x for x in aw if x not in LEVEL_WORDS]) for o in TITLES for aw in (words(a) for a in [o["name"]] + o["alts"]) if aw]
def _hits(t):
    """The job types named in one stretch of a title. One-word names count for less in the middle of a phrase: a nurse recruiter is a recruiter."""
    w = words(t); core = [x for x in w if x not in LEVEL_WORDS]; ends = {tuple(core)}; best = []
    for part in re.split(r"[/&]|\band\b|\bor\b", t, flags=re.I): p = [x for x in words(part) if x not in LEVEL_WORDS]; ends.add(tuple(p[-1:]))
    for i, aw, ac in _TW:
        if core == aw or w == aw or (len(ac) > 1 and core == ac): best.append((100 + len(aw), i))
        elif len(aw) > 1 and _has(aw, w): best.append((50 + len(aw) * 5, i))
        elif len(aw) == 1 and aw[0] in w and (len(aw[0]) > 3 or len(w) <= 3):
            if tuple(aw) in ends: best.append((55, i))
            elif not core or core[-1] not in TECH_END: best.append((44, i))
    return best
def occupations(title):
    head = re.split(r"\s[-–—|]\s|[,:–—|(]", title)[0]; best = _hits(head) or _hits(title)   # what comes before a comma or dash names the job; the rest is usually the team
    best.sort(key=lambda b: -b[0]); out = []
    for s, i in best:
        if i not in out and s >= best[0][0] - 10: out.append(i)
    return out[:2]

def level(title):
    for n, rx in EX["levels"]:
        if re.search(rx, title, re.I): return n
    return "mid"

_AL = [[a.lower() for a in s[1:]] + [s[0].lower()] for s in EX["skills"]]
def skills(body):
    low = body.lower()                                             # a plain text check first: it skips almost every pattern
    return [n for (n, rx), al in zip(_SK, _AL) if any(a in low for a in al) and rx.search(body)]

def musts(body):
    m = {}; low = body.lower()
    if re.search(EX["no_sponsor"], low): m["nospons"] = 1
    if re.search(EX["citizen"], low): m["cit"] = 1
    lic = [n for n, rx in EX["licenses"] if re.search(rx, low)]
    if lic: m["lic"] = lic
    for n, rx in EX["degree"]:
        if re.search(rx, low):
            if not re.search(r"(or )?equivalent (practical |work |professional )?experience", low): m["deg"] = n
            break
    y = [int(a) for a in re.findall(EX["years"], low) if int(a) <= 20]
    if y: m["yrs"] = min(y)
    l = re.search(EX["app_limit"], low)
    if l: m["lim"] = [int(l[1]), int(l[2])]
    return m

def pay_from_text(body):
    for a, ka, b, kb, tail in re.findall(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s*(k\b)?\s*(?:-|–|—|to|and)+\s*\$?\s?(\d[\d,]*(?:\.\d+)?)\s*(k\b)?([^\n]{0,30})", body, re.I):
        lo, hi = float(a.replace(",", "")), float(b.replace(",", ""))
        if kb: lo, hi = lo * (1000 if ka or lo < 1000 else 1), hi * 1000
        if re.match(r"\s*(million|billion|m\b|b\b)", tail, re.I): continue
        per = "hour" if re.search(r"hour|/hr|hourly", tail, re.I) or hi < 200 else "year"
        if (per == "hour" and 7 <= lo <= hi <= 300) or (per == "year" and 15000 <= lo <= hi <= 2000000):
            return {"min": lo, "max": hi, "cur": "USD", "per": per}

def places(raw):
    """'San Francisco, CA • New York, NY • United States' -> list of {c, r, co}"""
    out = []; remote = bool(re.search(r"\bremote\b|\banywhere\b", raw or "", re.I))
    for part in re.split(r"\s*(?:[•;|/\n]| or | and )\s*", raw or ""):
        p = re.sub(r"\(?\b(remote|hybrid|on-?site|office|hq)\b\)?\s*(-|–|,|in)?", "", part, flags=re.I).strip(" ,-–()")
        if not p: continue
        bits = [b.strip() for b in p.split(",") if b.strip()]; st = None; us = bool(US.search(p) and not re.search(r"south america", p, re.I))
        for b in bits[1:] or bits:
            k = b.upper().replace(".", "")
            if k in STATES and (len(bits) > 1): st = k
            elif b.lower() in BYNAME and not (len(bits) == 1 and b.lower() in ("georgia",)): st = BYNAME[b.lower()]
        if not st and bits[0].lower() in BIG and len(bits) == 1: st = BIG[bits[0].lower()]
        if st == "GA" and bits[0].lower() in ("tbilisi", "batumi"): st = None
        if st or us:
            city = bits[0] if st and bits[0].lower() not in BYNAME and bits[0].upper() != st else ("New York" if st == "NY" and bits[0].lower() == "new york" else None)
            if city and US.fullmatch(city): city = None
            if city and len(city) > 3 and city.isupper(): city = city.title()          # RENTON, WA
            rec = {"c": city, "r": st, "co": "US"}
        else: rec = {"c": bits[0], "r": None, "co": None}
        if rec not in out: out.append(rec)
    if any(x["c"] for x in out if x["co"] == "US"): out = [x for x in out if x["c"] or x["co"] != "US" or x["r"]]
    return out, remote

def looks_english(t):
    w = re.findall(r"[a-z]+", t.lower())[:400]
    return not w or sum(x in {"the", "and", "to", "of", "with", "you", "for", "our", "a", "in"} for x in w) / len(w) > .12

def finish(p):
    """p: system, token, ext, title, body, loc, url, posted + optional pay, workplace, emp, req, employer"""
    body = text(p.pop("body", "")); locs, rem = places(p.get("loc", "")); wp = p.get("workplace")
    if not wp:
        s = (p.get("loc") or "") + " " + p["title"]
        wp = "remote" if rem else "hybrid" if re.search(r"\bhybrid\b", s + " " + body[:3000], re.I) else "onsite"
    p.update(body=body, locs=locs, wp=wp, occ=occupations(p["title"]), lvl=level(p["title"]), skills=skills(body), must=musts(body),
             pay=p.get("pay") or pay_from_text(body), lang="en" if looks_english(body) else "other", emp=p.get("emp") or ("internship" if level(p["title"]) == "intern" else "full time"))
    return p
