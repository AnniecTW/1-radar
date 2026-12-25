# Redeploying Radar

The Azure web app that hosted the demo was shut down to stop hosting costs. Everything needed to bring it back is in this repository, apart from secret values, which were never committed. This guide rebuilds the site from scratch on Azure App Service. Any host that runs a Linux Docker container on port 8000 also works: skip the Azure-specific steps.

## What survives the shutdown, and what doesn't

| Piece | Where it lives | After the Azure web app is deleted |
| --- | --- | --- |
| Source, Dockerfile, migrations, workflow | This GitHub repository | Unchanged |
| Container images | GitHub Container Registry, `ghcr.io/anniectw/1-radar` (`:latest` and one tag per commit) | Unchanged. You can also rebuild from source |
| Database (PostgreSQL + PostGIS + pgvector) | Supabase | Unchanged, but a free Supabase project pauses after a week without traffic. See [Database](#database) |
| Uploaded images (event covers, logos, flyers) | Supabase Storage bucket | Unchanged |
| Content moderation | Azure AI Content Safety, a separate Azure resource | Unchanged, unless it is deleted with its resource group |
| App settings (secrets and configuration) | Only on the Azure web app | **Gone.** Re-create them from [Environment variables](#environment-variables) |
| Host name | `radar-e4hwb7gehye4gga2.westus-01.azurewebsites.net` | **Gone for good.** A new app gets a new name, so update everything listed in [Host name changes](#host-name-changes) |
| Publish profile (GitHub secret) | GitHub repository secrets | Invalid. Download a new one |
| Logs | App Service Log stream | Gone. Nothing in them is needed |

## Infrastructure requirements

| Resource | Requirement |
| --- | --- |
| Web host | Linux container, `linux/amd64`. 1 vCPU and 1.75 GB RAM (Azure App Service B1) were enough for the demo |
| Database | PostgreSQL with the `postgis` and `vector` (pgvector) extensions, reachable over SSL |
| File storage | An S3-compatible bucket with public read. Supabase Storage is what the code expects (see `SUPABASE_S3_*`) |
| AI | Cloudflare Workers AI account (search embeddings, Snap-a-Flyer). Optional: Azure AI Content Safety (Free F0) |
| Other | MapTiler key (maps). Optional: Google OAuth client (sign-in), SMTP account (emails) |
| GPU | None |

Azure for Students limits regions: when the demo was set up, East US was blocked by policy and North Central US had no B1 quota, so it ran in **West US**. The database is in Supabase `us-east-1`, so every query crosses the country (about 70 ms). If you can, put the app in the same region as the database.

## Build and run the image

The [Dockerfile](../Dockerfile) starts from `python:3.12-slim-bookworm`, installs `gdal-bin` (which brings GDAL, GEOS and PROJ, the libraries GeoDjango needs) and `binutils`, installs the pinned packages in [requirements.txt](../requirements.txt), and collects static files into the image (served by WhiteNoise). Gunicorn settings are in [gunicorn.conf.py](../gunicorn.conf.py): 2 workers, 4 threads, 60 s timeout, port `$PORT` (8000). Migrations are **not** run when the container starts.

Build and run locally (Docker Desktop, plain HTTP, your `.env`):

```sh
docker build --platform linux/amd64 -t radar .
docker run --rm -p 8000:8000 --env-file .env -e GDAL_LIBRARY_PATH= -e GEOS_LIBRARY_PATH= \
  -e SECURE_SSL_REDIRECT=0 -e ALLOWED_HOSTS=localhost radar
```

Then open http://localhost:8000/. `GDAL_LIBRARY_PATH` and `GEOS_LIBRARY_PATH` are blanked because a Mac `.env` points them at Homebrew paths that don't exist in the container.

Or use the last published image instead of building:

```sh
docker pull ghcr.io/anniectw/1-radar:latest
```

## Environment variables

Settings are read in [radar/settings/base.py](../radar/settings/base.py) and [radar/settings/production.py](../radar/settings/production.py). [.env.example](../.env.example) lists them for local development. The image already sets `DJANGO_SETTINGS_MODULE=radar.settings.production` and `PORT=8000`.

### Required

| Name | What it is |
| --- | --- |
| `DJANGO_SECRET_KEY` | Any long random string. A new one signs everyone out, which is fine |
| `DATABASE_URL` | Supabase **transaction pooler** URL (port `6543`), `postgres://...pooler.supabase.com:6543/postgres` |
| `ALLOWED_HOSTS` | The new host name, e.g. `<app-name>.azurewebsites.net`. Comma-separated for several. Read only by the production settings; without it they allow just `localhost`, so every request to the site gets "Bad Request (400)". It also sets the defaults of `CSRF_TRUSTED_ORIGINS` and `SITE_URL` |
| `SUPABASE_S3_ENDPOINT`, `SUPABASE_S3_REGION`, `SUPABASE_S3_ACCESS_KEY_ID`, `SUPABASE_S3_SECRET_ACCESS_KEY`, `SUPABASE_S3_BUCKET` | Supabase > Project Settings > Storage > S3 Connection. All five are needed, or uploads go to the container's disk and vanish on restart |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Cloudflare Workers AI. Without them search falls back to keywords and Snap-a-Flyer doesn't work |
| `MAPTILER_API_KEY` | Map tiles for Explore Map |

### Optional

| Name | Default | What it is |
| --- | --- | --- |
| `CSRF_TRUSTED_ORIGINS` | `https://` + each allowed host | Only needed for extra origins |
| `SITE_URL` | `https://` + first allowed host | Base of links in emails |
| `DB_CONN_MAX_AGE` | `60` | Seconds to keep the database connection open between requests. The demo used `600`. Production only: it overrides the `600` in `base.py`, so leaving it unset means 60 |
| `SECURE_SSL_REDIRECT` | `1` | Set `0` only to run the image over plain HTTP |
| `SECURE_HSTS_SECONDS` | `3600` | |
| `LOG_LEVEL` | `INFO` | |
| `CONTENT_SAFETY_ENDPOINT`, `CONTENT_SAFETY_KEY` | unset (moderation off) | Azure portal > Content Safety resource > Keys and Endpoint. Both are needed; with either missing, uploads and text are published without moderation, silently. The key is a secret. The older `AZURE_CONTENT_SAFETY_*` names also work |
| `CONTENT_SAFETY_BLOCK_SEVERITY`, `CONTENT_SAFETY_TIMEOUT` | `4`, `5` | |
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` | unset (button hidden) | Google Cloud Console > APIs & Services > Credentials |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | unset (emails only logged) | SMTP login, e.g. a Gmail app password. Without them verification emails are never delivered |
| `EMAIL_HOST`, `EMAIL_PORT`, `DEFAULT_FROM_EMAIL` | `smtp.gmail.com`, `587`, the SMTP user | |
| `CLOUDFLARE_EMBEDDING_MODEL`, `CLOUDFLARE_VISION_MODEL`, `CLOUDFLARE_TIMEOUT`, `CLOUDFLARE_SEMANTIC_MIN_SIMILARITY`, `FLYER_TIMEOUT`, `FLYER_DAILY_LIMIT` | see `base.py` | Changing the embedding model means re-embedding every event and interest |

### Azure platform settings

App Service reads these itself; the app never does. Other hosts don't need them.

| Name | Value | Why |
| --- | --- | --- |
| `WEBSITES_PORT` | `8000` | **Required.** Tells App Service which container port to send traffic to. Without it App Service guesses, and if the guess is wrong the container is restarted as unhealthy |
| `WEBSITES_ENABLE_APP_SERVICE_STORAGE` | `false` | Keeps App Service from mounting its persistent `/home` share into the container. The app stores nothing on disk (uploads go to Supabase), so it isn't needed. The portal adds it as `false` when it creates a container app |

### Set by the image, not by you

`DJANGO_SETTINGS_MODULE=radar.settings.production` and `PORT=8000` come from the Dockerfile. Change `PORT` only together with `WEBSITES_PORT`.

### Local `.env` versus the deployed site

Locally the development settings ignore `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `DB_CONN_MAX_AGE`, `SECURE_*` and `LOG_LEVEL`, so they don't belong in `.env`. On the deployed site, don't set `GDAL_LIBRARY_PATH` or `GEOS_LIBRARY_PATH`: the container finds the libraries by itself. Give each name only once in a `.env` file: with a duplicate, the last line wins and the earlier one is silently ignored. Use a different `DJANGO_SECRET_KEY` on the deployed site than on your computer.

### Checklist before shutting the web app down

The deployed site had these settings that no local `.env` has. Record their values in a password manager first (web app > Settings > Environment variables > App settings > Show values):

| Name | Kind | Secret |
| --- | --- | --- |
| `CONTENT_SAFETY_ENDPOINT` | App, optional | No (but tied to a specific Azure resource) |
| `CONTENT_SAFETY_KEY` | App, optional | **Yes** |
| `DB_CONN_MAX_AGE` | App, optional (production) | No |
| `ALLOWED_HOSTS` | App, required (production) | No. It holds the old host name, which a new app won't have |
| `WEBSITES_ENABLE_APP_SERVICE_STORAGE` | Azure platform | No |
| `WEBSITES_PORT` | Azure platform, required | No |

Also record the production values of the settings that a local `.env` does have (`DJANGO_SECRET_KEY`, `DATABASE_URL`, `SUPABASE_S3_*`, `CLOUDFLARE_*`, `MAPTILER_API_KEY`, `GOOGLE_OAUTH_*`, `EMAIL_*`): they may differ from your local ones.

### Back up and restore App settings (Advanced edit)

The portal can show every App setting as one JSON array, which is the easiest way to keep a full copy. The copy holds secret values, so it goes in `azure-appsettings.backup.json` at the repository root. That file is listed in `.gitignore` and `.dockerignore`, so Git never tracks it and `docker build` never copies it into an image. Never paste it into `.env`, an issue, a chat or a pull request.

**Back up**

1. Azure portal > App Services > the web app > Settings > **Environment variables** > **App settings** tab.
2. Click **Advanced edit**. A JSON array opens, one object per setting: `{ "name": "...", "value": "...", "slotSetting": false }`.
3. Select all of it and copy it. Don't change anything, and close the panel with **Cancel**, not **OK**.
4. Replace the contents of `azure-appsettings.backup.json` (which starts as `[]`) with the copied JSON and save.
5. Check that it is still ignored and that the JSON is valid, without printing any values:

   ```sh
   git check-ignore -v azure-appsettings.backup.json   # must print the .gitignore line
   git status --short --ignored azure-appsettings.backup.json   # must show "!!"
   python -c "import json; print(len(json.load(open('azure-appsettings.backup.json'))), 'settings')"
   ```

   The count should match the number of rows in the App settings tab.
6. Also do the same on the **Connection strings** tab (its own Advanced edit) if it has any entries; it was expected to be empty.
7. Put a copy of the file in a password manager or other encrypted storage. The repository folder is not a backup: deleting or re-cloning it loses the file.

**Restore** (on the new web app)

1. Edit the backup before pasting:
   - Change `ALLOWED_HOSTS` (and `SITE_URL` / `CSRF_TRUSTED_ORIGINS` if present) to the new host name.
   - Drop settings Azure manages itself, if present: anything starting with `APPINSIGHTS_`, `APPLICATIONINSIGHTS_`, `ApplicationInsightsAgent_`, `XDT_` or `DOCKER_REGISTRY_SERVER_` (registry credentials are set in Deployment Center instead).
   - If the database or Content Safety resource was replaced, update `DATABASE_URL` or `CONTENT_SAFETY_*`.
2. New web app > Settings > Environment variables > App settings > **Advanced edit**. The array there already has a few settings Azure created (such as `WEBSITES_ENABLE_APP_SERVICE_STORAGE`). Replace the whole array with the edited backup, keeping one entry per name.
3. Click **OK**, then **Apply** at the bottom of the page, and confirm. The app restarts with the new settings.
4. Check the App settings tab lists every expected name, then follow [Verify the deployment](#verify-the-deployment).

Delete `azure-appsettings.backup.json` from your computer once the values are safely in a password manager and the new site works, or keep it only on an encrypted disk.

### GitHub Actions settings

[.github/workflows/deploy.yml](../.github/workflows/deploy.yml) runs on every push to `main` (and by hand from the Actions tab). It always builds the image and pushes it to GHCR with the built-in `GITHUB_TOKEN`. It deploys only when both of these exist (repository Settings > Secrets and variables > Actions):

| Kind | Name | Value |
| --- | --- | --- |
| Variable | `AZURE_WEBAPP_NAME` | The web app's name |
| Secret | `AZURE_WEBAPP_PUBLISH_PROFILE` | The web app's publish profile XML |

While the site is shut down, leave `AZURE_WEBAPP_NAME` unset (or delete the secret) so pushes to `main` only build.

## Database

The schema is entirely in Django migrations (`apps/*/migrations/`). The `vector` extension is created by the first interests migration; `postgis` is created by GeoDjango when `migrate` first connects, but on Supabase it is safer to enable both first (Database > Extensions, or `create extension if not exists postgis; create extension if not exists vector;`).

### Existing Supabase project

If the project still exists, nothing needs to be set up: tables, data and the storage bucket are all there.

- **Paused project:** a free Supabase project pauses after about a week with no traffic. Restore it from the Supabase dashboard (project page > Restore). Paused projects can only be restored for a limited time (90 days when this was written), so take a backup before shutting the site down and keep it somewhere safe.
- **Backup** (needs PostgreSQL client tools matching the server's major version; use the *session* pooler or direct connection, not the transaction pooler):

  ```sh
  pg_dump "$DIRECT_DATABASE_URL" --format=custom --no-owner --no-privileges -f radar-$(date +%F).dump
  ```

  Also download the storage bucket (Supabase > Storage > the bucket), or copy it with any S3 tool and the `SUPABASE_S3_*` keys.

### New database

1. Create a PostgreSQL database with PostGIS and pgvector (a new Supabase project works). Enable both extensions.
2. Either restore a backup:

   ```sh
   pg_restore --no-owner --no-privileges -d "$DIRECT_DATABASE_URL" radar-YYYY-MM-DD.dump
   ```

   or start empty, from your computer with `.env` pointing at the new database:

   ```sh
   python manage.py migrate
   python manage.py createsuperuser
   # Demo data (never against a database with real users):
   python manage.py seed_mock_data --confirm
   python manage.py seed_profile_demo --confirm
   python manage.py seed_host_demo --confirm
   python manage.py seed_map_demo --confirm
   python manage.py seed_review_demo --confirm
   ```

   `migrate` embeds interests through Cloudflare, so set the Cloudflare keys first (or run `python manage.py embed_interests` afterwards). Run `python manage.py rebuild_event_embeddings` if events end up without embeddings. See the README for `seed_campus_buildings`.
3. Create a **public** storage bucket and its S3 access keys, and set the five `SUPABASE_S3_*` values. Images referenced by a restored database must be copied into the new bucket under the same paths, or they show as broken.

### Migrations after redeploying

Migrations never run on deploy. Run `python manage.py migrate` from a checkout of `main`, with `DATABASE_URL` pointing at the production database, whenever a merge adds a migration.

## Azure: create the resources and deploy

You can do this in the portal or with the Azure CLI (`az login` first). Names below are examples; web app names are global, so `radar` may be taken.

```sh
az group create --name Radar --location westus
az appservice plan create --resource-group Radar --name radar-plan --location westus --is-linux --sku B1
az webapp create --resource-group Radar --plan radar-plan --name <app-name> \
  --container-image-name ghcr.io/anniectw/1-radar:latest
```

If the GHCR package is private, also pass `--container-registry-url https://ghcr.io --container-registry-user <github-user> --container-registry-password <token with read:packages>`. A public package needs none of these.

Then:

1. **App settings.** Paste them from the backup (see [Back up and restore App settings](#back-up-and-restore-app-settings-advanced-edit)), or set the variables from [Required](#required) and any optional ones, in the portal (web app > Settings > Environment variables > App settings) or with
   `az webapp config appsettings set -g Radar -n <app-name> --settings WEBSITES_PORT=8000 ALLOWED_HOSTS=<app-name>.azurewebsites.net ...`.
   Typing secrets on the command line leaves them in your shell history; the portal avoids that.
2. **General settings** (Settings > Configuration): Always On **on** (B1 supports it; otherwise the first visit after idle waits for a cold start), HTTPS Only **on**.
3. **Logs:** App Service logs > Application logging: File System, so the Log stream shows Gunicorn output.
4. **Publish profile for GitHub Actions.** In Configuration > General settings turn on **SCM Basic Auth Publishing Credentials** (new apps have it off, and the publish profile doesn't work without it). Then Overview > Download publish profile, and paste the whole file into the repository secret `AZURE_WEBAPP_PUBLISH_PROFILE`. Set the repository variable `AZURE_WEBAPP_NAME` to `<app-name>`.
5. **Deploy:** Actions tab > Deploy to Azure > Run workflow on `main` (or push to `main`). It builds, pushes and points the web app at the new image.

### Host name changes

A new web app has a new host name. Update:

- `ALLOWED_HOSTS` (and `SITE_URL` / `CSRF_TRUSTED_ORIGINS` if you set them) on the web app.
- Google Cloud Console > Credentials > the OAuth client: add `https://<new-host>/accounts/google/callback/` as an authorized redirect URI.
- MapTiler > the API key's allowed HTTP origins: add the new host, or the map stays blank.
- The demo address in [DEPLOYMENT.md](../DEPLOYMENT.md) and the README.

## Verify the deployment

1. Actions tab: the latest "Deploy to Azure" run is green, including the deploy step.
2. Web app > Log stream: Gunicorn reports `Booting worker` twice and no tracebacks.
3. `curl -I https://<new-host>/` returns `200` (or a `302` to sign in), and `http://` redirects to `https://`.
4. In a browser:
   - The home page loads with CSS and images (static files and Supabase Storage).
   - Sign in, and Sign in with Google if configured.
   - Search for something descriptive and get relevant events (Cloudflare embeddings work; keyword-only results mean the Cloudflare keys are missing).
   - Explore Map shows tiles and pins (MapTiler key and its allowed origins).
   - Create a test event with a cover image; the image URL is on `supabase.co` (not `/media/`). Then delete the event.
   - Snap-a-Flyer reads a flyer (Cloudflare vision model), if you want to check it.
   - Sign up with a new email and receive the verification email, if SMTP is configured.
5. Restart the web app once and confirm the test cover image (if kept) still loads.
6. `/admin/` opens for the superuser.

## Shutting it down again

1. Back up the database and storage bucket (see [Database](#database)).
2. Back up the web app's App settings to `azure-appsettings.backup.json` (see [Back up and restore App settings](#back-up-and-restore-app-settings-advanced-edit)), and keep a copy in a password manager.
3. Remove the repository variable `AZURE_WEBAPP_NAME` (and the secret `AZURE_WEBAPP_PUBLISH_PROFILE`), so pushes to `main` only build.
4. Delete the web app and the App Service plan. Deleting the web app alone does not stop the plan's charges. Check the resource group for anything else that bills (Application Insights, Content Safety) before deleting the group.
