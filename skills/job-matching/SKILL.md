---
name: job-matching
description: Score job listings against a resume and filter them by salary, country, city and posting date. Use when listings need ranking or filtering.
---
# Job matching

    python scripts/matching.py my-resume.docx

- Half of the score is how many words of a wanted job title appear in the listing's title. The other half is the share of the listing's skills that the resume has.
- Skills come from a fixed list plus `extra_skills`. It is plain word matching, so a skill described in other words is missed.
- Each result lists `matched` and `missing` skills. A resume tailoring skill can start from those. Never add a missing skill to a resume unless the person has it.
- `passes` holds the filter rules. `task-progress/dashboard.html` repeats them, so change both.
