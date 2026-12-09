# Radar: Deployment, Cost and Production Readiness

## Deployment

Radar runs at **https://radar-e4hwb7gehye4gga2.westus-01.azurewebsites.net/**.

- **Web app:** Azure App Service, Linux B1 (1 vCPU, 1.75 GB RAM), West US. Gunicorn runs 2 workers with 4 threads each.
- **Deploys:** every push to `main` builds a Docker image in GitHub Actions, pushes it to GitHub Container Registry and deploys it to App Service ([.github/workflows/deploy.yml](.github/workflows/deploy.yml)).
- **Database:** PostgreSQL with PostGIS and pgvector on Supabase. Images go to Supabase Storage.
- **Outside services:** Cloudflare Workers AI (search embeddings and flyer reading), Azure AI Content Safety (moderation), MapTiler (maps), Google (sign-in).

How to work with it is in the README under [Deployment](README.md#deployment).

## Infrastructure requirements

| Resource | What Radar needs |
| --- | --- |
| CPU and RAM | 1 vCPU and 1.75 GB are enough for the demo. Requests mostly wait on the database and AI APIs, since no model runs on our server |
| GPU | None. All AI runs on hosted APIs |
| Storage | The database is 27 MB with 72 events and 114 accounts. An event's embedding is 384 numbers, about 1.5 KB. Images are in Supabase Storage |
| Database | PostgreSQL with the PostGIS and pgvector extensions |
| AI inference | Cloudflare Workers AI for BGE small and Moondream 3.1. Azure AI Content Safety on its free tier |

## Cost comparison: hosted AI API vs self-hosted

Prices are list prices in December 2026. Usage assumes the 10,000-user day described below: 30,000 AI searches and 200 flyers a day.

| Factor | Hosted AI API (what we use) | Self-hosted models |
| --- | --- | --- |
| Hardware | Nothing beyond the web server | BGE small can run on the web server's CPU, but needs PyTorch and about 1 GB more RAM. Moondream (9B parameters) needs a GPU, such as an Azure NC4as T4 v3 |
| Estimated monthly cost | About **$0**. 30,000 searches use about 550 Neurons a day and 200 flyers about 7,600, inside Cloudflare's free 10,000 Neurons a day. Past that it's $0.011 per 1,000 Neurons | About **$384** for the GPU VM if it runs all the time ($0.526 an hour), plus a bigger web server |
| Latency | Each search waits for a network round trip (median 0.26 s). Flyers take 2–5 s | No network trip for search. Flyer speed depends on the GPU (not measured) |
| Maintenance | None for the models. Cloudflare can retire a model, which would mean switching and re-embedding every event | We install, update and monitor the model servers and GPU drivers, and the Docker image gets much bigger |
| Scalability | Cloudflare scales with use, and we pay per call | We add GPUs ourselves and pay for them even when idle |
| Privacy | Search text and flyer images go to Cloudflare. Recommendations send nothing | Everything stays on our servers |

At Radar's size the hosted API is clearly cheaper. Self-hosting would only make sense if a campus privacy rule required keeping search text and images in-house.

## Scaling to 10,000 daily active users

**Assumptions:** each user views about 10 pages and makes 3 AI searches a day. That's about 100,000 page views a day, or roughly 5–20 requests a second at busy hours. Hosts upload about 200 flyers a day.

1. **Infrastructure:** 2–3 App Service instances on a larger plan (such as P1v3: 2 vCPU, 8 GB), behind App Service's built-in load balancer. We'd move to Supabase Pro ($25 a month, 8 GB disk) with a larger database server in the same region as the app, and add a Redis cache.
2. **Main bottleneck:** the database, not AI. Today the app (West US) and database (US East) are about 70 ms apart, and a signed-in home page makes several queries, so it takes about 1.8 s. Ranking one row of recommendations takes a median of 0.46 s.
3. **AI cost:** it grows with searches and flyers, but stays small: about $0–10 a month by the numbers above. Recommendations reuse stored embeddings, so they add nothing. Moderation runs only when someone saves an event or an organization, so it grows with new content, not with visitors.
4. **Keeping it fast:** put the app and database in the same region, which is the biggest single win. We'd also cache public lists (home page and map) for a minute, cache each user's recommendation row for a few minutes, and add indexes as tables grow.
5. **Architecture changes:** move flyer reading and event embedding into a background job queue, so a request never waits on them. Run log pruning on a schedule instead of by hand, add a rate limit to AI search, and set up monitoring with alerts (for example Azure Application Insights).

## Security and reliability

| Area | What Radar does |
| --- | --- |
| Environment variables | Secrets come from the environment: `.env` locally and App settings on Azure. `.env` is in `.gitignore`, and [.env.example](.env.example) lists names only |
| Input validation | Django forms validate every form. Flyers must be JPG, PNG or WebP up to 10 MB. AI output is checked in code: an embedding must be 384 finite numbers, and flyer answers keep only expected fields, with dates parsed by our code |
| Authentication and permissions | Email verification and Google sign-in. Only campus-verified users can host, and organizations have Owner, Admin and Check-in Staff roles. Staff analytics and event reports are for staff only. CSRF protection on every form |
| API key protection | Cloudflare and Content Safety keys are used only on the server. The MapTiler key is public by design and limited to our site's address |
| Error handling | AI calls have timeouts and fallbacks. Search falls back to keyword results, and a failed flyer read opens the empty form with the flyer as the cover. `DEBUG` is off in production |
| Rate limiting | Sign-in locks for 15 minutes after repeated failures, and each user can read 10 flyers a day. AI search has no limit yet (see above) |
| Logging and monitoring | Gunicorn logs every request with its response time to Azure's Log stream. Searches, flyer uploads and recommendation cards are logged, and staff dashboards chart them. There are no alerts yet |
| User privacy | Search logs don't record who searched, blank out emails and long numbers, and are deleted after 180 days. A shared location is rounded to about 500 m and kept only in a 6-hour cookie. Hosts never see who reported their event |
| AI risks | AI output is never published without the host reviewing it. Azure AI Content Safety checks event and organization text and images for hate, sexual, violent and self-harm content. Recommendation reasons appear only when they are true. HTTPS, HSTS and secure cookies are on |
