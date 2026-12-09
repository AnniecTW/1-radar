# Radar: Evaluation, Testing and Improvement

How well Radar's three AI features work, where they fail, and one change we measured before and after. Every number here comes from a saved evaluation run or from the app's own logs on the shared database. None of it is estimated.

*Data as of December 5, 2026. Logs cover November 16 to December 5; later activity isn't included.*

## Evaluation criteria

| Feature | What we measure | Why |
| --- | --- | --- |
| AI search | Precision, recall, F1 and MRR on labelled searches, the share of searches that find nothing, response time | A student should see the right events near the top, and an empty page is a failure even when nothing shown is wrong |
| Recommended for you | Precision@4 (the four cards visible without scrolling), recall@10, whether a hidden RSVP or save comes back in the top 10, catalog coverage | Tests both "does it fit what this student likes" and "does it predict what they actually picked" |
| Snap a flyer | Fields filled correctly, venue matched to a campus building, fields flagged for review, response time | The host still has to review the form, so a wrong value that isn't flagged is worse than an empty one |

Latency matters for all three, since each runs while the user waits for a page.

## Five realistic tests

**Procedure.** Each test is one real run of the app. Searches and flyers were done by people using Radar, and the recommendation test is a made-up student from `evaluate_recommendations`. Latency comes from the app's own timing logs (`SearchQueryLog`, `FlyerUpload`, `RecommendationImpression`). Quality uses one rubric for all five: 10 means every expected result or field and nothing wrong, with points taken off for each miss or wrong value, and 1 means unusable.

| Test | Input | Expected behavior | Actual output | Quality (1–10) | Latency |
| --- | --- | --- | --- | --- | --- |
| 1 | AI search: "volleyball" (Dec 1) | Pickup Volleyball, the only volleyball event listed, which was happening right then | Pickup Volleyball, similarity 0.67, and nothing else | 10 | 0.34 s (0.18 s of it Cloudflare) |
| 2 | AI search: "i want to play a sport" (Dec 1, a minute earlier, 3 tries) | Pickup Volleyball | "No close match" all 3 times. Pickup Volleyball scored 0.577, just under the 0.58 cutoff | 1 | 0.38–0.43 s |
| 3 | Recommendations for a first-year who wants to learn programming (interests and activity from `personas.json`) | Python Workshop, Robotics Night and AI Talk near the top. When their Hackathon RSVP is hidden, the Hackathon comes back | Robotics Night #2, Python Workshop #3, AI Talk #6. The hidden Hackathon came back at #4 | 9 | Not timed in the evaluation run. On real home page loads, a median of 0.46 s per row |
| 4 | Snap a flyer: iSchool Showcase photo | Title, Dec 11, 9:00–11:30 AM, Illini Union, free, a tech or academic category | All correct, and the location matched the Illini Union building with a map pin. Categories came back as Music and Career, which are wrong and weren't flagged | 8 | 2.26 s |
| 5 | Snap a flyer: Christmas market made from a design template | Title, 10 AM–6 PM, Dec 1 as the start date, and the template's placeholder address flagged for the host | Title and times correct, and the placeholder address "123 Anywhere St., Any City" was marked amber to check. The date came back empty and marked red before the Dec 2 parsing fix, when date ranges weren't read. The current code reads it as Dec 1 and marks it amber | 7 | 5.06 s |

These five are examples. The full sets behind them:

- **AI search**, 33 labelled searches over 42 test events (`evaluate_search`): AI search scored F1 0.77, MRR 0.92 and found nothing on 6.7% of searches. Keyword search on the same searches scored F1 0.28, MRR 0.18, and found nothing on 80%.
- **Recommendations**, 16 made-up students over the same 42 events (`evaluate_recommendations`): Precision@4 0.69, against 0.03 for "soonest first" and 0.70 for "events tagged with my interests". The interest-tag rule fills only 3.5 of 10 slots on average and covers 76% of events; ours fills all 10 and covers 90%.
- **Snap a flyer**, 67 offline cases for the code that turns the model's answer into form values (`evaluate_flyer_parsing`, no model calls): all 67 pass. Earlier, 7 real campus flyers were read with 40 of 42 required fields filled and 4 of 7 locations matched to a building (details in [README_AI.md](README_AI.md)).

## Failure analysis

### 1. Broad or casual searches find nothing

- **What failed:** on December 1 someone searched "i want to play a sport" three times and got no events each time, while Pickup Volleyball was happening. Searching "volleyball" found it right away, while "sports", sent the same second, found nothing. Of the 11 real AI searches logged so far, 9 found nothing. In the labelled set, "stargazing" and "start my own company" also missed events made for them.
- **Why:** AI search shows only events above one fixed similarity cutoff, 0.58. BGE small gives short, vague queries lower scores against long event descriptions, so their best matches land between 0.52 and 0.58. We chose 0.58 next to the best F1 on the labelled set (0.56). Most of those searches are specific ("live music"), so the cutoff fits them better than casual phrasing.
- **Impact:** the student gets an empty page at the moment they're looking for something to do, and keyword search can't rescue it, because no event says "sport". It's the most common failure in real use.
- **What could be improved:** when nothing clears the cutoff, show the top three as "Closest matches" instead of nothing. Also add BGE's recommended instruction prefix to queries, which we don't use yet, and add casual searches to the labelled set before choosing the cutoff again.

### 2. Snap a flyer copies the example categories from its prompt

- **What failed:** 2 of the 3 logged flyer uploads, a party flyer and the iSchool Showcase, came back with the categories "music" and "career". The showcase was tagged Music.
- **Why:** the prompt describes the field as 'a list of up to 3 short topic words, such as "music" or "career"'. When the model isn't sure, it echoes the example. Our code then maps those words onto Radar's categories and marks them as confident, because the model did return categories.
- **Impact:** if the host doesn't notice, the event appears under the wrong category filter and is recommended to the wrong students. Because the field doesn't look uncertain, the host has no reason to check it.
- **What could be improved:** give the model Radar's actual category list instead of examples, and treat an answer that is exactly "music, career" as uncertain. The title and description can also be matched against category keywords, which the code already does as a backup.

## Improvement: per-user similarity in recommendations

**Before (embedding-v2).** Each upcoming event got 0.45 × similarity to the user's profile + 0.15 × follows the host + 0.15 × popularity + 0.15 × distance + 0.10 × starts soon. Raw BGE similarity between a profile and events sits in a narrow band (about 0.4–0.85), so it barely separated a good match from a poor one. In practice "starts soon" and popularity decided the order.

**Modification.** We rescaled similarity for each user across their candidate events, so their closest event counts 1 and their furthest 0, and kept every weight the same (commit `dc9da5e`, now `embedding-v3`).

**After.** Same 16 students, same 42 events, run before and after the change on November 27:

| Metric | Before (v2) | After (v3) |
| --- | --- | --- |
| Precision@4 | 0.40 | **0.69** |
| Recall@10 | 0.82 | **0.93** |
| MRR | 0.81 | **0.91** |
| Hidden RSVP or save back in the top 10 | 0.70 | **0.87** |
| Events recommended to at least one student | 79% | **90%** |
| Categories in a student's top 10 | 11.0 | 9.9 |

**Did it work?** Yes. The four visible cards went from 40% to 69% on target, and the events students actually picked came back more often. The cost is slightly less variety per row, which the 4-per-category cap keeps in check. The caveat is that these are 16 made-up students. Real use is still too small to confirm it: 2,292 cards shown to 10 accounts, with 7 clicks.

A second, smaller example: fixing the date and time parsing for flyers took the offline cases from 49 of 67 passing with 3 crashes (baseline `9965d0e`) to 67 of 67 with none. The fixes covered times that cross noon, date ranges like "Dec 1 - Dec 3", leap days and oversized images.

## Reproduce

Run the evaluations with `python manage.py evaluate_search`, `evaluate_recommendations` and `evaluate_flyer_parsing`. The first two read the shared embedding cache in `apps/search/eval_data/` and only save their scores. Staff accounts can see saved runs, misses and the cutoff sweep under **Staff Analytics → Search** and **Recommendations** (`/analytics/search/`, `/analytics/recommendations/`), next to live charts of the search and recommendation logs.
