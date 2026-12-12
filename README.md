# Runstead

### Importing a Strava archive alongside iPhone sync

Open More → Import files → Strava account archive. Upload each original ZIP separately. The app processes supported running activities from 2026 onward. A uniquely overlapping phone workout keeps its existing distance, check-in, recording selection and session link. Timed archive readings fill empty 30-second heart-rate intervals in that workout. Summary-only imports can supply an average without drawing a trace. The importer skips matches to multiple phone runs. Check the import results and open a matched run to review coverage. The quick upload for individual tracks skips duplicates and does not perform ZIP enrichment.

Home compares imported weekly distances. Confirm an imported run in Plan → Match a run to advance your session sequence. Review proposals before accepting a new plan.


A private, mobile web app for a beginner run/walk routine. Import your Strava
ZIP, confirm which imported runs completed planned sessions, see the next
unfinished session, and ask the coach questions. The default goal is consistency
with one session per week; Settings offers one to three. The sequence is flexible
and does not assign weekdays.

## Use it locally

Requires Python 3.11 or newer. From this project directory in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.lock
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/dashboard>. The local example uses local planning
and localhost access. Before serving the app beyond localhost, enable the
existing owner login with `AUTH_ENABLED=true` and retain a stable secret in
`AUTH_SECRET_KEY`. Neither credentials nor a database are included in this package.

The development environment prepared for this delivery is outside the project,
at `../../work/runstead-venv`. Its preview uses port 8765 and synthetic runs.

## Your phone workflow

1. Open **More → Import**. Pair your iPhone, add individual activity files or import a Strava account ZIP.
2. Select **Review completed sessions**, choose an imported run for a session,
   and confirm. Importing alone completes nothing. A run can complete one session.
3. Dashboard and Plan show the earliest unfinished session, its distance ceiling,
   duration, walk strategy, and explanation. **Review or undo links** reverses a match.
4. Open **Coach**, send a question, or start a new conversation. Conversations
   are saved on the existing SQLite database. Delete controls remove their messages.
5. Ask for a change or generate a proposal from Plan. Review it, then choose
   **Accept this plan**. Your old completed sessions remain in history; its
   remaining sessions are archived. Saved proposals can be reopened from Plan.

New imports, corrected records, check-ins, preferences, and completion links can
make a plan stale. It remains active until you accept a valid replacement. A
proposal whose data or base plan changed is rejected; proposals expire after
seven days. Reimporting identical data updates upload time without changing the
content revision. Missing uploads are unknown training, not proof of inactivity.

The PWA can be added to the iPhone Home Screen from Safari on the HTTPS app URL.
Only public assets and the offline screen are cached. Private pages, replies,
and API responses use network requests and `Cache-Control: no-store, private`.
Offline mode does not display cached health or conversation data.

## Free iPhone sync

Keep Mi Fitness → Strava as it is. In Mi Fitness, open Profile → Third-party
data → Health. Verify a completed run has distance in Health. If the watch
doesn't write workouts, try [Strava → Send to Health](https://support.strava.com/en-us/articles/15402024-apple-health-and-strava)
instead. To include the backup recording, enable Runna → Connected Apps &
Devices → Apple Health → Sync Completed Workouts. Check for Health permissions.

Use [HealthySync](https://apps.apple.com/app/id6776575569) for both types of data.
Open **Import → iPhone sync → Create HealthySync token** on an HTTPS deployment
with owner login. Choose **My own backend** in HealthySync. Enter the Runstead
origin (no path), paste the token alone into **Auth token** and tap **Save and Test**.
Select **Workouts** and **Heart rate** only. Leave routes off. Grant both read
permissions and run **Keep Screen On & Sync** with the phone unlocked. Leave
background sync enabled. iOS schedules delivery. The initial import can include
the complete history of both selected categories. Historical Sync can provide
daily averages which cannot establish exercise heart rate.

The previous Pulse Commit webhook and its pairing screens have been retired.
Disable its Shortcuts automation. Startup clears the legacy upload token hash,
preserves all phone recordings, and adds last-workout tracking and a temporary
readings table in the existing SQLite database. No new service is required.
Imported workout history is independent of deletions on the phone. Changes
to individual heart-rate samples, including deletions, update derived averages.

Runstead accepts authenticated HealthySync v1 and v2 batches up to 1 MiB and
1,000 records. Only running workouts from 2026 onward with a distance are
imported. Save and Test confirms connectivity. Check the separate workout
and reading timestamps and recent runs for evidence of a real import.
Names, routes, source labels and unrelated metadata are excluded from storage.

A continuous recording spanning shorter
recordings supplies the distance and time, even if it arrives later. Otherwise
Runstead joins successive phone runs with positive gaps up to 120 seconds.
Distance and moving time count only the recorded parts. Elapsed time spans
the gaps. Use **Import → iPhone sync → Interrupted runs → Undo join** to
restore the original parts and keep them separate across repeat imports.
Pinned choices, conflicting check-ins or confirmed links, and manually
imported health summaries prevent automatic joins. A single linked activity
keeps its identity and any check-in when joined or restored.

The run page shows workout average and peak heart rate when available.
Missing statistics are calculated from readings inside the selected run.
Estimated coverage is the share of elapsed time in 30-second bins containing
readings. No readings are invented for gaps. Without samples, available
non-overlapping part averages can supply a duration-weighted estimate.
Coverage then represents the share of time in parts with HR summaries.
Below 90% coverage, the effort classifier ignores HR. This cutoff is a
product choice. It does not guarantee the accuracy of the sensor.
Review alternate recordings on the pairing page. A manual selection sticks.
Pairing grants upload access only. Disconnect revokes future writes and keeps
imported history. The app stores a hash of the random token.

For GPS streams and lap data use Strava on the web → activity → … → Export
Original. Upload up to 10 running FIT, TCX or GPX files, including gzip, each
up to 8 MiB uncompressed. Unlabeled GPX is treated as running. Existing overlaps
are skipped. A later Strava ZIP can enrich a matching phone run if it preserves
duration and HR and you have not pinned a different recording. The internal
activity ID stays stable for check-ins and session links.

## Heart-rate storage

Runstead retains timestamped readings inside phone runs. Recent readings can
wait up to 72 hours for late workouts. Older unmatched readings sent before
workouts are staged for up to 72 hours after receipt, with a 200,000-reading
limit favoring recent timestamps. Cleanup runs at startup, on the iPhone sync
page and at the first upload of each UTC hour. Disconnect revokes the token
and clears unmatched readings. The main sample table is capped at 200,000
readings. Raw samples and identifiers are excluded from coach prompts.

## Gemini and privacy

AI is optional. `AI_PROVIDER=none` sends no coach requests. To use
[Gemini 4 Hydrogen](https://aistudio.google.com/docs/whats-new-gemini-4-hydrogen),
verify the key's project shows **Free Tier** in [AI Studio](https://aistudio.google.com/projects).
Set `AI_PROVIDER=gemini` and `GEMINI_FREE_API_KEY` in private settings. This
overrides the legacy key and model for both chat and planning. There is no
fallback to a second key on errors. Leave the legacy key unset for a free-only
installation. Existing installations without the new key retain their settings.
The variable name cannot enforce the project's billing tier. A billed key can
incur charges. Google may use free-tier inputs and outputs for product
improvement. Review [pricing and data handling](https://aistudio.google.com/docs/pricing#gemini-4-hydrogen)
before enabling. Never commit keys to source control.

Each generation makes one provider attempt with a 30-second total deadline.
There is no preview-model cascade or automatic alternative-model request.
Availability errors, rate limits, invalid JSON, or a timeout preserve the active
plan and conversation. Chat explains the failure and offers retry or local plan
review. Ordinary generation returns a local proposal when Gemini fails.
Duplicate and overlapping generation submissions are rejected before a new call.

Automatic context includes imported aggregate metrics, dates, current plan,
confirmed completion history, and available structured check-ins. It excludes
GPS, routes, activity names, private notes, raw files, account tokens, and secrets.
The automatic payload is saved locally before a request as `ai_safe_payload.json`
or `chat_safe_payload.json` in the configured export directory. These are private.
Chat also sends the messages you type and relevant recent conversation to Google;
avoid typing information you do not want to send. Unuploaded-run statements are
unverified context, never measurements or completion records.

Messages are limited to 2,000 characters. At most eight recent exchanges,
bounded to 12,000 content characters, accompany the structured summary. Stored
conversation text is capped at 2 MiB of UTF-8 content; oldest inactive conversations
are pruned first. An exceptionally long active conversation loses its oldest
messages if required. There are at most 100 conversation headers. All storage
uses the existing SQLite file and Fly volume. Deleting a conversation removes
its messages; separately saved plan proposals remain reviewable.

Replies are plain text and escaped by Jinja. Structured proposals are validated
with Pydantic and local workload checks before display; Gemini cannot apply a
plan or complete a session. Missing health samples stay missing.

## Development and interfaces

```powershell
.\.venv\Scripts\python.exe -m pytest -q
python -m app.cli import-zip "C:\path\to\strava.zip"
python -m app.cli import-health "C:\path\to\export.zip"
python -m app.cli export
python -m app.cli analyze
```

CLI analysis produces analysis files; it does not replace an existing active
plan. ZIP import supports CSV, FIT, GPX, TCX, and compressed activity files.
The recovered importer accepts running activity types dated 2026 onward.
Apple Health enrichment and optional Strava OAuth/API code are preserved.

New authenticated interfaces:

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/plan`, `/dashboard` | Saved sequence and next session |
| GET | `/plan/matches` | Review imported runs and existing links |
| POST | `/plan/sessions/{id}/match`, `/unmatch` | Confirm or undo a link |
| POST | `/plan/regenerate`, `/plan/local`, `/analysis/run` | Create a proposal |
| POST | `/analysis` | Create a proposal; return ID and review URL as JSON |
| GET | `/plan/proposals/{id}` | Review a saved proposal |
| POST | `/plan/proposals/{id}/accept` | Accept if revision and base still match |
| GET | `/coach?conversation_id={id}` | Conversation/history screen |
| POST | `/coach/message`, `/coach/{id}/retry` | Saved chat generation |
| POST | `/coach/new`, `/coach/{id}/delete` | Conversation controls |
| GET | `/api/backup` | Consistent SQLite snapshot plus private exports |

New mutations require the `csrf_token` supplied by a rendered form, or
`X-CSRF-Token`, matching the same-site cookie. Generation also requires a unique
16–64-character `request_id`; the HTML forms supply it. The `/analysis` form
API now uses this proposal workflow rather than returning and applying a plan.
Account authentication protects these endpoints when enabled.

See [MIGRATIONS.md](MIGRATIONS.md) before any production change and
[VERIFICATION.md](VERIFICATION.md) for test evidence and limits. Hosting identity:
`runstead-aliga`, London (`lhr`), existing `/data` volume. Following the owner's
deployment request, release v28 was deployed on September 29, 2026 after a
verified production backup and migration rehearsal. See [DEPLOYMENT.md](DEPLOYMENT.md).
The recovered project and light-theme fix are also published to `aminato21/fitmob`
(main). `render.yaml` is a retained legacy alternative.
