"""python -m unittest discover tests   (no internet needed; the site answers here are made up)"""
import base64
import io
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ["JOB_AGENT_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(ROOT / "skills/remote-job-agent/scripts"))
import agent as A  # noqa: E402
import currency  # noqa: E402
import matching  # noqa: E402
import places  # noqa: E402
from store import Store  # noqa: E402

RATES = {"rates": {"USD": 1, "EUR": 0.8, "PKR": 280, "GBP": 0.75}, "updated": 0, "next": 9e12}


class Site:
    """Stands in for the internet."""
    def __init__(self):
        self.calls, self.down, self.kill_at = [], False, None

    def __call__(self, url):
        if self.down:
            raise A.Offline("down")
        self.calls.append(url)
        if self.kill_at and len(self.calls) == self.kill_at:
            raise KeyboardInterrupt  # process dies mid-request
        if "er-api" in url:
            return json.dumps({"result": "success", "base_code": "USD", "rates": RATES["rates"],
                               "time_last_update_unix": 1, "time_next_update_unix": 9e12}).encode()
        page = int(url.split("page=")[1].split("&")[0])
        n = 20 if page < 3 else 5
        return json.dumps({"jobs": [{"guid": f"{url}#{i}", "title": "Backend Engineer", "companyName": f"C{page}{i}{url[-2:]}",
                                     "applicationLink": "https://x.test/j", "pubDate": time.time() - 3600,
                                     "locationRestrictions": [{"alpha2": "US", "name": "United States"}],
                                     "minSalary": 8000, "maxSalary": 9000, "currency": "EUR", "salaryPeriod": "monthly",
                                     "description": "Python Django AWS Docker"} for i in range(n)]}).encode()


def profile(**k):
    return A.clean_profile({"sources": ["himalayas"], "roles": ["Backend engineer"], "countries": ["US", "GB"],
                            "pages": 3, "repeat_hours": 0, **k})


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "t.db"
        self.site = Site()

    def make(self):
        return A.Agent(Store(self.path), self.site, sleep=lambda s: None, pauses=False)

    def drive(self, ag, n=60):
        for _ in range(n):
            if not ag.db.active_run():
                return
            ag.tick()

    def test_killed_midway_resumes_without_repeating(self):
        ag = self.make()
        ag.start_search(profile())
        self.site.kill_at = 4
        with self.assertRaises(KeyboardInterrupt):
            self.drive(ag)
        cut = self.site.calls[-1]
        ag2 = self.make()
        ag2.db.recover()
        self.drive(ag2)
        self.assertEqual(ag2.db.latest_run()["status"], "done")
        repeated = {u for u in self.site.calls if self.site.calls.count(u) > 1}
        self.assertEqual(repeated, {cut})  # only the request that was cut off is asked again
        self.assertEqual(len(ag2.results()[0]), 90)

    def test_offline_waits_and_never_gives_up(self):
        ag = self.make()
        ag.start_search(profile())
        ag.tick()
        self.site.down = True
        for _ in range(30):
            with ag.db.tx() as c:
                c.execute("UPDATE tasks SET next_try=0")
            ag.offline_until = 0
            ag.tick()
        self.assertEqual(sum("No internet" in x["msg"] for x in ag.state()["log"]), 1)
        st = {t["status"] for t in ag.state()["tasks"]}
        self.assertNotIn("failed", st)
        self.assertIn("waiting", st)
        self.site.down, ag.offline_until = False, 0
        ag.db.recover()
        self.drive(ag)
        self.assertEqual(ag.db.latest_run()["status"], "done")

    def test_one_dead_site_does_not_block_the_rest(self):
        real = self.site

        def f(url):
            if "arbeitnow" in url:
                raise A.Offline("dead")
            return real(url)
        ag = A.Agent(Store(self.path), f, sleep=lambda s: None, pauses=False)
        ag.start_search(profile(sources=["himalayas", "arbeitnow"]))
        for _ in range(60):
            with ag.db.tx() as c:
                c.execute("UPDATE tasks SET next_try=0")
            ag.tick()
        self.assertEqual(ag.db.latest_run()["status"], "done")
        self.assertIn("failed", {t["status"] for t in ag.state()["tasks"]})

    def test_second_search_reuses_recent_sweep(self):
        ag = self.make()
        for _ in range(2):
            ag.start_search(profile(pages=1))
            self.drive(ag)
        self.assertEqual(len(self.site.calls), 3)  # rates + two countries, once

    def test_salary_text(self):
        for text, want in {
            "$120k - $160k": (120000, 160000, "USD", "annual"), "€50.000 - €70.000 per year": (50000, 70000, "EUR", "annual"),
            "$40-60/hour": (40, 60, "USD", "hourly"), "120-160k USD": (120000, 160000, "USD", "annual"),
            "£3,500 monthly": (3500, 3500, "GBP", "monthly"), "PKR 200,000 per month": (200000, 200000, "PKR", "monthly"),
            "up to $90,000": (None, 90000, "USD", "annual"), "CA$100,000": (100000, 100000, "CAD", "annual"),
        }.items():
            s = currency.parse_text(text)
            self.assertEqual((s["min"], s["max"], s["currency"], s["period"]), want, text)
        self.assertIsNone(currency.parse_text("Competitive"))

    def test_convert(self):
        self.assertAlmostEqual(currency.convert(80, "EUR", "PKR", RATES), 28000)
        self.assertEqual(currency.yearly({"min": 1, "max": None, "period": "hourly"}), (2080, None))

    def test_places(self):
        L = places.locate
        self.assertEqual(L("USA, Canada"), (["CA", "US"], False))
        self.assertEqual(L("Worldwide"), ([], True))
        self.assertEqual(L(""), ([], False))
        self.assertEqual(L("Berlin"), (["DE"], False))
        self.assertEqual(L("Atlanta, GA"), (["US"], False))
        self.assertIn("FR", L("Europe")[0])
        self.assertNotIn("US", L("Join us in Spain")[0])
        self.assertNotIn("NE", L("Nigeria")[0])

    def test_filters(self):
        r = {"score": 80, "source": "x", "posted": 1000, "types": [], "workplace": "onsite", "countries": ["US"], "worldwide": False, "location": "Austin, TX",
             "salary": {"min": 80000, "max": 96000, "currency": "EUR", "period": "annual", "guesses": []}}
        p = lambda **f: matching.passes(r, {"currency": "USD", **f}, RATES)
        self.assertTrue(p(salary_min=110000))   # 96k EUR = 120k USD
        self.assertFalse(p(salary_min=121000))
        self.assertFalse(p(salary_max=99000))
        self.assertTrue(p(countries=["US", "DE"]) and p(city="austin") and p(posted_from=999, posted_to=1001))
        self.assertTrue(p(types=["full"]) and p(workplace=["onsite", "hybrid"]))
        self.assertFalse(p(types=["part"]) or p(workplace=["remote"]))
        self.assertFalse(p(countries=["DE"]) or p(city="Boston") or p(posted_from=1001))

    def test_word_resume_upload(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("word/document.xml", "<w:p><w:t>Python &amp; SQL</w:t></w:p><w:p><w:t>Figma</w:t></w:p>")
        ag = self.make()
        out = ag.action("upload", {"name": "cv.docx", "data": base64.b64encode(buf.getvalue()).decode()})
        self.assertEqual(out["skills"], ["figma", "python", "sql"])
        with self.assertRaises(ValueError):
            ag.action("upload", {"name": "cv.exe", "data": ""})

    def test_job_types_and_workplace(self):
        import sources
        self.assertEqual(sources.job_types("Part-time"), ["part"])
        self.assertEqual(sources.job_types("FULL_TIME", "contract"), ["contract", "full"])
        self.assertEqual(sources.job_types("Internal auditor"), [])
        self.assertEqual([sources.workplace(x) for x in ("Remote - US", "Berlin (Hybrid)", "Leeds")],
                         ["remote", "hybrid", "onsite"])

    def test_adzuna_only_with_key_and_key_not_stored(self):
        import sources
        z = sources.SOURCES["adzuna"]
        p = {"roles": ["Nurse"], "countries": ["GB", "PK"], "pages": 1}
        self.assertEqual(z.plan(p), [])
        with mock.patch.dict(os.environ, {"ADZUNA_APP_ID": "i", "ADZUNA_APP_KEY": "SECRET"}):
            q = z.plan(p)
            self.assertEqual(len(q), 1)
            ag = A.Agent(Store(self.path), lambda u: b"{}")
            ag.get({"id": 1}, {"id": 1}, z.url(q[0]["params"]))
        self.assertNotIn("SECRET", json.dumps(ag.db.rows("SELECT * FROM requests")))
        raw = {"results": [{"id": "1", "title": "Nurse", "company": {"display_name": "NHS"}, "location": {"display_name": "Leeds"},
                            "redirect_url": "https://x.test", "created": "2026-12-20T00:00:00Z", "salary_min": 30000,
                            "salary_max": 30000, "salary_is_predicted": "1", "contract_time": "part_time"}]}
        j = z.parse(json.dumps(raw), q[0]["params"])[0][0]
        self.assertEqual((j["types"], j["workplace"], j["countries"], j["salary"]), (["part"], "onsite", ["GB"], None))

    def test_public_on_site_sources(self):
        import sources
        z = sources.SOURCES["platsbanken"]
        self.assertEqual(z.plan({"roles": ["Nurse"], "countries": ["US"], "pages": 1}), [])
        q = z.plan({"roles": [""], "countries": [], "pages": 2})[0]["params"]
        hit = {"id": "1", "headline": "Nurse", "employer": {"name": "R"}, "webpage_url": "https://x.test", "description": {"text": "A < B\nC"},
               "publication_date": "2026-12-23T12:00:00", "application_deadline": "2027-01-18T23:59:59",
               "working_hours_type": {"label": "Deltid"}, "employment_type": {"label": "Sommarjobb / feriejobb"},
               "workplace_address": {"municipality": "Motala", "country": "Sverige"}}
        jobs, more = z.parse(json.dumps({"hits": [hit] * 100}), q)
        j = jobs[0]
        self.assertEqual((j["countries"], j["location"], j["types"], j["workplace"], j["text"]),
                         (["SE"], "Motala, Sweden", ["part", "temp"], "onsite", "A < B\nC"))
        self.assertEqual(more["params"]["page"], 2)
        self.assertIsNone(z.parse(json.dumps({"hits": [hit] * 100}), more["params"])[1])
        g = sources.SOURCES["getonboard"]
        x = {"id": "a", "links": {"public_url": "https://x.test"}, "attributes": {
            "title": "Ventas", "countries": ["Chile"], "remote_modality": "hybrid", "min_salary": 500, "max_salary": 600,
            "modality": {"data": {"id": 2}}, "company": {"data": {"attributes": {"name": "Z"}}}}}
        j = g.parse(json.dumps({"data": [x], "meta": {"total_pages": 1}}), {"category": "sales", "page": 1})[0][0]
        self.assertEqual((j["countries"], j["types"], j["workplace"], j["salary"]["period"]), (["CL"], ["part"], "hybrid", "monthly"))

    def test_reposted_job_keeps_first_date(self):
        s = Store(self.path)
        for posted in (1000, 900000):
            with s.tx() as c:
                s.save_jobs(c, [{"id": "x", "posted": posted}])
        self.assertEqual(json.loads(s.row("SELECT data FROM jobs")["data"])["first_posted"], 1000)

    def test_stated_hours_and_warnings(self):
        sys.path.insert(0, str(ROOT / "web"))
        import bridge
        self.assertEqual(bridge.hours("Work 9am to 5:30 pm EST daily")[:3], [540, 1050, -300])
        self.assertIsNone(bridge.hours("Open 9am to 5pm"))
        self.assertEqual(bridge.checks("Please pay a deposit first")[0][0], "asks for money")
        self.assertEqual(bridge.checks("We never ask for a training fee"), [])

    def test_all_country_names_resolve(self):
        for c, n in places.COUNTRIES.items():
            self.assertIn(c, places.locate(n)[0], n)

    def test_skill_words(self):
        s = matching.skills_in("We use Java, Node.js and C++. JavaScript is a plus.")
        self.assertTrue({"java", "node.js", "c++", "javascript"} <= s)
        self.assertNotIn("java", matching.skills_in("JavaScript only"))


if __name__ == "__main__":
    unittest.main()
