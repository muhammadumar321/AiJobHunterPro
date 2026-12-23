# Put the job agent on your own site

It works without Claude, paid services or keys. A scheduled job collects listings twice a day and rebuilds the page. Resumes and saved jobs stay in each visitor's browser.

## Free setup on GitHub

1. Put everything in this folder, including the hidden `.github` folder, in a GitHub repository.
2. Make the repository public: Settings, General, Danger Zone, Change visibility. While it is private, listings are collected but no page goes online.
3. Open Settings, then Pages, and set Source to "GitHub Actions".
4. Open Actions, choose "Collect jobs and update the site", and press "Run workflow". The first run takes several minutes. The page address then appears in the run.

Do not upload the `data` folder or your own resume to a public repository.

Limits, as read in December 2026:
- Runs are free for public repositories. GitHub Pages allows sites up to 1 GB and about 100 GB of traffic a month.
- GitHub may pause scheduled runs in a repository with no activity for 60 days. Open Actions to turn them on again.
- GitHub Pages is not allowed for running an online business. If you add ads, paid plans or sales, host the `site-out` folder elsewhere, such as Cloudflare Pages, whose free plan allows 500 builds a month.

## Another host, a server or your app

Run `python web/bridge.py site site-out` (Python 3.10 or later, nothing to install) on a schedule, at most twice a day, and serve the `site-out` folder over https. For an app, open that address in a web view, or let people install the page from Chrome's menu.

## Job sources on a public site

| Source | On a public site | Why |
|---|---|---|
| Himalayas | Yes | Allowed on sites and apps you run, also commercially. Keep the credit and their apply link. Do not pass the jobs on to other boards or feeds. |
| RemoteJobs.org | Yes | Keep the visible link. Its terms say listings are meant for public display. |
| Jobicy | Yes | Keep the credit and their link. At most one collection an hour. |
| Remote OK | Yes | Keep the link back. |
| Remotive | Yes | Keep the credit and link, at most 4 requests a day. Do not collect sign-ups or emails to show a listing. |
| Platsbanken (Sweden) | Yes | Open data, free for any use. All kinds of on-site jobs, mostly in Swedish. |
| Get on Board | Yes | Keep the credit and their link, refresh every day, never charge job seekers. Mostly Latin America. |
| Adzuna | Yes, with a free key | On-site jobs in 19 countries. The site must be free, without a login. Keep the large "Adzuna" mark on each job. Add `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` as repository secrets. |
| Company career sites | Off | The feed is open, but it is made for companies' own sites and its rules do not mention job boards. Most US on-site jobs come from here. |
| Arbeitnow | Off | Commercial use needs its owner's agreement. |
| Working Nomads | Off | Its terms ban competing products. |

The list is `PUBLIC` in `web/bridge.py`. This is a reading of the published rules, not legal advice.

## Before you open it to others

Say on the site who runs it and how to contact you. Many countries expect a privacy note even when nothing is collected. The page loads two open source helpers (pdf.js and JSZip) from cdnjs when someone opens a PDF or saves a Word file.
