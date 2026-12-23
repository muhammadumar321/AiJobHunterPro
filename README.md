# AiJobHunterPro

Finds jobs that fit your resume, from free public sources. Filter by job type, workplace, country, city, date and pay in any currency. Save jobs, track applications, tailor a resume and write a cover letter, all in the browser. No account, no fees, no keys. The resume stays in the visitor's browser.

- The website is built from `web/`. A scheduled job in `.github/workflows/site.yml` collects new listings twice a day. Setup, sources and their rules: [SITE.md](SITE.md).
- The agent also runs on a computer: `python skills/remote-job-agent/scripts/agent.py start`, then open http://127.0.0.1:8765. It needs Python 3.10 or later and nothing else.
- Tests: `python -m unittest discover tests`

The resume in `samples/` belongs to an invented person. Do not commit `data/` or a real resume.
