"""python -m feed.relabel --db state.sqlite --out site   Sorts the saved postings again after titles.json or extract.json change, without asking any site."""
import argparse, json, sqlite3
from concurrent.futures import ProcessPoolExecutor
from .crawl import DATA, SCHEMA, now, publish
from .normalize import level, musts, occupations, skills

def one(row):
    key, data = row; p = json.loads(data); p["occ"] = occupations(p["title"]); p["lvl"] = level(p["title"])
    if p.get("body"): p["skills"] = skills(p["body"]); p["must"] = musts(p["body"])
    return json.dumps(p), key

def relabel(db, workers=None):
    rows = db.execute("select key,data from postings where closed_at is null").fetchall()
    with ProcessPoolExecutor(workers) as ex: db.executemany("update postings set data=? where key=?", ex.map(one, rows, chunksize=200))
    db.commit(); return len(rows)

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--db", default="state.sqlite"); ap.add_argument("--out", default="site"); ap.add_argument("--workers", type=int); a = ap.parse_args()
    db = sqlite3.connect(a.db); db.executescript(SCHEMA); n = relabel(db, a.workers); st = publish(db, a.out, now(), json.loads((DATA / "config.json").read_text())); print("sorted", n, "published", st["jobs"])
