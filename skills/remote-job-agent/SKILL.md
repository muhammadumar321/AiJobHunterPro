---
name: remote-job-agent
description: Find remote jobs that fit a resume, salary range, currency and countries, in the background, with progress and resume after interruption. Use when the person wants to search for remote jobs or check on a search.
---
# Remote job agent

Needs Python 3.10 or later and nothing else. A PDF resume also needs `pip install pypdf`.

    python scripts/agent.py start
    python scripts/agent.py search --role "Data analyst" --countries US,GB --salary-min 60000 --currency EUR --resume my-resume.docx
    python scripts/agent.py status
    python scripts/agent.py export jobs.csv
    python scripts/agent.py stop

1. Ask for the job title, countries, salary range, currency and resume if they are not known. Without a resume it uses an invented sample, so say that the scores are not real.
2. Start the search, then show the person the progress page at http://127.0.0.1:8765.
3. Report the matches with their links, and say which salaries or locations were guesses and which sources failed.

It uses the skills job-search, currency-conversion, job-matching and task-progress, which must sit beside this folder. It does not apply to jobs.
