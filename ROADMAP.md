# Radar: Development Progress

Final status for the December 8, 2026 submission.

| Task | Status | Responsible Member | Completed |
| --- | --- | --- | --- |
| Django Core Features | Done: accounts with email and Google sign-in, onboarding, organizations with roles, event creation with a schedule, RSVP and waitlist, host check-in with QR tickets, profiles, notifications, My Week planner, event reports and staff review. | Afrillian Ramadhan (sign up/login, onboarding, organizations), Ilona (event creation, profiles, preferences, saves and likes, notifications), Annie Chien (dashboard, permissions); Ayush Shukla (host check-in screen) | Dec 4, 2026 |
| Database and APIs | Done: 15 apps, 33 models with migrations, JSON APIs for the map and recommendations, attendee CSV export and calendar (.ics) export. | Ilona (database and models), Annie Chien (map JSON API) | Dec 2, 2026 |
| AI Integration | Done: AI search with keyword fallback, embedding-based recommendations, Snap a flyer, and content moderation with Azure AI Content Safety. Not done: HEIC and PDF flyers. | Annie Chien (semantic search, recommendations), Ayush Shukla (Snap-a-Flyer) | Dec 4, 2026 |
| Evaluation and Testing | Done: about 600 automated tests, evaluation commands for search, recommendations and flyer parsing, and the results in [EVALUATION.md](EVALUATION.md). | Ayush Shukla; Annie Chien (search evaluation) | Dec 8, 2026 |
| Deployment | Done: live on Azure App Service since November 21, redeployed on every push to `main`. See [DEPLOYMENT.md](DEPLOYMENT.md). | Annie Chien | Nov 21, 2026 |
| Documentation | Done: README, README_AI, EVALUATION and DEPLOYMENT. | Ilona (README), Annie Chien (README_AI), Ayush Shukla (remaining write-ups) | Dec 8, 2026 |

**Next priorities:** show the closest matches when AI search finds nothing, give Snap a flyer Radar's category list instead of example words, and put the app and database in the same region to make pages faster.
