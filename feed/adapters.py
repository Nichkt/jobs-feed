"""One adapter per source. parse_* functions take already downloaded data, so tests never touch the network."""
import json, re, xml.etree.ElementTree as ET
from .normalize import finish, text

def parse_greenhouse(tok, d):
    for j in d.get("jobs", []):
        yield finish(dict(system="greenhouse", token=tok, ext=str(j["id"]), title=j["title"].strip(), body=j.get("content"), loc=(j.get("location") or {}).get("name", ""),
            url=j["absolute_url"], posted=j.get("first_published") or j.get("updated_at"), req=j.get("requisition_id"), employer=j.get("company_name"), closes=j.get("application_deadline")))

def parse_lever(tok, d):
    for j in d:
        c = j.get("categories") or {}; s = j.get("salaryRange") or {}; per = s.get("interval", "")
        pay = {"min": s["min"], "max": s["max"], "cur": s.get("currency", "USD"), "per": "hour" if "hour" in per else "year"} if s.get("min") else None
        body = "\n".join([j.get("description") or ""] + [f"<p>{l.get('text','')}</p>{l.get('content','')}" for l in j.get("lists", [])] + [j.get("additional") or ""])
        yield finish(dict(system="lever", token=tok, ext=j["id"], title=j["text"].strip(), body=body, loc=" • ".join(c.get("allLocations") or [c.get("location") or ""]), url=j["hostedUrl"], posted=j.get("createdAt"),
            workplace={"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "on-site": "onsite"}.get((j.get("workplaceType") or "").lower()), emp=(c.get("commitment") or "").lower() or None, pay=pay))

def parse_ashby(tok, d):
    for j in d.get("jobs", []):
        if j.get("isListed") is False: continue
        pay = None
        for c in ((j.get("compensation") or {}).get("summaryComponents") or []):
            if c.get("compensationType") == "Salary" and c.get("minValue"):
                pay = {"min": c["minValue"], "max": c.get("maxValue") or c["minValue"], "cur": c.get("currencyCode", "USD"), "per": "hour" if "HOUR" in (c.get("interval") or "") else "year"}; break
        loc = " • ".join([j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []])
        yield finish(dict(system="ashby", token=tok, ext=j["id"], title=j["title"].strip(), body=j.get("descriptionHtml") or j.get("descriptionPlain"), loc=loc, url=j["jobUrl"], posted=j.get("publishedAt"),
            workplace="remote" if j.get("isRemote") and j.get("workplaceType") != "Hybrid" else {"Hybrid": "hybrid", "OnSite": "onsite", "Remote": "remote"}.get(j.get("workplaceType")), emp={"FullTime": "full time", "PartTime": "part time", "Intern": "internship", "Contract": "contract", "Temporary": "temporary"}.get(j.get("employmentType")), pay=pay))

def parse_smartrecruiters(tok, items):
    for j in items:
        l = j.get("location") or {}; ad = ((j.get("jobAd") or {}).get("sections") or {})
        loc = ", ".join(x for x in [l.get("city"), l.get("region"), "United States" if (l.get("country") or "").lower() == "us" else (l.get("country") or "").upper()] if x)
        yield finish(dict(system="smartrecruiters", token=tok, ext=str(j["id"]), title=j["name"].strip(), body="\n".join((s or {}).get("text") or "" for s in ad.values()), loc=loc, url=j.get("postingUrl") or f"https://jobs.smartrecruiters.com/{tok}/{j['id']}",
            posted=j.get("releasedDate"), req=j.get("refNumber"), workplace="remote" if l.get("remote") else "hybrid" if l.get("hybrid") else None))

def parse_jsonld(employer, url, page):
    for block in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try: d = json.loads(block.strip())
        except ValueError: continue
        items = d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []
        for j in items:
            if not isinstance(j, dict) or j.get("@type") not in ("JobPosting", ["JobPosting"]) or not j.get("title"): continue
            L = j.get("jobLocation") or []; L = L if isinstance(L, list) else [L]; locs = []
            for l in L:
                a = (l or {}).get("address") or {}
                if isinstance(a, str): locs.append(a); continue
                co = a.get("addressCountry"); co = co.get("name") if isinstance(co, dict) else co
                locs.append(", ".join(str(x) for x in [a.get("addressLocality"), a.get("addressRegion"), "United States" if str(co).upper() in ("US", "USA", "UNITED STATES") else co] if x))
            v = (j.get("baseSalary") or {}).get("value") if isinstance(j.get("baseSalary"), dict) else None; pay = None
            if isinstance(v, dict) and v.get("minValue"): pay = {"min": float(v["minValue"]), "max": float(v.get("maxValue") or v["minValue"]), "cur": j["baseSalary"].get("currency", "USD"), "per": "hour" if "HOUR" in str(v.get("unitText")).upper() else "year"}
            i = j.get("identifier"); i = i.get("value") if isinstance(i, dict) else i
            yield finish(dict(system="careers_page", token=employer, ext=str(i or url), req=str(i) if i else None, title=text(j["title"]), body=j.get("description"), loc=" • ".join(locs), url=url, posted=j.get("datePosted"), closes=j.get("validThrough"),
                workplace="remote" if "TELECOMMUTE" in str(j.get("jobLocationType")).upper() else None, pay=pay, employer=employer))

def parse_usajobs(d):
    for r in ((d.get("SearchResult") or {}).get("SearchResultItems") or []):
        j = r["MatchedObjectDescriptor"]; p = (j.get("PositionRemuneration") or [{}])[0]; u = (j.get("UserArea") or {}).get("Details") or {}
        pay = {"min": float(p["MinimumRange"]), "max": float(p["MaximumRange"]), "cur": "USD", "per": "hour" if p.get("RateIntervalCode") == "PH" else "year"} if p.get("MinimumRange") else None
        yield finish(dict(system="usajobs", token=j.get("OrganizationName", "Federal agency"), employer=j.get("OrganizationName"), ext=j["PositionID"], req=j["PositionID"], title=j["PositionTitle"], body=" ".join([u.get("JobSummary") or "", j.get("QualificationSummary") or ""]),
            loc=" • ".join(l["LocationName"] + ", United States" for l in j.get("PositionLocation", [])[:6]), url=j["PositionURI"], posted=j.get("PublicationStartDate"), closes=j.get("ApplicationCloseDate"), pay=pay))

def sitemap_urls(xml_text):
    try: root = ET.fromstring(xml_text.encode() if isinstance(xml_text, str) else xml_text)
    except ET.ParseError: return [], []
    ns = {"s": root.tag[1:root.tag.index("}")]} if root.tag.startswith("{") else {"s": ""}
    maps = [e.text.strip() for e in root.findall("s:sitemap/s:loc", ns) if e.text]
    pages = [(e.findtext("s:loc", "", ns).strip(), e.findtext("s:lastmod", "", ns)) for e in root.findall("s:url", ns)]
    return maps, [p for p in pages if re.search(r"/(job|jobs|position|requisition|opening|vacanc)[^/]*/.*[\w-]{4,}", p[0], re.I)]
