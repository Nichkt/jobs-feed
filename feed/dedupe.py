"""Merges copies of one opening. Matching happens inside one employer; the most direct copy wins."""
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit, parse_qsl, urlencode
from .normalize import words
RANK = {"greenhouse": 1, "lever": 1, "ashby": 1, "smartrecruiters": 1, "careers_page": 2, "usajobs": 3, "shared": 5}
STOP = {"the", "of", "and", "a", "for", "in", "to", "at"}
LV = {"senior": "sr", "sr": "sr", "junior": "jr", "jr": "jr", "lead": "lead", "staff": "staff", "principal": "prin", "ii": "2", "iii": "3", "iv": "4", "i": "1", "intern": "int", "internship": "int", "manager": "mgr", "director": "dir"}

def emp_key(n): return re.sub(r"\b(inc|incorporated|gmbh|ltd|limited|llc|corp|corporation|co|company|plc|kk|k k|ag|sa|group|holdings)\b", "", re.sub(r"[^a-z0-9 ]", " ", n.lower())).replace(" ", "")
def clean_url(u):
    s = urlsplit(u or ""); q = [(k, v) for k, v in parse_qsl(s.query) if not re.match(r"(utm_|gh_src|source|src|ref|lever-|trk)", k)]
    return (s.netloc.lower() + s.path.rstrip("/") + ("?" + urlencode(sorted(q)) if q else ""))
def when(v):
    if v is None: return None
    if isinstance(v, (int, float)): return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, timezone.utc)
    try: d = datetime.fromisoformat(str(v).replace("Z", "+00:00")); return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError: return None
def lvl(t): return {LV[w] for w in words(t) if w in LV}
def jac(a, b): return len(a & b) / len(a | b) if a | b else 0.0
def shingles(t):
    w = re.findall(r"\w+", (t or "").lower()); return {" ".join(w[i:i + 5]) for i in range(0, max(0, len(w) - 4))}
def countries(p): return {l["co"] for l in p["locs"] if l["co"]} or {None}
def loc_score(a, b):
    A, B = ({(l["c"] or "").lower() for l in p["locs"] if l["c"]} for p in (a, b))
    if A & B or (not A and not B): return 1.0
    if {l["r"] for l in a["locs"] if l["r"]} & {l["r"] for l in b["locs"] if l["r"]}: return .7
    return .3 if "remote" in (a["wp"], b["wp"]) else 0.0

def score(a, b):
    da, db = when(a.get("posted")), when(b.get("posted")); days = abs((da - db).days) if da and db else 20
    A, B = (set(words(p["title"])) - STOP for p in (a, b))
    return .35 * jac(A, B) + .30 * jac(a.setdefault("_sh", shingles(a["body"])), b.setdefault("_sh", shingles(b["body"]))) + .25 * loc_score(a, b) + .10 * (1 if days <= 3 else max(0, 1 - (days - 3) / 42))

def same(a, b):
    ra, rb = (re.sub(r"[^a-z0-9]", "", str(p.get("req") or "").lower()) for p in (a, b))
    both_remote = a["wp"] == b["wp"] == "remote"
    if a["system"] == b["system"] and a["token"] == b["token"] and ra != rb and (ra or rb): return False
    if not (countries(a) & countries(b)) and None not in countries(a) | countries(b) and not (both_remote and ra and ra == rb): return False
    if clean_url(a["url"]) == clean_url(b["url"]): return True
    if a["system"] == b["system"] and a["token"] == b["token"]: return False          # one board, two ids: two openings
    if ra and ra == rb and len(ra) >= 3: return True
    if lvl(a["title"]) != lvl(b["title"]) or ("contract" in (a["emp"], b["emp"]) and a["emp"] != b["emp"]): return False
    return score(a, b) >= .85

def merge(postings):
    """-> list of jobs: the winning posting plus 'also' (how many other copies)."""
    groups = {}
    for p in postings: groups.setdefault(emp_key(p["employer"]), []).append(p)
    out = []
    for ps in groups.values():
        ps.sort(key=lambda p: RANK.get(p["system"], 9)); jobs = []; index = {}
        for p in ps:
            hit = index.get(clean_url(p["url"]))
            if hit is None:
                for j in jobs:
                    if (j["system"], j["token"]) != (p["system"], p["token"]) and same(j, p): hit = j; break
            if hit is None: p["also"] = 0; jobs.append(p); index[clean_url(p["url"])] = p
            else:
                hit["also"] += 1
                for k in ("pay",):
                    if not hit.get(k) and p.get(k): hit[k] = p[k]
        out += jobs
    return out
