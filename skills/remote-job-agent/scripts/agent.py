#!/usr/bin/env python3
"""Remote job agent.

  python agent.py start             run in the background and open the progress page
  python agent.py status            show progress in the terminal
  python agent.py stop              stop (progress is kept; start carries on from there)
  python agent.py search --role "Data analyst" --countries US,GB --salary-min 60000 --currency EUR
  python agent.py export jobs.csv   save the current matches
  python agent.py snapshot jobs.html  save the page with its results as one file
  python agent.py autostart on|off  start by itself when you sign in to this computer
  python agent.py run               stay in the foreground (for troubleshooting)
"""
import argparse
import base64
import csv
import http.client
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve()
SKILLS = HERE.parents[2]
for s in ("task-progress", "currency-conversion", "job-search", "job-matching"):
    sys.path.insert(0, str(SKILLS / s / "scripts"))
import currency  # noqa: E402
import matching  # noqa: E402
import places  # noqa: E402
from sources import SOURCES  # noqa: E402
from store import ROOT, Store, data_dir  # noqa: E402

PORT = int(os.environ.get("JOB_AGENT_PORT", "8765"))
UA = "remote-job-agent/0.1 (personal job search)"
PAGE = SKILLS / "task-progress/dashboard.html"
MAX_ATTEMPTS = 5
FRESH_DAYS = 3  # listings not seen in a sweep for this long are left out


class Offline(Exception):
    pass


class Refused(Exception):
    def __init__(self, code, retry_after=None):
        super().__init__(f"the site answered with error {code}")
        self.code, self.retry_after = code, retry_after


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        ra = e.headers.get("Retry-After") or ""
        raise Refused(e.code, int(ra) if ra.isdigit() else None) from None
    except (OSError, http.client.HTTPException) as e:
        raise Offline(str(getattr(e, "reason", e))) from None


def online(fetcher):
    """Is the internet up at all? Any answer, even an error page, counts."""
    for u in ("https://open.er-api.com/", "https://jobicy.com/"):
        try:
            fetcher(u)
            return True
        except Refused:
            return True
        except Offline:
            pass
    return False


def sweep_key(params):
    """Names what was asked of a source, whatever the page, for the "not again so soon" rule."""
    return "sweep:" + json.dumps({k: v for k, v in params.items() if k not in ("page", "pages", "cursor")}, sort_keys=True)


def default_profile():
    return json.loads((ROOT / "config.json").read_text(encoding="utf8"))


def clean_profile(d, base=None):
    """Check a profile from the page, the command line or config.json."""
    p = {**(base or default_profile()), **d}
    lst = lambda v: [x.strip() for x in (v.split(",") if isinstance(v, str) else v or []) if str(x).strip()]
    p["roles"] = lst(p.get("roles"))[:6]
    if not p["roles"]:
        raise ValueError("Give at least one job title")
    codes = []
    for c in lst(p.get("countries")):
        code = places.country_code(c)
        if not code:
            raise ValueError(f"Unknown country: {c}")
        codes.append(code)
    p["countries"] = sorted(set(codes))
    p["currency"] = str(p.get("currency") or "USD").upper()
    if len(p["currency"]) != 3 or not p["currency"].isalpha():
        raise ValueError("Currency must be a 3-letter code such as USD")
    for k in ("salary_min", "salary_max", "posted_within_days"):
        p[k] = float(p[k]) if p.get(k) not in (None, "") else None
        if p[k] is not None and p[k] < 0:
            raise ValueError(f"{k} cannot be negative")
    if p["salary_min"] and p["salary_max"] and p["salary_min"] > p["salary_max"]:
        raise ValueError("Lowest salary is above the highest")
    p["pages"] = max(1, min(10, int(p.get("pages") or 2)))
    p["min_score"] = max(0, min(100, int(p.get("min_score") or 0)))
    p["repeat_hours"] = max(0, float(p.get("repeat_hours") or 0))
    p["types"] = [t for t in lst(p.get("types")) if t in ("full", "part", "contract", "temp", "intern")]
    p["workplace"] = [w for w in lst(p.get("workplace")) if w in ("remote", "hybrid", "onsite")]
    p["city"] = str(p.get("city") or "").strip()
    p["extra_skills"] = lst(p.get("extra_skills"))
    p["sources"] = [s for s in lst(p.get("sources")) if s in SOURCES] or list(SOURCES)
    return p


def filters(p, now=None):
    f = {k: p.get(k) for k in ("countries", "city", "salary_min", "salary_max", "currency", "min_score",
                               "worldwide", "unknown_location", "unknown_salary", "sources", "types", "workplace")}
    if p.get("posted_within_days"):
        f["posted_from"] = (now or time.time()) - p["posted_within_days"] * 86400
    return f


def resume_path(p):
    q = Path(p["resume"])
    return q if q.is_absolute() else ROOT / q


class Agent:
    def __init__(self, store=None, fetcher=fetch, sleep=None, pauses=True):
        self.db = store or Store()
        self.fetch, self.pauses = fetcher, pauses
        self.wake, self.stopping = threading.Event(), threading.Event()
        self.sleep = sleep or self._sleep
        self.last = {}
        self.offline_tries, self.offline_until = 0, 0

    def _sleep(self, s):
        self.wake.wait(s)
        self.wake.clear()

    # ---- planning
    def start_search(self, profile):
        tasks = [{"key": "rates", "kind": "rates", "title": "Get today's exchange rates"}]
        for name in profile["sources"]:
            src = SOURCES[name]
            for t in src.plan(profile):
                done = self.db.get(sweep_key(t["params"]))
                if done and time.time() - done < src.gap_hours * 3600:
                    t["status"] = "done"
                    t["note"] = (f"used listings fetched {round((time.time() - done) / 60)} min ago "
                                 f"(asked at most every {src.gap_hours} h)")
                tasks.append(t)
        tasks.append({"key": "match", "kind": "match", "title": "Score against the resume and apply filters"})
        self.db.put("profile", profile)
        rid = self.db.new_run(profile, tasks)
        self.wake.set()
        return rid

    # ---- running
    def next_task(self, run):
        ts = self.db.rows("SELECT * FROM tasks WHERE run_id=? AND status IN('pending','waiting') "
                          "ORDER BY kind='match', kind!='rates', id", run["id"])
        now, soonest = time.time(), None
        for t in ts:
            if t["kind"] == "match" and len(ts) > 1:
                break
            at = t["next_try"]
            if t["kind"] == "fetch" and self.pauses:
                name = json.loads(t["params"])["source"]
                at = max(at, self.last.get(name, 0) + SOURCES[name].pause_seconds)
            if at <= now:
                return t, 0
            soonest = min(soonest or at, at)
        return None, max(0.2, (soonest or now) - now)

    def tick(self):
        """Do one step. -> seconds to wait before the next."""
        if self.db.get("paused"):
            return 5
        if time.time() < self.offline_until:
            return self.offline_until - time.time()
        run = self.db.active_run()
        if not run:
            return self.maybe_repeat()
        t, wait = self.next_task(run)
        if not t:
            return min(wait, 30)
        with self.db.tx() as c:
            c.execute("UPDATE tasks SET status='running', tries=tries+1, started=? WHERE id=?", (time.time(), t["id"]))
        try:
            getattr(self, "do_" + t["kind"])(run, t)
        except Offline as e:
            if online(self.fetch):
                self.retry(run, t, "site not reachable", detail=str(e))
            else:
                self.lost_internet(run, t)
        except Refused as e:
            if e.code == 429 or e.code >= 500:
                self.retry(run, t, str(e), delay=e.retry_after)
            else:
                self.fail(run, t, str(e))
        except Exception as e:  # a changed feed must not stop the other sources
            self.fail(run, t, f"{type(e).__name__}: {e}")
        return 0

    def lost_internet(self, run, t):
        """Hold the whole search, not just this step. Never gives up."""
        delay = min(60, 5 * 2 ** min(self.offline_tries, 4))
        self.offline_until = time.time() + delay
        with self.db.tx() as c:
            c.execute("UPDATE tasks SET status='waiting', next_try=?, note='no internet connection' WHERE id=?",
                      (self.offline_until, t["id"]))
            if not self.offline_tries:
                self.db.log("No internet connection. Checking again until it is back", run["id"], "wait", c)
        self.offline_tries += 1

    def retry(self, run, t, why, delay=None, detail=""):
        n = t["attempts"] + 1
        if n >= MAX_ATTEMPTS:
            return self.fail(run, t, f"{why}, gave up after {n} tries")
        delay = delay or min(300, 5 * 2 ** n)
        with self.db.tx() as c:
            c.execute("UPDATE tasks SET status='waiting', attempts=?, next_try=?, note=? WHERE id=?",
                      (n, time.time() + delay, why, t["id"]))
            self.db.log(f"{t['title']}: {why}. Trying again in {round(delay)} s" + (f" ({detail})" if detail else ""),
                        run["id"], "wait", c)

    def fail(self, run, t, why):
        with self.db.tx() as c:
            c.execute("UPDATE tasks SET status='failed', note=?, finished=? WHERE id=?", (why, time.time(), t["id"]))
            self.db.log(f"{t['title']}: failed, {why}", run["id"], "error", c)
            if t["kind"] == "match":
                c.execute("UPDATE runs SET status='failed', finished=?, summary=? WHERE id=?",
                          (time.time(), json.dumps({"error": why}), run["id"]))

    def get(self, run, t, url):
        def note(outcome):
            with self.db.tx() as c:
                c.execute("INSERT INTO requests(run_id,task_id,url,ts,outcome) VALUES(?,?,?,?,?)",
                          (run["id"], t["id"], re.sub(r"app_(id|key)=[^&]+", r"app_\1=hidden", url), time.time(), outcome))
        try:
            raw = self.fetch(url)
        except Exception as e:
            note(str(e)[:200])
            raise
        note("ok")
        if self.offline_tries:
            self.db.log("Internet is back. Carrying on", run["id"], "resume")
            self.offline_tries = 0
        return raw

    def finish(self, c, run, t, items, note, msg, level="done"):
        c.execute("UPDATE tasks SET status='done', items=?, note=?, finished=? WHERE id=?",
                  (items, note, time.time(), t["id"]))
        self.db.log(msg, run["id"], level, c)

    def do_rates(self, run, t):
        old = self.db.get("rates")
        if old and (old.get("next") or 0) > time.time():
            with self.db.tx() as c:
                return self.finish(c, run, t, None, "saved rates are still current", "Exchange rates: saved ones are still current")
        try:
            r = currency.parse_rates(self.get(run, t, currency.RATES_URL))
        except Refused:
            if not old:
                raise
            with self.db.tx() as c:
                return self.finish(c, run, t, None, "service refused, using older saved rates",
                                   "Exchange rates: using older saved rates", "error")
        r["fetched"] = time.time()
        with self.db.tx() as c:
            self.db.put("rates", r, c)
            self.finish(c, run, t, len(r["rates"]), f"{len(r['rates'])} currencies",
                        f"Exchange rates loaded for {len(r['rates'])} currencies")

    def do_fetch(self, run, t):
        q = json.loads(t["params"])
        src = SOURCES[q["source"]]
        try:
            raw = self.get(run, t, src.url(q))
        finally:
            self.last[src.name] = time.time()
        jobs, nxt = src.parse(raw, q)
        with self.db.tx() as c:  # listings, "done" mark and next page together
            self.db.save_jobs(c, jobs)
            if nxt:
                self.db.add_task(c, run["id"], nxt)
            else:
                self.db.put(sweep_key(q), time.time(), c)
            self.finish(c, run, t, len(jobs), f"{len(jobs)} listings", f"{t['title']}: {len(jobs)} listings saved")

    def do_match(self, run, t):
        p = json.loads(run["profile"])
        have = matching.skills_in(matching.read_resume(resume_path(p)), p["extra_skills"])
        rates, now = self.db.get("rates"), time.time()
        rows = []
        for x in self.db.rows("SELECT data FROM jobs WHERE last_seen>?", now - FRESH_DAYS * 86400):
            j = {"types": [], "workplace": "remote", **json.loads(x["data"])}  # rows saved by the first version lack these
            if j["source"] not in p["sources"]:
                continue
            s = matching.score(j, p["roles"], have, p["extra_skills"])
            if j["salary"] and rates and not currency.plausible(j["salary"], rates):
                j["salary"] = None
            del j["text"]
            rows.append({**j, **s})
        seen = len(rows)
        rows = matching.dedupe(rows)
        f = filters(p, now)
        kept = [r for r in rows if matching.passes(r, f, rates)]
        related = [r for r in rows if r["score"] >= 20]
        summary = {"seen": seen, "unique": len(rows), "matches": len(kept), "resume_skills": sorted(have)}
        with self.db.tx() as c:
            c.execute("DELETE FROM results")  # only the newest search is shown
            c.executemany("INSERT INTO results VALUES(?,?,?)", [(run["id"], r["id"], json.dumps(r)) for r in related])
            self.finish(c, run, t, len(kept), f"{len(kept)} matches from {seen} listings",
                        f"Search {run['id']} finished: {len(kept)} matches from {seen} listings")
            c.execute("UPDATE runs SET status='done', finished=?, summary=? WHERE id=?",
                      (time.time(), json.dumps(summary), run["id"]))

    def maybe_repeat(self):
        run, p = self.db.latest_run(), self.db.get("profile")
        if not run or not p:
            self.start_search(clean_profile({}))
            return 0
        if run["status"] == "done" and p["repeat_hours"]:
            due = run["finished"] + p["repeat_hours"] * 3600 - time.time()
            if due > 0:
                return min(due, 30)
            self.db.log("Scheduled repeat of the search")
            self.start_search(p)
            return 0
        return 30

    def loop(self):
        self.db.recover()
        while not self.stopping.is_set():
            try:
                wait = self.tick()
            except Exception as e:  # e.g. disk full: keep the page up and try again
                print("worker error:", repr(e), file=sys.stderr, flush=True)
                wait = 30
            if wait:
                self.sleep(wait)

    # ---- what the page shows
    def results(self):
        run = self.db.latest_run()
        rows = [json.loads(r["data"]) for r in self.db.rows("SELECT data FROM results")]
        rows.sort(key=lambda r: (-r["score"], -(r["posted"] or 0)))
        return rows, run

    def state(self):
        run = self.db.latest_run()
        p = json.loads(run["profile"]) if run else clean_profile({})
        rates = self.db.get("rates")
        return {"now": time.time(), "paused": bool(self.db.get("paused")), "profile": p, "filters": filters(p),
                "run": run and {**{k: run[k] for k in ("id", "status", "created", "finished")},
                                "summary": json.loads(run["summary"] or "null")},
                "tasks": self.db.rows("SELECT id,kind,title,status,tries,next_try,items,note,started,finished FROM tasks "
                                      "WHERE run_id=? ORDER BY kind='match', id", run["id"]) if run else [],
                "log": self.db.rows("SELECT id,ts,level,msg FROM log ORDER BY id DESC LIMIT 200"),
                "rates_date": rates and rates["updated"],
                "sources": {n: {"label": s.label, "home": s.home} for n, s in SOURCES.items()},
                "countries": places.COUNTRIES, "resume_is_sample": "sample" in Path(p["resume"]).name.lower(),
                "resume_name": Path(p["resume"]).name}

    def csv(self):
        rows, run = self.results()
        if not run:
            return ""
        p, rates = json.loads(run["profile"]), self.db.get("rates")
        cur = p["currency"]
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["score", "title", "company", "location", "posted_utc", f"min_{cur}_per_year", f"max_{cur}_per_year",
                    "salary_as_listed", "salary_guesses", "matched_skills", "missing_skills", "source", "link"])
        safe = lambda s: "'" + s if s[:1] in "=+-@\t\r" else s  # keep spreadsheets from running listing text
        for r in rows:
            if not matching.passes(r, filters(p, run["finished"]), rates):
                continue
            s = r["salary"]
            conv = [None, None]
            if s and rates:
                conv = [currency.convert(v, s["currency"], cur, rates) for v in currency.yearly(s)]
            w.writerow([r["score"], safe(r["title"]), safe(r["company"]), safe(r["location"]),
                        time.strftime("%Y-%m-%d %H:%M", time.gmtime(r["posted"])) if r["posted"] else "",
                        *["" if v is None else round(v) for v in conv],
                        f"{' to '.join(f'{v:,.10g}' for v in (s['min'], s['max']) if v)} {s['currency']} {s['period']}" if s else "",
                        "; ".join(s["guesses"]) if s else "", ", ".join(r["matched"]), ", ".join(r["missing"]),
                        SOURCES[r["source"]].label, r["url"]])
        return out.getvalue()

    def snapshot(self):
        data = {"state": self.state(), "results": {"rows": self.results()[0], "rates": self.db.get("rates")}}
        js = json.dumps(data).replace("<", "\\u003c")  # listing text must not end the script
        return PAGE.read_text(encoding="utf8").replace("/*SNAPSHOT*/", f"window.SNAPSHOT={js};\n", 1)

    # ---- buttons
    def action(self, name, d):
        if name == "search":
            p = clean_profile(d, self.db.get("profile"))
            matching.read_resume(resume_path(p))
            return {"run": self.start_search(p)}
        if name in ("pause", "resume"):
            self.db.put("paused", name == "pause")
            self.db.log("Paused" if name == "pause" else "Continued")
            self.wake.set()
            return {}
        if name == "upload":
            ext = Path(d["name"]).suffix.lower()
            if ext not in (".docx", ".pdf", ".txt", ".md"):
                raise ValueError("Resume must be .docx, .pdf, .txt or .md")
            path = data_dir() / ("my-resume" + ext)
            path.write_bytes(base64.b64decode(d["data"]))
            skills = sorted(matching.skills_in(matching.read_resume(path)))
            self.db.log(f"Resume loaded, {len(skills)} skills recognised")
            return {"resume": str(path), "skills": skills}
        if name == "stop":
            self.db.log("Stopped by you. Start again to carry on")
            def end():
                self.stopping.set()
                self.wake.set()
            threading.Timer(0.5, end).start()  # let the answer reach the page first
            return {}
        raise ValueError("Unknown action")


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # on Windows this would let two agents share the port
    daemon_threads = True


def handler(agent):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, kind="application/json", extra=()):
            body = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def local(self):  # keeps other websites open in the browser from reading or steering the agent
            if self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
                return True
            self.send(403, '{"error":"local use only"}')

        def do_GET(self):
            if not self.local():
                return
            path = self.path.split("?")[0]
            if path == "/":
                self.send(200, PAGE.read_bytes(), "text/html")
            elif path == "/api/state":
                self.send(200, json.dumps(agent.state()))
            elif path == "/api/results":
                self.send(200, json.dumps({"rows": agent.results()[0], "rates": agent.db.get("rates")}))
            elif path == "/jobs.csv":
                self.send(200, "\ufeff" + agent.csv(), "text/csv",
                          [("Content-Disposition", "attachment; filename=jobs.csv")])
            else:
                self.send(404, "{}")

        def do_POST(self):
            if not self.local():
                return
            n = int(self.headers.get("Content-Length") or 0)
            if self.headers.get("Content-Type") != "application/json" or n > 15_000_000:
                return self.send(400, '{"error":"bad request"}')
            try:
                out = agent.action(self.path.removeprefix("/api/"), json.loads(self.rfile.read(n) or b"{}"))
                self.send(200, json.dumps(out))
            except (ValueError, KeyError, OSError, subprocess.SubprocessError) as e:
                self.send(400, json.dumps({"error": str(e)}))
    return H


# ---- commands
def call(path, body=None, timeout=20):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", None if body is None else json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        return json.loads(opener.open(req, timeout=timeout).read())
    except urllib.error.HTTPError as e:
        sys.exit("Error: " + json.loads(e.read()).get("error", str(e)))


def running():
    try:
        call("/api/state", timeout=5)
        return True
    except OSError:
        return False


def run():
    agent = Agent()
    try:
        srv = Server(("127.0.0.1", PORT), handler(agent))
    except OSError:
        sys.exit(f"Already running, or port {PORT} is in use. See http://127.0.0.1:{PORT}")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Progress page: http://127.0.0.1:{PORT}", flush=True)
    try:
        agent.loop()
    except KeyboardInterrupt:
        print("Stopped. Progress is saved.")


def start(open_page=True):
    if not running():
        kw = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
              if os.name == "nt" else {"start_new_session": True})
        with open(data_dir() / "agent.log", "ab") as f:
            subprocess.Popen([sys.executable, str(HERE), "run"], stdin=subprocess.DEVNULL, stdout=f, stderr=f, **kw)
        for _ in range(40):
            time.sleep(0.25)
            if running():
                break
        else:
            sys.exit(f"Did not start. See {data_dir() / 'agent.log'}")
    print(f"Running in the background. Progress page: http://127.0.0.1:{PORT}")
    if open_page:
        webbrowser.open(f"http://127.0.0.1:{PORT}")


def status():
    if not running():
        return print("Not running. Start it with: python agent.py start")
    s = call("/api/state")
    r = s["run"]
    if r:
        done = sum(t["status"] in ("done", "failed") for t in s["tasks"])
        print(f"Search {r['id']}: {'paused' if s['paused'] else r['status']}, {done} of {len(s['tasks'])} steps finished")
        for t in s["tasks"]:
            print(f"  {t['status']:8} {t['title']}" + (f" ({t['note']})" if t["note"] else ""))


def autostart(on):
    cmd = [sys.executable, str(HERE), "start", "--no-open"]
    if os.name == "nt":
        f = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/remote-job-agent.bat"
        body = "@echo off\r\n" + subprocess.list2cmdline(cmd) + "\r\n"
    elif sys.platform == "darwin":
        import plistlib
        f = Path.home() / "Library/LaunchAgents/local.remote-job-agent.plist"
        body = plistlib.dumps({"Label": "local.remote-job-agent", "ProgramArguments": cmd, "RunAtLoad": True,
                               "AbandonProcessGroup": True}).decode()
    else:
        f = Path.home() / ".config/autostart/remote-job-agent.desktop"
        body = "[Desktop Entry]\nType=Application\nName=Remote job agent\nExec=" + " ".join(f'"{c}"' for c in cmd) + "\n"
    if on:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf8", newline="")
        print("Will start when you sign in. Added", f)
    else:
        f.unlink(missing_ok=True)
        print("Will no longer start by itself")


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = a.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    sub.add_parser("start").add_argument("--no-open", action="store_true")
    sub.add_parser("status")
    sub.add_parser("stop")
    sub.add_parser("export").add_argument("file")
    sub.add_parser("snapshot").add_argument("file")
    sub.add_parser("autostart").add_argument("state", choices=["on", "off"])
    s = sub.add_parser("search")
    s.add_argument("--role", dest="roles", action="append", help="job title; repeat for several")
    s.add_argument("--countries", help="for example US,GB,Germany")
    s.add_argument("--city")
    s.add_argument("--types", help="any of full,part,contract,temp,intern")
    s.add_argument("--workplace", help="any of remote,hybrid,onsite")
    s.add_argument("--salary-min", type=float)
    s.add_argument("--salary-max", type=float)
    s.add_argument("--currency")
    s.add_argument("--posted-within-days", type=float)
    s.add_argument("--resume")
    x = a.parse_args()
    if x.cmd == "run":
        run()
    elif x.cmd == "start":
        start(not x.no_open)
    elif x.cmd == "status":
        status()
    elif x.cmd == "autostart":
        autostart(x.state == "on")
    elif x.cmd == "snapshot":
        Path(x.file).write_text(Agent().snapshot(), encoding="utf8")
        print("Saved", x.file)
    elif x.cmd == "export":
        ag = Agent()
        if not ag.results()[0]:
            sys.exit("No finished search to export yet")
        Path(x.file).write_text(ag.csv(), encoding="utf-8-sig", newline="")
        print("Saved", x.file)
    elif x.cmd == "stop":
        if running():
            call("/api/stop", {})
        print("Stopped. Progress is saved.")
    elif x.cmd == "search":
        d = {k: v for k, v in vars(x).items() if k != "cmd" and v is not None}
        if "resume" in d:
            d["resume"] = str(Path(d["resume"]).resolve())
        start(False)
        print("Started search", call("/api/search", d)["run"])


if __name__ == "__main__":
    main()
