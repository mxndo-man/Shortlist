# Shortlist

**Shortlist** pulls internship postings from employers' public job boards, uses AI to read each one for the facts that decide whether you can apply (deadline, citizenship, clearance, degree, pay), and lets groups of students save, discuss and track applications together.

*CSCI 3340 Software Engineering 1, UTRGV, Fall 2026. Final demo: Monday, December 7. Presented  December 3rd(Thursday), in office hours.*

**Live:** <https://shortlistinternships.com> (hosted from a team member's PC through a Cloudflare tunnel during grading).

---

## The problem

Internship postings are scattered across dozens of sites, and the facts that decide whether you can even apply are buried in long descriptions. Deadlines get missed, and friends applying to the same programs don't share what they know.

## What it does

| Area | What you can do |
| --- | --- |
| **Discover** | Browse about 2,700 open internships, synced every 6 hours from the Greenhouse, Lever and Ashby job boards of 1,008 employers. Filter by keyword, pay, clearance, citizenship, degree (bachelor's, master's or PhD), work mode, start term and deadline; sort by closing date, newest or pay. "Show more" adds the next six. |
| **Posting page** | Every key fact (deadline, pay, citizenship, clearance, degree, work mode, start term, location, skills) says where it came from: the job board, the AI, or a student who checked it. AI facts show the sentence they were read from. "Apply on …" opens the employer's own page. |
| **Fact checks** | Facts the AI wasn't sure about are marked "Needs a check". Any student can confirm or fix them; a fix is never overwritten by the next sync or AI run. |
| **Boards** | Create a board, invite friends with a join code, save postings to it and comment. Comments stay inside the board. |
| **Tracker** | One card per application, moved through Saved → Applying → Applied → Interview → Offer (or Rejected / Withdrawn), with notes, dates and tasks. Remove anything you stop tracking. |
| **Saved searches** | Save any Discover search, then reopen it from Settings. Your newest search with alerts on shows its three newest matches on your home page. |
| **Home** | This week at a glance: your postings closing in the next two weeks, new matches, applications by status, tasks due, and comments from friends. It works for a brand-new account too. |
| **Notifications** | In-app notifications with an unread count. |

Times are shown in each user's own time zone (set on the profile page).

### Cut from scope

We cut these to finish the rest well; each is noted on its issue.

| Cut | Why |
| --- | --- |
| Adding a posting by hand (link, pasted text, PDF) | A link only worked for the three job boards we already sync; pasted text needed a waiting page and its extraction quality was untested |
| Editing posting facts freely | Replaced by the fact checks above, which cover the uncertain facts |
| Email verification and CAPTCHA at sign-up | Time; sign-up logs you straight in |
| Calendar view | Tasks with due dates and "Due this week" cover it |
| Calibrated AI confidence | The AI's confidence score is not calibrated, so the site doesn't show it as a percentage |

## How it works

```mermaid
flowchart LR
  U[Browser] <-->|pages| CF[Cloudflare<br/>https, tunnel]
  CF <-->|requests| W[Django web app<br/>gunicorn]
  W <-->|read and write| DB[(PostgreSQL)]
  B[Celery Beat<br/>scheduler] -->|"sync every 6 h,<br/>sweep every hour"| R[(Redis queue)]
  R -->|next job| K[Celery workers]
  K -->|"queue: read this posting"| R
  K <-->|"fetch postings / read a posting<br/>(HTTP, answers come back)"| X[Extraction service<br/>FastAPI + AI model]
  X <-->|"list postings"| J[Job board APIs<br/>Greenhouse, Lever, Ashby]
  K -->|"save postings, facts,<br/>fact checks"| DB
```

- **Django** serves the pages and stores everything in **PostgreSQL**.
- Slow work runs in the background on **Celery workers**, so a page never waits on it. **Celery Beat** (the scheduler) drops jobs into **Redis** (the queue): a sync every 6 hours, and an hourly sweep for postings still waiting to be read. A worker picks up a job, asks the extraction service for an employer's current postings or for one posting's facts, and saves the answers in PostgreSQL. A sync that finds new or changed postings queues one "read this posting" job for each. The website only reads and writes the database, so the next page view shows the new postings and their facts.
- The **extraction service** is a separate program in its own container. Django reaches it only through `apps/extraction_client`; a stub mode returns canned answers so the app runs without it.
- **Who wins when sources disagree:** a student's check beats the job board, which beats the AI. Every place that writes a fact follows this rule.
- In production, **Cloudflare** handles https and passes requests through a **tunnel** to the app, so no port on the host machine is open to the internet.

## The AI part

The extraction service lives in its own repository: [shortlist-extractor](https://github.com/liamreeves34/shortlist-extractor). It reads a posting and returns 12 facts, each with the sentence it came from and a "needs review" flag. It has three interchangeable backends:

| Backend | What it is |
| --- | --- |
| `rules` | Regular expressions and keyword lists |
| `teacher` | A large hosted model (Claude), used once to label the catalog |
| `student` | A small open model (Qwen3-1.7B) fine-tuned with LoRA on the teacher's labels; runs on a CPU, free after training. **This is what the live site uses.** |

Scores on 93 hand-labeled test postings from employers that appear nowhere in training (95% bootstrap intervals in brackets):

| Fact | Metric | Rules | Teacher | Student |
| --- | --- | --- | --- | --- |
| Work mode | macro-F1 | 0.590 [0.486, 0.682] | 0.885 [0.813, 0.943] | 0.850 [0.773, 0.911] |
| Citizenship | macro-F1 | 0.711 [0.530, 0.922] | 1.000 [1.000, 1.000] | 0.915 [0.733, 1.000] |
| Degree levels | F1 | 0.923 [0.882, 0.960] | 0.909 [0.847, 0.962] | 0.960 [0.935, 0.982] |
| Location | exact match | 0.247 [0.161, 0.333] | 0.871 [0.806, 0.935] | 0.839 [0.763, 0.903] |
| Skills | F1 | 0.570 [0.494, 0.646] | 0.875 [0.829, 0.916] | 0.857 [0.805, 0.902] |
| Pay period | accuracy | 0.667 [0.581, 0.763] | 1.000 [1.000, 1.000] | 1.000 [1.000, 1.000] |

How to read this honestly:
- **The student matches the teacher within noise;** it doesn't beat it. Its intervals overlap the teacher's on every fact.
- Several perfect scores (deadline, clearance, pay) mostly mean the model correctly found *nothing*: few test postings state those facts.
- The confidence score is uncalibrated, so the site uses the "needs review" checks (quote really in the posting, valid value, low confidence) to decide what goes to a student, and never shows a percentage.

Full per-field tables: [`eval/results.md`](https://github.com/liamreeves34/shortlist-extractor/blob/main/eval/results.md) in the extractor repository.

## Tech stack

| Tool | What it does here |
| --- | --- |
| Django 6.1 | Pages, accounts, admin |
| PostgreSQL | Database (several writers at once: the site, the workers and the sync) |
| Celery + Redis | Background jobs, the queue, and the schedule (Celery Beat) |
| FastAPI + PyTorch | The extraction service and its model |
| Tailwind CSS (`django-tailwind-cli`), htmx, Alpine.js | Styling, "Show more", menus and dialogs, with no Node.js build |
| gunicorn + WhiteNoise | Production web server and static files |
| Docker Compose | Every service with one command |
| Cloudflare Tunnel | Public https address without opening ports |
| uv, ruff, pyright, GitHub Actions | Packages, lint, format and type checks |

## Run it

### Quick: the website alone (no Docker)

**You need:** [Git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
git clone https://github.com/mxndo-man/Shortlist.git
cd Shortlist
uv sync
cp .env.example .env               # Windows PowerShell: Copy-Item .env.example .env
uv run python manage.py migrate
uv run python manage.py tailwind runserver
```

Open http://127.0.0.1:8000/. This uses SQLite and the extractor's stub mode (canned answers), so Discover is empty until you import the postings export (shared separately, not in git):

```bash
uv run python manage.py import_extractions data/extractions.jsonl.gz
```

### Full system: Docker

**You need:** Docker Desktop. The first start downloads the AI model (about 3.5 GB) and takes several minutes.

1. `cp .env.example .env`, then in `.env`:
   - set `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` to values of your choice;
   - set `DJANGO_SECRET_KEY` to a long random value (Docker runs in production mode and refuses a weak one):
     `python3 -c "import secrets; print(secrets.token_urlsafe(50))"`
2. Start everything: `./scripts/start.sh up` (database, Redis, the extractor, the website, workers, scheduler and Mailpit). It also loads the 1,008 employers.
3. Load the postings. The export of already-read postings is shared separately (it's not in git); put it at `data/extractions.jsonl.gz`, then:
   ```bash
   docker compose exec app python manage.py import_extractions /data/extractions.jsonl.gz
   docker compose exec app python manage.py extract_pending   # read the rest with the AI
   ```
4. Open http://localhost:8000/ (Mailpit, the test inbox: http://localhost:8025/).

`./scripts/start.sh down` stops everything and keeps the data; `restart` recreates the containers; `reset` **deletes the database**. Every port is published on `127.0.0.1` only.

### Hosting (how the live site runs)

The live site is the Docker setup above on one PC, plus a `cloudflared` container that connects out to a Cloudflare named tunnel. On the hosting machine `.env` also sets the tunnel token, `COMPOSE_PROFILES=tunnel`, and the public hostname in `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` (see `.env.example`). To update the live site after a change: rebuild the CSS if templates changed (`uv run python manage.py tailwind build`), then `./scripts/start.sh up`.

### Tests and checks

```bash
uv run python manage.py test
uv run ruff format . && uv run ruff check .
uv run python manage.py makemigrations --check --dry-run
```

There are about 300 tests, including ones proving that nobody can see or change another user's applications, tasks, boards or saved searches.

## Try it (demo walkthrough)

1. **Sign up** and you land on your home page, already logged in; every card explains what to do first.
2. **Discover:** it opens with every open posting. Click "Paid" and "No clearance", choose a degree (try PhD), press "Show more", and open a posting.
3. **Posting page:** see where each fact came from and the sentence behind it; confirm or fix a fact marked "Needs a check"; "Apply on …" opens the employer's page.
4. **Boards:** create a board, share its code with a second account, save the posting and comment on it.
5. **Tracker:** press "Track this application", move the card to Applied, add a task with a due date.
6. **Saved search:** save a Discover search and see its matches on the home page.

## Project layout

```
config/      settings, root URLs, Celery, the landing and home pages
apps/        one folder per feature: accounts, boards, postings, tracker,
             notifications, ingestion (job-board sync), extraction_client,
             ui (shared template tags and the landing page's made-up samples)
templates/   base.html, components/, and one folder per app
static/      the built Tailwind CSS, images
scripts/     start.sh (Docker), run_celery.py (Celery on Windows)
docs/        user stories, contracts, frontend handoff, wireframes (published, so nothing private)
```

## Team

| Person | Role | Owns |
| --- | --- | --- |
| [@liamreeves34](https://github.com/liamreeves34) (Liam Reeves)| Data pipeline and AI lead | Job-board sync (`ingestion`), `extraction_client`, the extraction service, hosting |
| [@mxndo-man](https://github.com/mxndo-man) (Armando Sanchez)| Tech lead | Repo, CI, Docker Compose, settings; boards; postings |
| [@Azaelp2005](https://github.com/Azaelp2005) (Azael Perez)| Accounts, tracker and notifications | Accounts; applications and tasks; notifications; wireframes |

Shared files (`base.html`, `config/settings.py`, `pyproject.toml`, `uv.lock`, CI) change only through a PR all three approve. Parts of the code were written with AI assistance (Claude); each pull request says which files, and the author reviewed them before merging.

## How we worked

- **One-week sprints, Thursday to Wednesday;** the Wednesday class update is the board itself.
- One GitHub issue per feature or integration point, each with an owner, labels and a milestone (D1 Oct 23, D2 Nov 14, Final Dec 7). User stories with acceptance criteria: [`docs/user_stories.md`](docs/user_stories.md). The agreed models and URL names: [`docs/contracts.md`](docs/contracts.md).
- One branch per issue; merging needs one approval and green CI (lock file, ruff, pyright).
- **Definition of done:** meets the story's acceptance criteria, has tests, the PR explains what, why and how it was tested, and the author can walk the team through it.

| Sprint | Dates | Goal |
| --- | --- | --- |
| 0–1 | Oct 8–21 | Repo, CI, Django skeleton, contracts, base layout, extractor stub |
| 2 | Oct 22–28 | **D1 (Oct 23)**; Docker Compose; sign-up and login |
| 3–4 | Oct 29–Nov 11 | Boards, models, job-board sync; wireframes and the UI port |
| 5 | Nov 12–18 | **D2 (Nov 14)**; the extractor's teacher labels and evaluation |
| 6 | Nov 19–25 | AI reading of synced postings, the review queue, the student model |
| 7 | Nov 26–Dec 2 | Discover, posting pages, boards, tracker, saved searches, home, hosting |
| 8 | Dec 3–7 | Feature freeze Dec 3; **final demo Mon Dec 7** |

Deliverable 2 prototypes: [Figma prototype](https://www.figma.com/make/N1iVg8gFKBBEIKYGBZK1Rg/Shortlist-prototype--code--v2?t=lx88OUpSiLne9Xh4-1), [Figma wireframes](https://www.figma.com/design/KTu5qax5QhEQQxMfii0zOZ/Shortlist-UI-wireframes?node-id=0-1&t=YRcq8iTQP7swzcTk-1), [wireframe images](docs/wireframes/).

## How we meet the course requirements

| Requirement | Where |
| --- | --- |
| Multi-user and social | Boards with join codes and comments; the shared catalog; fact checks that show for everyone |
| Create / read / update / delete | Boards, saved postings, comments, applications, tasks, saved searches, fact checks |
| Notifications and reminders | In-app notifications (welcome, board activity) with an unread count; tasks with due dates and "Due this week" on Home and the Tracker. The daily digest email was cut (#26). |
| SDLC and Agile | Issues, weekly sprints, contracts, CI, code review |
