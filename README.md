<div align="center">

<img src="doc/banner.svg" alt="Radar: find and host campus events in one place" width="100%">

# Radar

### Find and host campus events in one place

![Python](https://img.shields.io/badge/Python-3.13-102A4C?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-6.1-102A4C?logo=django&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-PostGIS%20%2B%20pgvector-102A4C?logo=postgresql&logoColor=white)
![AI](https://img.shields.io/badge/AI%20search-Cloudflare%20Workers%20AI-C65024?logo=cloudflare&logoColor=white)

[P2-A4 Guide](#where-to-find-each-part-p2-a4) | [About](#about-radar) | [Features](#main-features) | [Why Radar](#why-radar) | [Install](#installation) | [Environment](#configure-environment-variables) | [Database](#set-up-the-database) | [Run](#run-the-application) | [AI](#use-the-ai-functionality) | [Deployment](#deployment)

</div>

## Where to find each part (P2-A4)

| Part | Where |
| --- | --- |
| 1. Product scope and user experience | [About Radar](#about-radar), [Main features](#main-features), [Why Radar](#why-radar) and [PRODUCT_SCOPE.md](PRODUCT_SCOPE.md) |
| 2. Django application | [radar/](radar/), [apps/](apps/) and [templates/](templates/). Try the workflow below |
| 3. AI integration | [README_AI.md](README_AI.md), and [Use the AI functionality](#use-the-ai-functionality) to try it |
| 4. Evaluation, testing and improvement | [EVALUATION.md](EVALUATION.md) |
| 5. Deployment, cost and production readiness | [DEPLOYMENT.md](DEPLOYMENT.md) |
| 6. Documentation and reproducibility | This README: [Install](#installation), [Database](#set-up-the-database), [Run](#run-the-application). Progress by team member is in [ROADMAP.md](ROADMAP.md) |

**Database-backed workflow to try:** sign in as `alex.chen@demo.example.edu` → **Create Event** → fill in the form and select **Publish** → the event appears on the home page. Then sign in as `profile-demo-host@demo.example.edu`, open the event and **RSVP**. The RSVP shows up on that user's Profile and in Alex's **My Dashboard → Analytics**.

## About Radar

**Startup name:** Radar

**Problem being solved:** Campus events are scattered across flyers, Instagram, group chats, email lists and department sites, so students miss events they would enjoy. Hosts have to post the same event in many places, and they can't easily tell whether it worked, because attendance is tracked on paper or not at all.

**Target users:**

- **Students** who want to find events, meet people or keep up with clubs they like
- **Student organizations (RSOs)** that promote events and need to report turnout
- **Campus staff and departments** that run events and need capacity limits and attendance records

**Core value proposition:** One place to find and host campus events. Students search in plain language and see what's happening nearby, without checking a dozen channels. Hosts publish once, then see who's coming and how the event performed.

## Main features

**For students**

- Browse upcoming events on the home page, with keyword search and category filters
- **AI search:** describe what you want in plain language, such as "a relaxed event this weekend"
- Explore Map: find events by location, with date, category and price filters
- Event pages with RSVP, waitlist and cancel; drop-in events use "Interested", and paid events link to the host's ticket page
- **Add to calendar:** download any event as an `.ics` file for Apple Calendar, Google Calendar (import on a computer) or Outlook
- Save and like events, and follow organizations
- **My Week:** set your free times and a weekly goal, get a week of suggested events you can change, and export it to your calendar as an `.ics` file
- A Profile page with upcoming RSVPs, saved events, followed organizations, past events and attendance
- Preferences for interests, notifications and account settings
- A notification center for RSVP, waitlist and event updates
- Report an event to platform staff. Hosts never see who reported it
- Sign up, email verification, interest onboarding and password reset

**For hosts**

- Create Event: a manual form with draft and publish, map pin, cover image, an optional schedule (agenda), and RSVP, drop-in or paid options
- **Snap a flyer (AI):** upload a photo of a flyer and the Create Event form fills itself in, with uncertain fields highlighted for review
- My Dashboard: upcoming events, drafts, past events and check-in assignments, plus edit, publish and cancel
- Check-in mode: hosts and check-in staff scan attendees' QR tickets with a phone camera, or check them in by hand, with a live count
- Event analytics: views, likes, saves, RSVPs, attendance rate, a funnel, charts, traffic sources and audience breakdown, plus attendee CSV export
- Organization profiles with Owner, Admin and Check-in Staff roles, and a verified badge that Radar admins approve

**For platform staff**

- Review reported events: dismiss the reports, unpublish the event, or also suspend its host
- An unpublished event goes back up only after the host edits it and staff approve the changes
- Once an event has been public, deleting its draft only hides it. Its reports, RSVPs and check-ins are kept, and only staff can still see it

## Why Radar

Students can already find events on Instagram, in group chats, on campus calendars and on ticketing sites. Radar doesn't replace all of them. It's for people who want campus events in one place, from finding one to showing up.

| Alternative                            | Where it falls short                                                                   | Why someone might prefer Radar                                               |
| -------------------------------------- | -------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| Instagram and group chats              | You mostly see accounts and chats you already follow, and posts get buried             | Browse all campus events by date, category and location                      |
| Campus and department calendars        | Good for listings, but spread across sites and usually not built around your interests | One searchable place, with plain-language AI search                          |
| Eventbrite and general ticketing sites | Built for selling tickets to any event, not for campus life                            | Free RSVPs and waitlists, campus-only events, verified student organizations |
| Google Forms and spreadsheets          | Hosts build sign-ups by hand and track results themselves                              | Capacity, waitlists and analytics are built in, with attendee export         |

**What sets Radar apart:**

- **Find events by meaning:** search for "a relaxed event this weekend" instead of guessing keywords.
- **See what's nearby:** a campus map with date, category and price filters.
- **One flow for students and hosts:** the event a host publishes is the one students find, RSVP to and save, and the host sees the results.
- **Campus trust:** verified organizations and campus-only events.

## Built with

Django 6.1 and Python 3.13 · PostgreSQL with PostGIS and pgvector (hosted on Supabase) · Supabase Storage for images · Cloudflare Workers AI for embeddings and flyer reading · Azure AI Content Safety for moderation · Azure App Service for hosting · MapTiler and Leaflet for maps

## Installation

These steps are written for and tested on macOS with Apple Silicon. On other systems, install GDAL and GEOS with your package manager, then set `GDAL_LIBRARY_PATH` and `GEOS_LIBRARY_PATH` in `.env` to the location of those libraries.

1. Install Python 3.13 and GDAL, which Django's map features need:

   ```sh
   brew install gdal python@3.13
   ```

   Use the Apple Silicon Homebrew (`which brew` should print `/opt/homebrew/bin/brew`). The older Intel Homebrew in `/usr/local` builds GDAL from source, which takes hours.

2. Get the code:

   ```sh
   git clone -b first-draft https://github.com/AnniecTW/1-radar.git
   cd 1-radar
   ```

## Install dependencies

Create a virtual environment, then install the packages listed in `requirements.txt`:

```sh
/opt/homebrew/bin/python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

The remaining commands assume the virtual environment is active. Run `pip install -r requirements.txt` again whenever you pull changes to that file.

## Configure environment variables

Settings and secrets live in a `.env` file in the same folder as `manage.py`. Git ignores this file, so never commit it, and share real values privately rather than in a group chat.

```sh
cp .env.example .env
```

Generate a Django secret key and paste it after `DJANGO_SECRET_KEY=`:

```sh
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

| Variable                                                                                                                         | Needed for                                                | Required?                                                                                             |
| -------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `DJANGO_SECRET_KEY`                                                                                                              | Django security                                           | Yes                                                                                                   |
| `DATABASE_URL`                                                                                                                   | PostgreSQL connection string                              | Yes                                                                                                   |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | AI search and Snap a flyer | For AI; otherwise search falls back to keywords and flyers open an empty form |
| `CONTENT_SAFETY_ENDPOINT`, `CONTENT_SAFETY_KEY` | Content moderation (Azure AI Content Safety, free F0 tier) | Optional; without both, moderation is skipped |
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` | Sign in with Google | Optional; without them, only email sign-in is offered |
| `MAPTILER_API_KEY`                                                                                                               | Explore Map tiles ([free key](https://www.maptiler.com/)) | For the map; otherwise it shows "Map unavailable"                                                     |
| `SUPABASE_S3_ENDPOINT`, `SUPABASE_S3_REGION`, `SUPABASE_S3_ACCESS_KEY_ID`, `SUPABASE_S3_SECRET_ACCESS_KEY`, `SUPABASE_S3_BUCKET` | Shared image uploads                                      | Optional; without all five, uploads stay in `media/` on your computer and other people can't see them |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`                                                                                         | Sending real emails                                       | Optional; otherwise emails print in the terminal running the server                                   |
| `EMAIL_HOST`, `EMAIL_PORT`, `DEFAULT_FROM_EMAIL`                                                                                 | Other email providers                                     | Optional; default to Gmail's server and `EMAIL_HOST_USER`                                             |
| `GDAL_LIBRARY_PATH`, `GEOS_LIBRARY_PATH`                                                                                         | Map libraries in a non-Homebrew location                  | Optional                                                                                              |
| `CLOUDFLARE_EMBEDDING_MODEL`, `CLOUDFLARE_TIMEOUT`, `CLOUDFLARE_SEMANTIC_MIN_SIMILARITY`                                         | Tuning AI search                                          | Optional                                                                                              |

The server reads `.env` only when it starts, so restart it after any change.

**Image uploads:** in Supabase, create a public Storage bucket, then copy the endpoint and region and create an access key under Project Settings → Storage → S3 Connection. Bucket names are case-sensitive.

**Real emails with Gmail:** turn on 2-Step Verification and create an App Password (Google Account → Security → App passwords). Your normal password will not work.

## Set up the database

Radar needs PostgreSQL with the PostGIS and pgvector extensions, and a connection that supports SSL. Choose one option.

> **For the instructor:** we can send a ready-to-use `.env` privately (by email or Canvas message) on request. It connects to the shared demo database, which already has the demo data and AI search, so Option A needs no extra setup. Without it, Option B works with any free Supabase project.

**Option A: use the team's shared database.** Ask a teammate for the `DATABASE_URL` and add it to `.env`. Its tables and demo data already exist, and everyone sees the same data. After pulling new code, run `python manage.py migrate` to apply any new migrations.

**Option B: use your own database**, such as a free Supabase project. Add its connection string to `.env` as `DATABASE_URL`, then create the tables and, optionally, the demo data, in this order:

```sh
python manage.py migrate
python manage.py seed_mock_data --confirm
python manage.py seed_profile_demo --confirm
python manage.py seed_host_demo --confirm
python manage.py seed_map_demo --confirm
```

The seed commands write demo users, organizations, events and activity, so they need `--confirm`. Don't run them against a production database. Each one is safe to re-run, but `seed_host_demo` replaces its earlier data, including any changes you made to its events. To delete that data, run `python manage.py seed_host_demo --confirm --remove`.

`seed_map_demo` dates its events from the day you run it, so after about a week they are in the past and Explore Map looks nearly empty. Re-run it to refresh them.

When you change a model, pull first so two people don't create conflicting migrations, then run `makemigrations`, commit the migration file, and run `migrate`.

## Run the application

```sh
python manage.py runserver
```

Open http://127.0.0.1:8000/. If port 8000 is taken, run `python manage.py runserver 8001` and use that port instead.

**Demo accounts** (development only; password `RadarDemo-Only-2026!`). The shared database already has them. On your own database, run the seed commands above first.

| Email                                                                      | Use it to see                                                                             |
| -------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| `alex.chen@demo.example.edu`                                               | A filled-in Profile, plus My Dashboard and analytics as the owner of a demo club          |
| `profile-demo-host@demo.example.edu`                                       | Another host, useful for testing as a visitor to Alex's events                            |
| `owner@`, `admin@`, `checkin@`, `attendee1@`, `attendee2@demo.example.edu` | Club roles: owner, admin, check-in staff and attendees. They start at interest onboarding |

Open **My Dashboard → Analytics** on _Halloween Hack Night_ to see an event with full data.

To open the admin site at `/admin/`, create an account with `python manage.py createsuperuser`.

## Use the AI functionality

Radar uses AI in four places: **AI search**, **Recommended for you**, **Snap a flyer** and content moderation. This section starts with AI search, which finds events by meaning instead of exact words. For example, "somewhere to meet people and unwind" can find a social event even if those words aren't in its description.

**How it works:** Radar turns each event's title, description, categories, location and price into a 384-dimension embedding with Cloudflare Workers AI (`@cf/baai/bge-small-en-v1.5`), and stores it in PostgreSQL with pgvector. A search embeds your query the same way, then ranks events by cosine similarity and leaves out weak matches (below `0.58` by default).

**To set it up:**

1. Add `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` to `.env` and restart the server. The token needs permission to use Workers AI.
2. Check the connection. This makes one Cloudflare call:

   ```sh
   python manage.py smoke_check_embeddings
   ```

3. Create embeddings for existing events. The shared database already has them, so this is only needed for a new database. It prints any failed events and is safe to re-run. Add `--force` to rebuild all, or `--all` to include drafts and ended events.

   ```sh
   python manage.py rebuild_event_embeddings
   ```

**To use it:**

1. Use the search box in the top bar, signed in or signed out. It appears on every page except Explore Map, whose top bar searches the map by keyword only.
2. Turn on the **AI** switch next to the search box. Hover over it for a tip.
3. Type a phrase such as `a relaxed event this weekend` and search. You land on the home page, and the results appear in its browse section.

New and edited events get embeddings automatically when their searchable text changes. If Cloudflare is unavailable or the keys are missing, the page says "AI search is temporarily unavailable" and shows keyword matches instead, and saving events still works. Each AI search makes one call to Cloudflare, which has usage limits.

**Search log:** every homepage search, AI or keyword, is saved to `SearchQueryLog` (Django admin → Search query logs) to find searches that come up empty and to tune AI search. Rows never record who searched, email addresses and long numbers are blanked out, and rows older than 180 days are deleted (searching prunes at most once an hour; `python manage.py prune_search_logs` does it on demand). Each row stores the mode, whether AI search fell back to keywords, the shown event IDs with their similarity, and the first result opened.

**Staff analytics:** staff accounts get Staff Analytics in the sidebar, with Search, Recommendations and Reports tabs. Search and Recommendations share the period and data filters. `/analytics/search/` charts the search log: searches per day by outcome, Cloudflare calls, response time, fallbacks, top and empty searches, and clicks. Filter by period and by real or simulated searches.

- `python manage.py evaluate_search` scores AI search against keyword search (precision, recall and more) on labelled test searches and events in `apps/search/eval_data/`. Nothing stays in the database except the scores. Embeddings are cached in `embedding_cache.json`, so only the first run calls Cloudflare.
- `python manage.py replay_search_traffic --confirm` logs about 150 mock searches, flagged as simulated, so the dashboard has data before there are real users. `--url https://<site>` sends them to a running site instead; `--clear` removes earlier simulated searches.

`/analytics/recommendations/` charts "Recommended for you" from the impression log: cards shown and clicked per day, click-through by position, reason and score, which score parts go with clicks, "Not interested" by category, and time to rank a row.

- `python manage.py evaluate_recommendations` scores the recommender for 16 made-up students (`apps/discovery/eval_data/personas.json`) over the same test events as `evaluate_search`, against two simple rules (chosen categories, and soonest first). It also hides each RSVP or save in turn and checks whether that event comes back in the top 10. Nothing stays in the database except the scores; it shares the embedding cache.
- `python manage.py replay_recommendation_traffic --confirm` creates made-up students (inactive, usernames starting `rec-sim-`) who only pick categories, runs the real recommender for them over the last 14 days, and logs simulated clicks and dismissals. `--clear` deletes them and everything they logged.

### Recommendations

"Recommended for you" on the home page ranks upcoming events for each signed-in user. It averages the embeddings of the events they checked into, RSVP'd to, saved, liked or viewed, together with the interests they chose, and scores events by similarity to that average (stretched per user, so their closest upcoming event counts 1 and the furthest 0), followed organizations, popularity, distance and how soon they start. Ranking uses only stored embeddings, so it makes no Cloudflare calls.

**Setup:** nothing to do on the shared database, where every interest already has an embedding. Each is built from the interest's internal description, which users never see. Adding or rewording an interest in the Django admin (where a description is required) re-embeds it on save, and a fresh database gets descriptions and embeddings from `migrate` and `seed_mock_data`. Tests never call Cloudflare for this. If an interest ends up without an embedding, for example because Cloudflare was down when it was saved, fill in the missing ones (add `--force` to rebuild all):

```sh
python manage.py embed_interests
```

**To use it:** sign in, pick interests on `/preferences/`, and save, like or RSVP to a few events; each Recommended card then says why it was picked. **Share location** on the banner (or **Use my location** in the Recommended heading, after **Not now** or a blocked prompt) ranks nearby events higher, and the Explore Map, its crosshair and its 15-minute walk filter use the same location. Only an approximate location (about 500 m) is kept, in a cookie on the device for six hours, never in the database. **Don't ask again** on the banner or **Don't use my location** on Account & privacy turns it off everywhere.

**Not interested:** the eye-off button on a Recommended card hides the event until it ends, with **Undo** for about 8 seconds, and ranks similar events lower. The penalty starts at 0.75 similarity and reaches 0.2 (scores top out around 1) at 0.90, where repeats of a series sit; it takes the biggest penalty across dismissals, not the sum, and fades with a 30-day half-life. Dismissing also cancels that event's earlier views, likes and cancelled RSVPs (later ones count again); saves, RSVPs and check-ins always count.

**Clear recommendation history:** on Account & privacy, after a confirm dialog. Recommendations ignore all activity and "Not interested" marks from before the reset and start over from interests and followed organizations. Nothing is deleted (only the reset time is saved in the profile's settings), and **Undo** puts the previous reset back for 10 minutes.

**Pruning:** each card shown is logged to `RecommendationImpression` for click-through rates. Rows older than 180 days are deleted, except "Not interested" rows for events that haven't ended. The home page prunes the signed-in user's rows as it logs new ones; to prune everyone's, run this by hand or on a schedule (`--days` sets the cutoff):

```sh
python manage.py prune_recommendation_impressions
```

### My Week

`/my-week/` (sidebar: **My Week**) plans this week or next week, Monday to Sunday in campus time. The first visit asks for free times (morning, afternoon or evening on each day), events per week and hours per week, then fills the week. Interests come from Preferences.

- **On the calendar:** events the user hosts, is going to or is waitlisted for always show and can't be removed here; cancelling the RSVP takes one off. Events they add are "In my plan", which is not an RSVP. Overlaps get an orange border and events outside their free time are striped, but neither is blocked.
- **More for you:** this week's events that haven't started, ranked with the same scoring as Recommended for you (without its 10-event and category caps, and without logging impressions). Saved and "Interested" events stay in; hosted, going, waitlisted, checked-in and "Not interested" ones don't. Events that fit the user's free time come first, and an event repeated on several dates shows once.
- **Fill open spots:** adds the best suggestions that fit the free time, overlap nothing and keep both weekly limits. It never removes anything and never adds back an event the user removed.
- **Export week (.ics):** one file with everything on the calendar, for Apple Calendar, Google Calendar (import on a computer) or Outlook. Times are in UTC and each event keeps the same UID, so importing again updates events instead of copying them. The file doesn't update itself after download.

Preferences are stored in `PlannerPreference` and planned or removed events in `PlanItem` (`apps/planner`). The week of an event comes from its start time, so a rescheduled event moves on its own.

### Snap a flyer

Snap a flyer reads an event flyer with a vision model (`@cf/moondream/moondream3.1-9B-A2B` on Cloudflare Workers AI) and fills in the Create Event form. It uses the same `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` as AI search.

1. Load the campus buildings once, so flyer locations like "SDRP", "ECEB" or "Smith Music Hall" land on the right building. This looks up about 25 addresses with MapTiler (`MAPTILER_API_KEY`) and is safe to run again:

   ```sh
   python manage.py seed_campus_buildings --dry-run
   python manage.py seed_campus_buildings
   ```

2. Check the connection with a flyer photo. This makes one Cloudflare call per image and saves nothing:

   ```sh
   python manage.py extract_flyer path/to/flyer.jpg
   ```

3. Sign in as a campus-verified user, open **Create Event**, and select **Snap a flyer**. A pop-up opens on the same page.
4. Drop a JPG, PNG or WebP photo (up to 10 MB) into it, or select the box to take or choose one, then select **Read flyer**. After a few seconds the Create Event form opens, filled in from the flyer, with the flyer beside it. Red fields weren't on the flyer; amber fields need a check.
5. Fix anything that's wrong, then save a draft or publish. Nothing is published until you select Publish.

Each user can read 10 flyers per 24 hours (`FLYER_DAILY_LIMIT`). If Cloudflare is unavailable or the model can't read the flyer, the form opens empty with the flyer attached as the cover image. See [README_AI.md](README_AI.md) for how it works.

**On a deployed server:** add both Cloudflare values as server secrets, reload the app, and make sure the server can reach `api.cloudflare.com` over HTTPS.

## Run the tests

```sh
python manage.py test
```

Tests create a temporary database, so your `DATABASE_URL` user needs permission to create databases. Through the Supabase pooler, add `--keepdb` (`python manage.py test --keepdb`): otherwise the tests pass but deleting the temporary database fails with "is being accessed by other users", because the pooler keeps a connection to it open. To run only the AI search tests:

```sh
python manage.py test apps.events.tests.test_semantic_search
```

To run only the Snap a flyer tests (the model call is mocked, so no Cloudflare keys are needed):

```sh
python manage.py test apps.flyers
```

To run only the recommendation tests (Cloudflare is mocked here too):

```sh
python manage.py test apps.discovery
```

The rule tests in `apps.discovery.tests.test_recommendation_rules` (weights, decay, category cap, reasons) need no database at all, so they run even without permission to create one.

## Deployment

The demo runs on Azure App Service from the Docker image in [Dockerfile](Dockerfile), with production settings in [radar/settings/production.py](radar/settings/production.py). Things to know when work on `main`:

- **Every push to `main` redeploys the demo**, about 5–10 minutes later ([.github/workflows/deploy.yml](.github/workflows/deploy.yml)). If the build fails, nothing is deployed. If the new version builds but crashes on start, the demo is down until it's fixed, so check the **Actions** tab after you merge.
- **The demo uses the shared Supabase database.** What you create while developing shows up on the demo, and the other way round. Delete test events and accounts you don't want graders to see.
- **Migrations are not applied on deploy.** Run `python manage.py migrate` yourself after the code is merged to `main`, never from an unmerged branch. Only add nullable columns or columns with defaults, so the demo keeps working before and after.
- **New Python packages go in `requirements.txt`, pinned to a version,** or the demo crashes on start. A package that needs a system library also needs it in the Dockerfile.
- **A new setting read from the environment** needs a value on Azure too.
- **`DEBUG` is off on the demo,** so errors show a plain "Server Error (500)" page. The traceback is in Azure's log stream.
- **Changed CSS or JS:** bump the `?v=N` on its tag in the template, as we already do, or browsers keep the old file.

To try the production image on your computer (Docker Desktop, plain HTTP, your `.env`):

```sh
docker build -t radar .
docker run --rm -p 8000:8000 --env-file .env -e GDAL_LIBRARY_PATH= -e GEOS_LIBRARY_PATH= \
  -e SECURE_SSL_REDIRECT=0 -e ALLOWED_HOSTS=localhost radar
```
