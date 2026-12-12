# Runstead frontend upgrade — October 1, 2026

Status: implemented locally for review. Production deployment and GitHub
publication of this redesign have not been performed.

## What changed

- A single CSS system replaces the accumulated design overrides. Warm neutral
  surfaces and a restrained green accent work in both light and dark themes.
- Dashboard puts the next session ahead of import status and plan-review notices.
  Its distance ceiling, duration, effort and walk strategy stay visible; the
  longer explanation expands on request.
- Dashboard and Plan share the same session template. Warm-up and primary actions
  stay visible on Plan; supporting explanations expand on request. Active-plan
  progress counts confirmed links only, excluding archived plans. The stage
  overview distinguishes complete, up next and upcoming stages without repeating
  all session details. Refresh controls and history use native disclosures.
- Coach separates user bubbles from coach replies, adds starter questions that
  fill the input without sending, and shows a character count. New/saved/delete,
  retry, proposal review, privacy disclosure and local planning remain available.
  Older messages collapse above the latest exchange, and a shortcut jumps to
  the question box. All saved messages remain accessible.
- Mobile uses normal document scrolling, a fixed bottom navigation bar and safe
  area padding. Desktop uses header navigation and two-column session summaries.
  Only the current navigation destination receives an active highlight.
- Supporting run, import, settings, insight, authentication and offline screens
  use the same tokens. Theme controls and browser theme colors match the palette.
- Phone form fields use 16-pixel text to avoid focus zoom. Loading controls reset
  when returning through the browser's Back navigation cache.
- Public CSS/JS URLs include version 20 and the public shell cache advances to
  v20, preventing old cached styles from being mixed with new templates.

No database schema, generation provider, billing, authentication rules or plan
acceptance/completion behavior changed. No new dependencies were added.

## Verification

All 63 tests passed with an isolated temporary directory, including active-plan
progress after a replacement and undoing a link. Browser checks
used synthetic local records with Gemini disabled. Dashboard, Plan, Coach, Runs,
Import, Settings, Insights, activity details and matching were checked at narrow
320-pixel width without horizontal overflow. Mobile views were also checked at
390 pixels, and Dashboard at 1040 pixels. Both themes were reviewed. Starter
questions, the 2,000-character bound, plan stages and completion history controls
were exercised in the browser. These are browser viewport checks; physical
iPhone Safari testing is still needed.

The local preview is available at http://127.0.0.1:8765/dashboard while the
development server is running. Screenshots and a UI-only patch are delivered
beside the source archive in the workspace outputs directory.
