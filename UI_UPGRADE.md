# Runstead Coast · December 12, 2026

## Applied locally

The iPhone dashboard now opens on imported weekly distance. The six-week chart responds to taps and keyboard activation. Weekly totals and goal confirmations are independent. A match changes the next session and confirmed count without changing distance. Weeks start on Monday using the owner's Casablanca calendar. When the current week is incomplete, the comparison covers the same weekdays. Comparisons require an imported distance in both periods.

Runs show timed heart-rate samples from HealthySync or a compatible imported stream in 30-second intervals. Hatching marks intervals with no readings. Review recordings lists the intervals and explains the source of the average. When only a workout summary or averages for segments exist, the page preserves those values without drawing a trace. A gap is an estimate at the interval resolution. Device identities are not inferred.

Plan uses the stored session order, actual warm-up and walking instructions, a segmented progress indicator and explicit match and undo controls. Coach compares logged distance when comparable and keeps conversation history, safe form submissions and proposal review. The comparison is calculated locally and kept separate from generated answers.

The day and night illustration, Barlow Condensed, Inter and SVG marks ship with the app. License notices are under app/static. The shell cache is v36. Private pages remain outside the service worker cache. The separate ZIP enrichment update adds a SQLite table for Strava supplements. No account change, billing change or new service is needed.

## Verification

- Run `python -m pytest -q` in the project environment. Coverage includes equal weekday comparisons, incomplete histories, confirmation, corrections, time-bounded sample queries and unfilled gaps.
- Local mobile WebKit checks used synthetic data at widths from 320 to 1280 CSS pixels, both themes, and enlarged text. The import, match, undo, coach fallback, chat history and proposal review flows used isolated SQLite files.
- Before release, verify physical iPhone safe areas, VoiceOver, the keyboard and background sync with the owner's phone. The local browser run used the offline provider setting.

## Earlier design review


12 December 2026 · Findings refer to the HealthySync release (927616c).

## Audit and decisions

- app/templates/base.html:2 and app/static/app.js:3 force dark mode on first use. Start with the device scheme and preserve an explicit override. Let the interface load even when storage is blocked.
- app/static/manifest.json:9 locks orientation. app/static/app.css:349 and :353 omit horizontal safe areas. Allow both orientations and reserve the space occupied by navigation when focusing a control.
- app/templates/dashboard.html:4 and settings.html:4 put general encouragement ahead of actions. Lead with the next session and give phone sync a direct route. ZIP import stays available.
- app/templates/activities.html:16 skips heading levels. activity.html:12 hides the heart-rate section entirely for missing samples. Keep the same metric order across runs and provide a path to investigate gaps.
- app/templates/coach.html:7 and phone.html:29 expose destructive controls on one tap. Confirm deletion, replacement and disconnect. proposal.html:5 offers acceptance before the actual plan. Place that decision after the review.
- app/static/app.js:198 only gives precise chart values to pointer users. Offer text equivalents and remove the scroll-triggered reveals.
- app/static/offline.html:17 assumes a local server. Explain how to reconnect on Fly.

## Direction

Use the curves of the Runstead mark as track lanes in a sunrise illustration. A compact, heavy Avenir Next or system display face gives the session its hierarchy. Native system text and tabular numerals keep logs legible. Core colors are midnight #0a1733, cloud #f4f7fc, white #ffffff, blue #174dcc, aqua #41e5db and sunrise #ff693f. Orange carries the artwork, blue carries actions. Preserve the existing Home Screen icon.

    Runstead                     Sync  Theme
    Next session            [track at sunrise]
    Distance limit     Time       Effort
    Walk strategy
    View session                  Ask coach
    Weekly goal             Confirm a run
    Recent runs, trend, goal and import dates
    Home      Runs      Plan      Coach     More

The illustration could crowd longer titles, so it gets a dedicated area and stays decorative. Keep guidance visible without forcing the user to open every stage. Reflow dense lists and controls on narrow screens. Reserve color-independent text for status, coverage, effort and confirmation. Use a two-column layout only where widths allow it.

## Verification

- All 85 Python tests passed. Regression assertions check the dashboard title, link to phone sync, initial progress, and the position and uniqueness of the acceptance control.
- Exercised WebKit and Edge at 320, 375, 390, 430, 844 and 1280 CSS pixels. Checked 150% root text size at 390 pixels. Inspected both themes and keyboard focus on the main flows.
- Automated axe-core checks for the tested WCAG A/AA rules found no violations on the 11 main routes in either theme. Physical iPhone, VoiceOver and real background sync remain device checks.
- WebKit exercised ZIP reimport, undo and confirmation, next session, a coach question with the provider offline, local proposal review and acceptance, and theme persistence. All writes used a synthetic local database.
- Weekly progress now uses confirmed links. The separate imported distance includes runs awaiting review. No database migration or new service is needed.
