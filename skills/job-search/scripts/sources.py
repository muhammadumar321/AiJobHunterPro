"""Job sources. Each has plan(profile) -> first steps, and parse(raw, params) -> (jobs, next step).

Only public, keyless APIs whose owners invite this use. Their rules are in ../SKILL.md.
"""
import html
import json
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlencode

import currency
import places

TEXT_LIMIT = 8000


def plain(s, lines=False):
    """HTML to text. lines=True keeps paragraphs and list items on lines of their own."""
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s or "")
    if lines:
        s = re.sub(r"\s+", " ", s)
        s = re.sub(r"(?i)<li[^>]*>", "\n- ", re.sub(r"(?i)<br\s*/?>|</(p|div|h\d|ul|ol|tr)>", "\n", s))
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    if lines:
        return re.sub(r"\n{3,}", "\n\n", "\n".join(re.sub(r"\s+", " ", x).strip() for x in s.split("\n"))).strip()
    return re.sub(r"\s+", " ", s).strip()


def when(v):
    """Unix seconds or ISO text -> Unix seconds. Text without a zone is read as UTC."""
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)) or str(v).isdigit():
        v = float(v)
        return v / 1000 if v > 1e11 else v
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def salary(lo, hi, cur, period, guesses=()):
    num = lambda x: float(x) if x not in (None, "", 0, "0") else None
    lo, hi = num(lo), num(hi)
    if lo is None and hi is None:
        return None
    g = list(guesses)
    p = currency.norm_period(period)
    if not p:
        p = "annual"
        g.append("pay period not stated, read as annual")
    return {"min": lo, "max": hi, "currency": (cur or "USD").upper(), "period": p, "guesses": g}


TYPES = [("part", r"part[- _]?time|teilzeit|deeltijd"), ("intern", r"intern(ship)?s?\b|praktik|werkstudent|trainee|stage\b"),
         ("contract", r"contract(or)?\b|freelance|fixed[- ]term|befristet"), ("temp", r"temporary|\btemp\b|seasonal"),
         ("full", r"full[- _]?time|vollzeit|permanent|voltijd")]


def job_types(*texts):
    """-> any of full, part, contract, temp, intern. Empty means the listing did not say."""
    t = " ".join(str(x) for x in texts if x)
    return [k for k, rx in TYPES if re.search(rx, t, re.I)]


def workplace(loc, title=""):
    t = f"{loc} {title}".lower()
    return "hybrid" if "hybrid" in t else "remote" if re.search(r"remote|anywhere|work from home|home ?office", t) else "onsite"


def job(source, sid, title, company, url, posted, loc, text, sal=None, countries=None, world=None, tags=(),
        types=(), place="remote", closes=None, zones=()):
    title, company, loc = plain(str(title or "")), plain(str(company or "")), plain(str(loc or ""))
    if countries is None:
        countries, world = places.locate(loc)
    return {"id": f"{source}:{sid}", "source": source, "title": title, "company": company,
            "url": url if str(url).startswith(("https://", "http://")) else "",
            "posted": when(posted), "location": loc, "countries": countries, "worldwide": bool(world),
            "salary": sal, "types": sorted({*types, *job_types(title)}), "workplace": place, "closes": when(closes), "zones": list(zones or []), "tags": [str(t) for t in tags or []][:20], "text": plain(text, True)[:TEXT_LIMIT]}


def q_only(q, *names):
    return {k: q[k] for k in names}


class Source:
    gap_hours = 1       # do not repeat a finished sweep sooner than this
    pause_seconds = 2   # wait between requests to this source

    def step(self, params, title):
        return {"key": f"{self.name}:{json.dumps(params, sort_keys=True)}", "kind": "fetch",
                "title": title, "params": {"source": self.name, **params}}


class Remotive(Source):
    name, label, home = "remotive", "Remotive", "https://remotive.com"
    gap_hours, pause_seconds = 6, 31   # owner asks for at most 4 requests a day, 2 a minute

    def plan(self, p):
        return [self.step({}, "Remotive: all current remote jobs")]

    def url(self, q):
        return "https://remotive.com/api/remote-jobs"

    def parse(self, raw, q):
        return [job(self.name, j["id"], j.get("title"), j.get("company_name"), j.get("url"),
                    j.get("publication_date"), j.get("candidate_required_location"), j.get("description"),
                    currency.parse_text(j.get("salary")), tags=j.get("tags"), types=job_types(j.get("job_type")))
                for j in json.loads(raw)["jobs"]], None


class RemoteOK(Source):
    name, label, home = "remoteok", "Remote OK", "https://remoteok.com"

    def plan(self, p):
        return [self.step({}, "Remote OK: newest jobs")]

    def url(self, q):
        return "https://remoteok.com/api"

    def parse(self, raw, q):
        return [job(self.name, j["id"], j.get("position"), j.get("company"), j.get("url"),
                    j.get("epoch") or j.get("date"), j.get("location"), j.get("description"),
                    salary(j.get("salary_min"), j.get("salary_max"), "USD", "annual",
                           ["Remote OK gives no currency, read as US dollars a year"]), tags=j.get("tags"))
                for j in json.loads(raw) if j.get("position")], None


class Jobicy(Source):
    name, label, home = "jobicy", "Jobicy", "https://jobicy.com"

    def plan(self, p):
        return [self.step({"page": 1, "pages": p["pages"]}, "Jobicy: page 1")]

    def url(self, q):
        a = {"count": 100}
        if q.get("cursor"):
            a["cursor"] = q["cursor"]
        return "https://jobicy.com/api/jobs?" + urlencode(a)

    def parse(self, raw, q):
        d = json.loads(raw)
        jobs = [job(self.name, j["id"], j.get("jobTitle"), j.get("companyName"), j.get("url"), j.get("pubDate"),
                    j.get("jobGeo"), j.get("jobDescription") or j.get("jobExcerpt"),
                    salary(j.get("salaryMin"), j.get("salaryMax"), j.get("salaryCurrency"), j.get("salaryPeriod")),
                    tags=j.get("jobIndustry"), types=job_types(*(j.get("jobType") or [])), closes=j.get("expiryDate")) for j in d.get("jobs", [])]
        nxt = None
        if d.get("hasMore") and d.get("nextCursor") and q["page"] < q["pages"]:
            nxt = self.step({"page": q["page"] + 1, "pages": q["pages"], "cursor": d["nextCursor"]},
                            f"Jobicy: page {q['page'] + 1}")
        return jobs, nxt


class Himalayas(Source):
    name, label, home = "himalayas", "Himalayas", "https://himalayas.app"
    KIND = {"part": "Part Time", "contract": "Contractor", "temp": "Temporary", "intern": "Intern"}

    def plan(self, p):
        kinds = [k for k in p.get("types") or [] if k in self.KIND]
        full = [""] if len(kinds) < len(p.get("types") or []) or not kinds else []
        return [self.step({"q": r, "country": c, "kind": k, "page": 1, "pages": p["pages"]}, self.title(r, c, k, 1))
                for r in p["roles"] for c in (p["countries"] or [""]) for k in full + kinds]

    def title(self, q, country, kind, page):
        return (f"Himalayas: {q or 'all jobs'}{', ' + self.KIND[kind].lower() if kind else ''} in "
                f"{places.COUNTRIES.get(country, 'any country')}, page {page}")

    def url(self, q):
        a = {"q": q["q"], "page": q["page"], "sort": "recent"}
        if q["country"]:
            a["country"] = q["country"]
        if q.get("kind"):
            a["employment_type"] = self.KIND[q["kind"]]
        return "https://himalayas.app/jobs/api/search?" + urlencode(a)

    def parse(self, raw, q):
        d, jobs = json.loads(raw), []
        for j in d.get("jobs", []):
            locs = j.get("locationRestrictions") or []
            names = [x["name"] if isinstance(x, dict) else str(x) for x in locs]
            codes = [c for n in names for c in ([places.country_code(n)] if places.country_code(n) else places.locate(n)[0])]
            jobs.append(job(self.name, j.get("guid") or j.get("applicationLink"), j.get("title"), j.get("companyName"),
                            j.get("applicationLink"), j.get("pubDate"), ", ".join(names) or "Worldwide",
                            j.get("description") or j.get("excerpt"),
                            salary(j.get("minSalary"), j.get("maxSalary"), j.get("currency"),
                                   j.get("salaryPeriod") or "annual"),
                            sorted({c for c in codes if c}), not locs, j.get("categories"),
                            job_types(j.get("employmentType")), closes=j.get("expiryDate"),
                            zones=j.get("timezoneRestrictions")))
        nxt = None
        if len(jobs) >= 20 and q["page"] < q["pages"]:
            nxt = self.step({**{k: q[k] for k in ("q", "country", "kind", "pages")}, "page": q["page"] + 1},
                            self.title(q["q"], q["country"], q["kind"], q["page"] + 1))
        return jobs, nxt


class Arbeitnow(Source):
    name, label, home = "arbeitnow", "Arbeitnow", "https://www.arbeitnow.com"

    def plan(self, p):
        return [self.step({"page": 1, "pages": p["pages"]}, "Arbeitnow: page 1")]

    def url(self, q):
        return f"https://www.arbeitnow.com/api/job-board-api?page={q['page']}"

    def parse(self, raw, q):
        d = json.loads(raw)
        jobs = [job(self.name, j["slug"], j.get("title"), j.get("company_name"), j.get("url"), j.get("created_at"),
                    j.get("location"), j.get("description"), tags=j.get("tags"), types=job_types(*(j.get("job_types") or [])),
                    place="remote" if j.get("remote") else workplace(j.get("location") or ""))
                for j in d["data"]]
        nxt = None
        if (d.get("links") or {}).get("next") and q["page"] < q["pages"]:
            nxt = self.step({"page": q["page"] + 1, "pages": q["pages"]}, f"Arbeitnow: page {q['page'] + 1}")
        return jobs, nxt


class RemoteJobsOrg(Source):
    name, label, home = "remotejobs", "RemoteJobs.org", "https://remotejobs.org"
    KIND = {"full": "full-time", "part": "part-time", "contract": "contract"}

    def plan(self, p):
        kinds = [k for k in p.get("types") or [] if k in self.KIND] or [""]
        return [self.step({"q": r, "kind": k, "page": 1, "pages": p["pages"]}, self.title(r, k, 1))
                for r in p["roles"] for k in kinds]

    def title(self, q, kind, page):
        return f"RemoteJobs.org: {q or 'all jobs'}{', ' + self.KIND[kind] if kind else ''}, page {page}"

    def url(self, q):
        a = {"limit": 50, "offset": 50 * (q["page"] - 1)}
        if q["q"]:
            a["q"] = q["q"]
        if q["kind"]:
            a["type"] = self.KIND[q["kind"]]
        return "https://remotejobs.org/api/v1/jobs?" + urlencode(a)

    def parse(self, raw, q):
        d, jobs = json.loads(raw), []
        for j in d["data"]:
            loc = j.get("location") or ""
            sal = salary(j.get("salary_min"), j.get("salary_max"), j.get("salary_currency"), j.get("salary_period"),
                         [] if j.get("salary_currency") else ["currency not stated, read as US dollars"])
            jobs.append(job(self.name, j["id"], j.get("title"), (j.get("company") or {}).get("name"), j.get("url"),
                            j.get("posted_at"), "" if loc.strip().lower() == "remote" else loc, j.get("description"), sal,
                            tags=[(j.get("category") or {}).get("name") or ""],
                            types=job_types(j.get("type"), *(j.get("employment_types") or []))))
        nxt = None
        if d["pagination"].get("has_more") and q["page"] < q["pages"]:
            nxt = self.step({**{k: q[k] for k in ("q", "kind", "pages")}, "page": q["page"] + 1},
                            self.title(q["q"], q["kind"], q["page"] + 1))
        return jobs, nxt


class WorkingNomads(Source):
    name, label, home = "workingnomads", "Working Nomads", "https://www.workingnomads.com"

    def plan(self, p):
        return [self.step({}, "Working Nomads: newest jobs")]

    def url(self, q):
        return "https://www.workingnomads.com/api/exposed_jobs/"

    def parse(self, raw, q):
        return [job(self.name, j["url"].rstrip("/").split("/")[-1], j.get("title"), j.get("company_name"), j["url"],
                    j.get("pub_date"), j.get("location"), j.get("description"), tags=(j.get("tags") or "").split(","))
                for j in json.loads(raw)], None


class CareerSites(Source):
    """Companies' own career pages, through the job board interface Greenhouse offers for them."""
    name, label, home = "careers", "Company career sites", "https://www.greenhouse.com"
    gap_hours, pause_seconds = 6, 1
    COMPANIES = ("hellofresh sweetgreen onemedical oscar omadahealth flexport toast sumup deliveroo celonis monzo n26 careem "
                 "axios voxmedia buzzfeed everlane glossier peloton doordashusa stripe airbnb reddit lyft adyen trivago "
                 "duolingo khanacademy faire instacart figma contentful "
                 "wolt canonical gitlab elastic cloudflare oneacrefund jumia tamara givedirectly wikimedia ocadogroup tide trustpilot "
                 "opentable thenewyorktimes formlabs tripadvisor raisin gocardless razorpaysoftwareprivatelimited druva generalassembly "
                 "squarespace acumen twilio coinbase dropbox stockx flyzipline sezzle uberfreight talkspace redventures taskrabbit "
                 "zocdoc fashionnova parsleyhealth springboard stitchfix codepath gofundme").split()
    MAX_AGE_DAYS = 60

    def plan(self, p):
        extra = [c for c in p.get("companies") or [] if re.fullmatch(r"[a-z0-9]{2,40}", c)]
        return [self.step({"company": c}, f"Career site: {c}") for c in dict.fromkeys([*extra, *self.COMPANIES])]

    def url(self, q):
        return f"https://boards-api.greenhouse.io/v1/boards/{q['company']}/jobs?content=true&pay_transparency=true"

    def parse(self, raw, q):
        jobs, now = [], datetime.now(timezone.utc).timestamp()
        for j in json.loads(raw)["jobs"]:
            posted = when(j.get("first_published") or j.get("updated_at"))
            if posted and now - posted > self.MAX_AGE_DAYS * 86400:
                continue
            loc = (j.get("location") or {}).get("name") or ""
            sal = None
            for r in (j.get("pay_input_ranges") or [])[:1]:
                lo, hi = (r.get("min_cents") or 0) / 100, (r.get("max_cents") or 0) / 100
                period = currency.norm_period(r.get("title")) or ("hourly" if 0 < hi < 300 else "annual")
                sal = salary(lo, hi, r.get("currency_type"), period, [f"pay period read as {period}"])
            text = html.unescape(j.get("content") or "")
            jobs.append(job(self.name, j["id"], j.get("title"), j.get("company_name") or q["company"].title(),
                            j.get("absolute_url"), posted, loc, text, sal, place=workplace(loc, j.get("title") or ""),
                            tags=[d.get("name") or "" for d in j.get("departments") or []]))
        return jobs, None


class Platsbanken(Source):
    """Every kind of job in Sweden, from the public employment service. The ads are open data (CC0)."""
    name, label, home = "platsbanken", "Platsbanken (Sweden)", "https://arbetsformedlingen.se/platsbanken"
    TYPE = {"Heltid": "full", "Deltid": "part", "Sommarjobb / feriejobb": "temp", "Behovsanställning": "temp",
            "Tidsbegränsad anställning": "temp"}
    COUNTRY_NAMES = {"Sverige": "Sweden", "Norge": "Norway", "Danmark": "Denmark", "Tyskland": "Germany", "Spanien": "Spain",
                     "Nederländerna": "Netherlands", "Storbritannien": "United Kingdom", "Frankrike": "France", "Schweiz": "Switzerland"}

    def plan(self, p):
        if p["countries"] and "SE" not in p["countries"]:
            return []
        return [self.step({"q": r, "page": 1, "pages": p["pages"]}, f"Platsbanken: {r or 'all jobs'} in Sweden, page 1")
                for r in p["roles"]]

    def url(self, q):
        a = {"limit": 100, "offset": 100 * (q["page"] - 1), "sort": "pubdate-desc"}
        return "https://jobsearch.api.jobtechdev.se/search?" + urlencode({**a, "q": q["q"]} if q["q"] else a)

    def parse(self, raw, q):
        jobs, hits = [], json.loads(raw)["hits"]
        for j in hits:
            label = lambda k: (j.get(k) or {}).get("label") or ""
            at = j.get("workplace_address") or {}
            country = self.COUNTRY_NAMES.get(at.get("country") or "Sverige", at.get("country"))
            loc = ", ".join(x for x in (at.get("municipality") or at.get("city"), country) if x)
            types = [self.TYPE[x] for x in (label("working_hours_type"), label("employment_type")) if x in self.TYPE]
            text = (j.get("description") or {}).get("text") or ""
            jobs.append(job(self.name, j["id"], j.get("headline"), (j.get("employer") or {}).get("name"), j.get("webpage_url"),
                            j.get("publication_date"), loc, html.escape(text).replace("\n", "<br>"),
                            currency.parse_text(j.get("salary_description")),
                            ["SE"] if country == "Sweden" else None, False, [label("occupation"), label("occupation_field")], types,
                            "remote" if "distans" in label("workplace_model").lower() else "onsite", j.get("application_deadline")))
        nxt = None
        if len(hits) == 100 and q["page"] < q["pages"]:
            nxt = self.step({**q_only(q, "q", "pages"), "page": q["page"] + 1},
                            f"Platsbanken: {q['q'] or 'all jobs'} in Sweden, page {q['page'] + 1}")
        return jobs, nxt


class GetOnBoard(Source):
    """Mostly Latin America, on site, hybrid and remote, many in Spanish."""
    name, label, home = "getonboard", "Get on Board", "https://www.getonbrd.com"
    CATEGORIES = ("other digital-marketing hardware-electronics cybersecurity technical-support programming customer-support "
                  "design-ux advertising-media hr sales data-science-analytics innovation-agile sysadmin-devops-qa "
                  "operations-management machine-learning-ai education-coaching mobile-developer").split()
    PLACE = {"fully_remote": "remote", "remote_local": "remote", "hybrid": "hybrid", "no_remote": "onsite"}
    TYPE = {1: "full", 2: "part", 3: "contract", 4: "intern"}

    def plan(self, p):
        return [self.step({"category": c, "page": 1}, f"Get on Board: {c.replace('-', ' ')}") for c in self.CATEGORIES]

    def url(self, q):
        return f"https://www.getonbrd.com/api/v0/categories/{q['category']}/jobs?" + urlencode(
            {"per_page": 100, "page": q["page"], "expand": '["company"]'})

    def parse(self, raw, q):
        d, jobs = json.loads(raw), []
        for x in d["data"]:
            j = x["attributes"]
            loc = ", ".join(j.get("countries") or [])
            if j.get("remote_zone"):
                loc += f" ({j['remote_zone']})"
            jobs.append(job(self.name, x["id"], j.get("title"), (((j.get("company") or {}).get("data") or {}).get("attributes") or {}).get("name"),
                            (x.get("links") or {}).get("public_url"), j.get("published_at"), loc,
                            "".join(str(j.get(k) or "") for k in ("projects", "functions", "description", "desirable", "benefits")),
                            salary(j.get("min_salary"), j.get("max_salary"), "USD", "monthly", ["pay read as US dollars a month"]),
                            types=[t for t in [self.TYPE.get(int((((j.get("modality") or {}).get("data")) or {}).get("id") or 0))] if t],
                            place=self.PLACE.get(j.get("remote_modality"), "onsite")))
        more = q["page"] < (d.get("meta") or {}).get("total_pages", 1) and q["page"] < 5
        return jobs, self.step({"category": q["category"], "page": q["page"] + 1},
                               f"Get on Board: {q['category'].replace('-', ' ')}, page {q['page'] + 1}") if more else None


class Adzuna(Source):
    """Every kind of job in 19 countries. Needs the person's own free key; without one it is skipped."""
    name, label, home = "adzuna", "Adzuna", "https://www.adzuna.com"
    COUNTRY = dict(zip("GB US AT AU BE BR CA CH DE ES FR IN IT MX NL NZ PL SG ZA".split(),
                       "GBP USD EUR AUD EUR BRL CAD CHF EUR EUR EUR INR EUR MXN EUR NZD PLN SGD ZAR".split()))

    def plan(self, p):
        if not (os.environ.get("ADZUNA_APP_ID") and os.environ.get("ADZUNA_APP_KEY")):
            return []
        return [self.step({"q": r, "country": c, "page": 1, "pages": p["pages"]},
                          f"Adzuna: {r or 'all jobs'} in {places.COUNTRIES[c]}, page 1")
                for r in p["roles"] for c in p["countries"] if c in self.COUNTRY]

    def url(self, q):
        a = {"app_id": os.environ["ADZUNA_APP_ID"], "app_key": os.environ["ADZUNA_APP_KEY"], "results_per_page": 50,
             "content-type": "application/json"}
        if q["q"]:
            a["what"] = q["q"]
        return f"https://api.adzuna.com/v1/api/jobs/{q['country'].lower()}/search/{q['page']}?" + urlencode(a)

    def parse(self, raw, q):
        jobs = []
        for j in json.loads(raw)["results"]:
            loc = (j.get("location") or {}).get("display_name") or ""
            if str(j.get("salary_is_predicted")) == "1":  # Adzuna's own estimate, not the employer's
                j["salary_min"] = j["salary_max"] = None
            jobs.append(job(self.name, j["id"], j.get("title"), (j.get("company") or {}).get("display_name"),
                            j.get("redirect_url"), j.get("created"), loc, j.get("description"),
                            salary(j.get("salary_min"), j.get("salary_max"), self.COUNTRY[q["country"]], "annual"),
                            [q["country"]], False, [(j.get("category") or {}).get("label") or ""],
                            job_types(j.get("contract_time"), j.get("contract_type")), workplace(loc, j.get("title") or "")))
        nxt = None
        if len(jobs) == 50 and q["page"] < q["pages"]:
            nxt = self.step({**{k: q[k] for k in ("q", "country", "pages")}, "page": q["page"] + 1},
                            f"Adzuna: {q['q'] or 'all jobs'} in {places.COUNTRIES[q['country']]}, page {q['page'] + 1}")
        return jobs, nxt


SOURCES = {s.name: s for s in (Himalayas(), RemoteJobsOrg(), Jobicy(), Remotive(), RemoteOK(), WorkingNomads(),
                               Arbeitnow(), CareerSites(), Platsbanken(), GetOnBoard(), Adzuna())}
