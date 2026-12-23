---
name: job-search
description: Fetch current remote job listings from public job APIs and turn them into one format. Use when remote jobs need to be found or a job source added.
---
# Job search

`scripts/sources.py` holds one class per source. `plan(profile)` gives the first steps, `url(params)` the address, and `parse(raw, params)` returns the listings and the next page. `scripts/places.py` turns a location text into country codes.

To add a source: subclass `Source`, set `name`, `label`, `home`, `gap_hours` and `pause_seconds`, write those three methods, and add it to `SOURCES`. Check the owner's terms first. Do not add sites that forbid automated access or need a login to be bypassed.

| Source | Owner's rules, as read in December 2026 | How the agent keeps them |
|---|---|---|
| [Remotive](https://github.com/remotive-com/remote-jobs-api) | At most 4 requests a day and 2 a minute, link back, do not repost to other job sites. Jobs are 24 hours late. | One request, at most every 6 hours |
| [Himalayas](https://himalayas.app/docs/remote-jobs-api) | Shared limit without a key, link back, use their application link | 2 seconds between requests, waits when told to |
| [Jobicy](https://github.com/Jobicy/remote-jobs-api) | At most one sweep an hour, keep the Jobicy link | One sweep an hour |
| [Remote OK](https://www.remoteok.com/legal) | Link back and name them. Newest 100 or so jobs only. | One request an hour |
| [Arbeitnow](https://www.arbeitnow.com/blog/job-board-api) | Free for personal use, contact them for commercial use | One sweep an hour |
| [RemoteJobs.org](https://remotejobs.org/developers/api) | Under 200 requests an hour, visible link back | 2 seconds between requests |
| [Working Nomads](https://www.workingnomads.com/terms-and-conditions) | Offers a public feed. Its terms ban resale and competing products and do not mention the feed's rules. | One request an hour, personal use |
| [Company career sites](https://developers.greenhouse.io/job-board.html) | Greenhouse's public job board interface, read without a key | One request per company, at most every 6 hours |
| [Platsbanken](https://data.arbetsformedlingen.se/dataservice/jobsearch/) | Open data, Creative Commons CC0, no key. Ads can hold personal contact details, so remove them when they expire. | 2 seconds between requests |
| [Get on Board](https://www.getonbrd.com/help/how-can-i-use-get-on-board-public-api-to-show-jobs-on-my-site) | Name it next to each job, link to its page there, refresh within 24 hours, never charge job seekers | One sweep an hour at most |
| [Adzuna](https://developer.adzuna.com/docs/terms_of_service) | Free public sites and apps allowed without a login or paywall. Mark each ad "Adzuna" (116 x 23 pixels or larger) with a link to its site. | Skipped unless `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` are set. Not yet tried with a real key. |

Left out on purpose: We Work Remotely (its API terms ban job search services), The Muse (its terms ban bots), LinkedIn, Indeed and Glassdoor (no open feed for this use).

Every listing has `types` (full, part, contract, temp, intern; empty when not stated) and `workplace` (remote, hybrid, onsite).

These rules fit personal use. Publishing the listings as a job board would break several of them.
