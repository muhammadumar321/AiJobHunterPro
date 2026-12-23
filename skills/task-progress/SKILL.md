---
name: task-progress
description: Save the state of a long job after every step, carry on after a crash or lost connection, and show progress and an activity log. Use for background work that must survive interruptions.
---
# Task progress

- `scripts/store.py` keeps runs, steps, listings and the log in one SQLite file. A step's results and its "done" mark are saved together, so finished work is never repeated or lost.
- `Store.recover()` runs at start-up and puts steps that were cut off back in the queue.
- `dashboard.html` is the progress page. The agent serves it on this computer only.
