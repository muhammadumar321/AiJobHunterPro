"""Runs the agent for the browser page.

  python web/bridge.py fetch request.json OUT   request.json: {"roles": [...], "countries": [...]}
  python web/bridge.py seed OUT                 broad sweep over common job families
  python web/bridge.py page OUT                 only rebuild index.html and jobs.json

OUT gets the page, jobs.json (every listing seen in the last 3 days), text/ with the full postings, meta.json,
and progress.json while a search runs.
"""
import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/remote-job-agent/scripts"))
import agent as A  # noqa: E402
import currency  # noqa: E402
import matching  # noqa: E402
import places  # noqa: E402
from sources import SOURCES  # noqa: E402

FAMILIES = ["Software engineer", "Backend engineer", "Frontend developer", "Full stack developer", "Python developer",
            "Data analyst", "Data engineer", "Machine learning engineer", "DevOps engineer", "QA engineer",
            "Mobile developer", "WordPress developer", "Product manager", "Project manager", "UI UX designer",
            "Graphic designer", "Digital marketing", "SEO specialist", "Content writer", "Sales representative",
            "Customer support", "Virtual assistant", "Accountant", "Human resources", "Operations manager",
            "Security engineer", "Teacher", "Business analyst", "Nurse", "Therapist", "Medical coder", "Tutor",
            "Bookkeeper", "Financial analyst", "Paralegal", "Recruiter", "Executive assistant", "Data entry",
            "Social media manager", "Video editor", "Translator", "Copywriter", "Customer success manager",
            "Account executive", "Insurance", "Supply chain", "Civil engineer", "Mechanical engineer", "Research", "Driver"]
WIDE = {"himalayas": [("", "part", 8), ("", "contract", 5), ("", "temp", 2), ("", "intern", 3)],
        "remotejobs": [("", "part", 11), ("", "contract", 5), ("", "full", 10)],
        "platsbanken": [("", None, 10)], "getonboard": [("", None, 1)], "adzuna": [("", None, 2)]}  # all professions, by job type


def add_wide(ag, rid, only=None):
    """Extra steps for the broad sweep: newest jobs of each type, whatever the profession."""
    with ag.db.tx() as c:
        for name, qs in WIDE.items():
            if only and name not in only:
                continue
            src = SOURCES[name]
            for q, kind, pages in qs:
                p = {"roles": [q], "countries": list(getattr(src, "COUNTRY", [])), "types": [kind] if kind else [], "pages": pages}
                for t in src.plan(p):
                    ag.db.add_task(c, rid, t)


SHARDS = 24
SITE_NAME = "AiJobHunterPro"  # shown on the public site
# Sources whose published rules allow showing the listings on a public site with a credit and a link, read December 2026.
# Add "careers" (company boards on Greenhouse) only if you accept that its rules do not say either way, and "arbeitnow"
# only after its owner agrees. Working Nomads bans competing products, so leave it out.
PUBLIC = ("himalayas", "remotejobs", "jobicy", "remoteok", "remotive", "platsbanken", "getonboard", "adzuna")
CHECKS = [  # wording that often appears in fake job ads; the page shows the words, not a verdict
    ("asks for money", r"(?:registration|application|training|starter[- ]kit|security) (?:fee|deposit)s?|"
                       r"(?:pay|send) (?:a |us )?(?:small )?(?:deposit|upfront)|purchase (?:your )?(?:own )?gift cards?"),
    ("pays in crypto", r"(?:paid|payment|salary|pay) (?:is |will be )?(?:in|via|through) (?:crypto(?:currency)?|bitcoin|usdt|tether)"),
    ("chat app contact", r"(?:contact|message|text|reach|add|apply)[^.\n]{0,40}(?:whats ?app|telegram)|(?:whats ?app|telegram)[^.\n]{0,20}\+?\d{6,}"),
    ("pays for likes or ratings", r"(?:paid|earn|money)[^.\n]{0,40}(?:liking|like videos|rating products|rate (?:apps|hotels|products))"),
    ("cheque cashing", r"(?:deposit|cash) (?:the |a )?(?:cheque|check) (?:and|then)")]
CHECKS = [(n, re.compile(rx, re.I)) for n, rx in CHECKS]


def checks(text):
    """Skips wording in a warning, such as 'we never ask for a training fee'."""
    out = []
    for n, rx in CHECKS:
        for m in rx.finditer(text):
            if not re.search(r"\b(never|not|no|won't|don't|doesn't|cannot|scam\w*|fraud\w*|beware)\b", text[max(0, m.start() - 160):m.end() + 60], re.I):
                out.append([n, m[0][:80]])
                break
    return out


def level(title):
    for name, rx in (("entry", r"\b(junior|jr|entry[- ]level|graduate|trainee|intern(ship)?|apprentice)\b"),
                     ("lead", r"\b(manager|director|head|chief|vp|vice president|lead|principal|staff)\b"),
                     ("senior", r"\b(senior|sr|expert)\b")):
        if re.search(rx, title, re.I):
            return name
    return ""


ZONES = {"EST": -300, "EDT": -240, "ET": -300, "CST": -360, "CDT": -300, "CT": -360, "MST": -420, "MDT": -360, "MT": -420,
         "PST": -480, "PDT": -420, "PT": -480, "GMT": 0, "UTC": 0, "BST": 60, "CET": 60, "CEST": 120, "IST": 330}
HOURS = re.compile(r"\b(\d{1,2})(?::(\d\d))?\s*([ap])\.?m\.?\s*(?:-|to|until|\u2013|\u2014)\s*(\d{1,2})(?::(\d\d))?\s*([ap])\.?m\.?\s*\(?("
                   + "|".join(ZONES) + r")\b", re.I)


def hours(text):
    """Working hours the posting states with a time zone -> [start, end, zone offset] in minutes, and the wording."""
    m = HOURS.search(text)
    if not m or not m[7].isupper():
        return None
    t = [(int(h) % 12) * 60 + int(mm or 0) + (720 if ap.lower() == "p" else 0) for h, mm, ap in (m.group(1, 2, 3), m.group(4, 5, 6))]
    if int(m[1]) > 12 or int(m[4]) > 12:
        return None
    return [*t, ZONES[m[7]], m[0]]


def export(ag, out, only=None):
    rates, rows, texts = ag.db.get("rates"), [], [{} for _ in range(SHARDS)]
    vocab = list(matching.VOCAB)
    for x in ag.db.rows("SELECT data, first_seen FROM jobs WHERE last_seen>? ORDER BY id", time.time() - A.FRESH_DAYS * 86400):
        j = json.loads(x["data"])
        if only and j["source"] not in only:
            continue
        if j["salary"] and rates and not currency.plausible(j["salary"], rates):
            j["salary"] = None
        if not j["countries"] and not j["worldwide"]:
            j["countries"], j["worldwide"] = places.locate(j["location"])
        key = hashlib.sha1(j["id"].encode()).hexdigest()[:12]
        shard = int(key[:6], 16) % SHARDS
        texts[shard][key] = j["text"][:6000]
        r = {"id": key, "title": j["title"], "company": j["company"], "location": j["location"], "url": j["url"],
             "source": j["source"], "posted": j["posted"] and int(j["posted"]), "seen": int(x["first_seen"]),
             "countries": j["countries"], "worldwide": j["worldwide"], "salary": j["salary"], "types": j.get("types", []),
             "workplace": j.get("workplace", "remote"), "level": level(j["title"]),
             "skills": sorted(vocab.index(s) for s in matching.skills_in(" ".join([j["title"], *j["tags"], j["text"]]))),
             "checks": checks(j["text"]), "hours": hours(j["text"]), "zones": j.get("zones"),
             "closes": j.get("closes") and int(j["closes"]),
             "first": int(j["first_posted"]) if j.get("first_posted") and j["posted"] - j["first_posted"] > 2 * 86400 else None}
        rows.append({k: v for k, v in r.items() if v not in (None, [], "", False) or k in ("location", "company")})
    (out / "jobs.json").write_text("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n]")
    (out / "text").mkdir(exist_ok=True)
    for i, t in enumerate(texts):
        (out / f"text/{i}.json").write_text(json.dumps(t))
    used = {r["source"] for r in rows}
    meta = {"rates": {"rates": rates["rates"], "updated": rates["updated"]}, "fetched": time.time(), "since": ag.db.get("new_since"), "shards": SHARDS,
            "countries": places.COUNTRIES, "titles": (ROOT / "web/titles.txt").read_text().strip().split("|"),
            "sources": {n: {"label": s.label, "home": s.home} for n, s in SOURCES.items() if n in used},
            "vocab": {n: rx.pattern for n, (_, rx) in matching.VOCAB.items()}, "same": matching.SAME,
            "noise": sorted(matching.NOISE), "scam": [[n, rx.pattern] for n, rx in CHECKS]}
    (out / "meta.json").write_text(json.dumps(meta))
    for f in ("index.html", "app.js", "free.js", "app.css"):
        shutil.copy(ROOT / "web" / f, out / f)
    return len(rows)


def main():
    cmd, out = sys.argv[1], Path(sys.argv[-1])
    out.mkdir(parents=True, exist_ok=True)
    ag = A.Agent()
    only = PUBLIC if cmd == "site" else None
    if cmd != "page":
        if cmd in ("seed", "site"):
            p = {**A.clean_profile({"repeat_hours": 0, "pages": 3, "types": []}), "roles": FAMILIES, "countries": [],
                 "pages": 1, "sources": [n for n in only or SOURCES if n not in ("remotejobs", "platsbanken", "getonboard", "adzuna")]}
        else:
            q = json.loads(Path(sys.argv[2]).read_text())
            p = A.clean_profile({"roles": [str(r)[:60] for r in q["roles"]] or ["any"], "countries": q["countries"][:8],
                                 "pages": 3, "repeat_hours": 0, "types": q.get("types") or [], "sources": [],
                                 "companies": [re.sub(r"[^a-z0-9]", "", str(c).lower()) for c in (q.get("companies") or [])[:10]], "resume": "samples/SAMPLE-resume.txt"})
            if not q["roles"]:
                p["roles"] = [""]
        ag.db.put("new_since", int(time.time()))
        before = {r["id"] for r in ag.db.rows("SELECT id FROM jobs")}
        ag.db.recover()
        rid = ag.start_search(p)
        if cmd in ("seed", "site"):
            add_wide(ag, rid, only)
        while ag.db.active_run():
            wait = ag.tick()
            s = ag.state()
            (out / "progress.json").write_text(json.dumps({
                "steps": [{"title": t["title"], "status": t["status"], "note": t["note"] or ""} for t in s["tasks"]],
                "log": [{"ts": x["ts"], "level": x["level"], "msg": x["msg"]} for x in s["log"][:60]]}))
            if wait:
                time.sleep(wait)
        after = {r["id"] for r in ag.db.rows("SELECT id FROM jobs")}
        print("run", rid, ag.db.latest_run()["status"], "new listings:", len(after - before))
    print("listings in page:", export(ag, out, only))
    if only:
        (out / "progress.json").unlink(missing_ok=True)
        shutil.copytree(ROOT / "web/site", out, dirs_exist_ok=True)
        page = (out / "index.html").read_text()
        (out / "index.html").write_text(page.replace("Remote job agent", SITE_NAME).replace("</head>", '<link rel="manifest" href="manifest.json">\n<link rel="icon" href="icon-192.png">\n</head>', 1))


if __name__ == "__main__":
    main()
