"""Saved state for the job agent: runs, tasks, listings, results, activity log.

Everything is one SQLite file. A finished page of listings and its "done" mark are
written in the same transaction, so a crash can never leave one without the other.
"""
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, profile TEXT, status TEXT,
  created REAL, finished REAL, summary TEXT);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, run_id INT, key TEXT, kind TEXT,
  title TEXT, params TEXT, status TEXT DEFAULT 'pending', attempts INT DEFAULT 0,
  tries INT DEFAULT 0, next_try REAL DEFAULT 0, items INT, note TEXT,
  started REAL, finished REAL, UNIQUE(run_id, key));
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, data TEXT, first_seen REAL, last_seen REAL);
CREATE TABLE IF NOT EXISTS results(run_id INT, job_id TEXT, data TEXT, PRIMARY KEY(run_id, job_id));
CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY, run_id INT, ts REAL, level TEXT, msg TEXT);
CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, run_id INT, task_id INT, url TEXT,
  ts REAL, outcome TEXT);
"""


def data_dir():
    d = Path(os.environ.get("JOB_AGENT_DATA") or ROOT / "data")
    d.mkdir(parents=True, exist_ok=True)
    return d


class Store:
    def __init__(self, path=None):
        self.path = str(path or data_dir() / "agent.db")
        with self.tx() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def tx(self):
        c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=FULL")  # survive power loss, not only a crash
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            if c.in_transaction:
                c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
        finally:
            c.close()

    def rows(self, sql, *a):
        with self.tx() as c:
            return [dict(r) for r in c.execute(sql, a)]

    def row(self, sql, *a):
        r = self.rows(sql, *a)
        return r[0] if r else None

    def get(self, k, default=None):
        r = self.row("SELECT v FROM meta WHERE k=?", k)
        return json.loads(r["v"]) if r else default

    def put(self, k, v, c=None):
        q, a = "INSERT OR REPLACE INTO meta VALUES(?,?)", (k, json.dumps(v))
        if c:
            c.execute(q, a)
        else:
            with self.tx() as c2:
                c2.execute(q, a)

    def log(self, msg, run_id=None, level="info", c=None):
        q = "INSERT INTO log(run_id,ts,level,msg) VALUES(?,?,?,?)"
        a = (run_id, time.time(), level, msg)
        if c:
            c.execute(q, a)
        else:
            with self.tx() as c2:
                c2.execute(q, a)

    # runs and tasks
    def new_run(self, profile, tasks):
        with self.tx() as c:
            c.execute("UPDATE runs SET status='cancelled', finished=? WHERE status='active'", (time.time(),))
            rid = c.execute("INSERT INTO runs(profile,status,created) VALUES(?,'active',?)",
                            (json.dumps(profile), time.time())).lastrowid
            for t in tasks:
                self.add_task(c, rid, t)
            self.log(f"Search {rid} started with {len(tasks)} steps planned", rid, c=c)
        return rid

    @staticmethod
    def add_task(c, rid, t):
        done = t.get("status") == "done"
        c.execute("INSERT OR IGNORE INTO tasks(run_id,key,kind,title,params,status,note,finished) "
                  "VALUES(?,?,?,?,?,?,?,?)",
                  (rid, t["key"], t["kind"], t["title"], json.dumps(t.get("params", {})),
                   t.get("status", "pending"), t.get("note"), time.time() if done else None))

    def active_run(self):
        return self.row("SELECT * FROM runs WHERE status='active' ORDER BY id DESC LIMIT 1")

    def latest_run(self):
        return self.row("SELECT * FROM runs ORDER BY id DESC LIMIT 1")

    def recover(self):
        """Call once at start-up. Steps cut off midway go back in the queue."""
        run = self.active_run()
        if not run:
            return None
        with self.tx() as c:
            cut = c.execute("UPDATE tasks SET status='pending' WHERE run_id=? AND status='running'",
                            (run["id"],)).rowcount
            c.execute("UPDATE tasks SET next_try=0 WHERE run_id=? AND status='waiting'", (run["id"],))
            n = dict(c.execute("SELECT status, COUNT(*) FROM tasks WHERE run_id=? GROUP BY status",
                               (run["id"],)).fetchall())
            left = n.get("pending", 0) + n.get("waiting", 0)
            self.log(f"Resumed search {run['id']}: {n.get('done', 0)} finished steps kept, "
                     f"{left} left, {cut} had been cut off midway", run["id"], "resume", c)
        return run

    def save_jobs(self, c, jobs):
        now = time.time()
        for j in jobs:
            old = c.execute("SELECT data FROM jobs WHERE id=?", (j["id"],)).fetchone()
            if old and j.get("posted"):  # remember the earliest date, so a reposted job shows its real age
                o = json.loads(old["data"])
                j["first_posted"] = min(x for x in (o.get("first_posted"), o.get("posted"), j["posted"]) if x)
            c.execute("INSERT INTO jobs VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                      "data=excluded.data, last_seen=excluded.last_seen",
                      (j["id"], json.dumps(j), now, now))
