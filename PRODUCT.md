# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

**Primary:** undergraduate students, CS and engineering first, starting at UTRGV, who are applying to internships, often alongside a group of friends applying to the same programs. They come to find postings they're actually eligible for, keep track of deadlines, and share what they know with their group.

**Secondary:** the course instructor and classmates who judge the CSCI 3340 demo (final demo Mon Dec 7, 2026). They look at the product to see whether it works and solves a real problem.

## Product Purpose

Internship postings are scattered across dozens of employer sites, and the facts that decide whether a student can apply (deadline, U.S. citizenship, security clearance, degree level, pay) are buried in long descriptions. Deadlines get missed, and friends applying to the same programs don't share what they know.

Shortlist pulls postings from employers' public job boards, uses AI to read each one for those facts, and lets groups of students track and share applications together. Success means a student sees only internships they can apply to, never misses a deadline, and knows what their friends know.

## Positioning

The extraction is what makes Shortlist different. It reads each posting and pulls out the facts a student needs before applying (deadline, pay, citizenship, clearance, degree, work mode), each with how confident it is. Facts it isn't confident about go to a review queue where people confirm or fix them. On top of that catalog, friends collect postings together on shared boards with private comments.

**Voice:** approachable and human. Say what the product does in plain words ("extracted", "confident"), never claim it decides who can apply, and avoid slogans that tell people what not to do.

## Operating Context

- **Discover:** a shared catalog synced from Greenhouse and Lever job boards every 6 hours, filtered by citizenship, clearance, degree level, work mode, deadline, pay, and keyword; sorted by deadline; closed postings badged.
- **Review queue:** uncertain fields shown with their evidence; accept or edit. A person's correction is never overwritten.
- **Boards:** create a board, invite friends with a join code, save postings, comment privately. Owner and member roles.
- **Tracker:** one application per posting moving through saved → applying → applied → interview → offer, or ending as rejected or withdrawn; tasks with due dates, optionally tied to an application.
- **Reminders:** in-app notifications, tasks due this week, and new matches for saved searches on Home. (A daily digest email was planned and cut.)
- **Home:** this week at a glance; must work for a brand-new user with nothing yet.
- Students use it on laptops and phones; every page is checked at 1440 and 390 px wide, logged in and logged out.

## Capabilities and Constraints

- Django server-rendered templates with Tailwind (`django-tailwind-cli`), Alpine.js, and htmx. PostgreSQL, Celery + Redis for background work, and a separate FastAPI extraction service reached only through `apps/extraction_client`.
- **Status (Nov 29, 2026):** every page works on real data and the site is live at https://shortlistinternships.com; the daily digest email was cut (#26). The current state per feature is in `docs/user_stories.md`.
- Templates in `templates/` are the real pages; data shapes follow `docs/contracts.md`, and `docs/frontend-handoff.md` explains how views plug in. Links use `get_absolute_url()`, forms use `{% form_url %}`.
- Each owner builds inside their own apps. Shared files (`base.html`, `config/settings.py`, `pyproject.toml`, `uv.lock`, CI) change only through a PR all three teammates approve.
- The repo and its `docs/` GitHub Pages site are public. Nothing private goes in code, docs, issues, PRs, or commits.
- "Shortlist" is a working name.
- Hard deadline: feature freeze Dec 3, final demo Dec 7, 2026.

## Evidence on Hand

- User stories with acceptance criteria: `docs/user_stories.md`.
- Wireframes: `docs/wireframes/` and the Figma wireframe and prototype files linked in `README.md`.
- Made-up sample data for the landing page: `apps/ui/landing_samples.py` (the `/preview/` prototype pages were removed once every page had a real view).
- **Absent, so never fabricate:** user interview findings (dropped), testimonials, usage numbers and partner employers. AI accuracy may only be quoted from the extractor's `eval/results.md`, with its intervals and caveats (see `README.md`); deployment facts only as they are (one PC behind a Cloudflare tunnel during grading).

## Product Principles

1. **Eligibility first.** The facts that decide whether a student can apply come before everything else about a posting.
2. **Show the source.** No fact appears without where it came from; uncertainty is shown openly and routed to people, never hidden.
3. **People outrank the model.** A human correction is final and is never overwritten by a later AI pass.
4. **Built for the group.** Boards, comments, and shared knowledge are core, not an add-on to a solo tracker.
5. **Deadlines drive the day.** Home, sorting, and reminders put what's due soonest in front of the student.

## Accessibility & Inclusion

WCAG 2.1 AA on every page, checked at 1440 and 390 px wide.
