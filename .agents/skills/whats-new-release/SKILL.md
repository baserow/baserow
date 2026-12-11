---
name: whats-new-release
description: Adds a Baserow release to the in-app What's new page, picks the features worth showing, writes their copy and builds animated demos for them. Use when preparing release notes, a changelog highlight, or anything on the What's new page.
---

# What's new release

The What's new page (`/workspace/:id/whats-new`) shows the features of each
release. Its **Latest** tab plays a story of the features the user hasn't seen,
each with a short animated demo. Its **All releases** tab is a timeline. The
sidebar counts the unseen features.

Everything is data in the web-frontend, so a release ships with the version
that has it and self-hosted users only see what they run:

- `web-frontend/modules/core/whatsNew.js`: `WHATS_NEW_RELEASES`, newest first.
- `web-frontend/modules/core/components/whatsNew/demos/`: one component per demo.
- `web-frontend/modules/core/locales/en.json`: `whatsNew.*` and `whatsNewDemo.*`.
- Seen ids live in the `whats_new_seen` user preference (backend).

## 1. Pick the features

Read the release section in `changelog.md` (or `changelog/entries/` before a
release). Show 2 to 4 features; the story player shows at most 4:

- Pick what a user can see and try. Skip fixes, refactors, env vars and API
  changes; they are counted in `fixes` and linked to the changelog.
- Prefer one feature per product (`database`, `builder`, `automation`,
  `dashboard`, `ai`, `core`), so the playlist shows the breadth.
- Group several small changes to one area into one feature.

Set `fixes` to the number of bullets under "Bug fixes" for that version.

## 2. Write the copy

- Title: what the user can now do, 3 to 7 words, sentence case. "Filter
  dashboards by date range", not "Dashboard date filter support".
- Description: one or two plain sentences on what it does for them. No
  "we're excited", no feature codes, no issue numbers.
- Only add `docsUrl` when the page exists. Never invent a URL.
- Add the strings to `en.json` only; Weblate handles other languages.
- A feature `id` is stored per user. Make it short kebab-case and never change
  it after it shipped.

## 3. Build a demo (the creative part)

A demo acts the feature out in about 6 seconds, like someone using it. Give the
headline features of a release a demo; the rest show their product icon.

Rules:

- One prop: `time`, the milliseconds since the demo started. Derive every
  state from it, for example `:class="{ 'whats-new-demo__pop--on': time >= 900 }"`.
  No timers or `setTimeout`; the story player owns the clock, pauses it, and
  passes `Infinity` for the final frame (timeline and reduced motion). Check
  that the final frame shows the result.
- Build it from real components (`Badge`, `Button`, `Avatar`) inside
  `.whats-new-demo__card` scenes, so it follows the app's look. Use believable
  data (deal names, real-looking numbers), never lorem ipsum.
- Tell one story: a trigger (typing, a click with `WhatsNewDemoCursor`), then
  the payoff (rows update, a number changes, badges pop in). Stagger reveals by
  150 to 500ms. Keep the payoff on screen for the last 2 seconds.
- Keep an element in place when it should animate between states; swapping it
  with `v-if`/`v-else` remounts it and skips its transition.
- Styles go in `assets/scss/components/whats_new.scss`, BEM, `$palette-*`
  colours, with a gradient modifier per demo such as `.whats-new-demo--date`.
  Reuse `.whats-new-demo__pop`, `__card` and `__cursor` before adding classes.

Ideas that work well: a chat that types itself, a cursor clicking a button and
copies flying out, a filter narrowing a list, a chart reacting to a picked
range, a toggle that changes a preview, rows filling in one by one.

## 4. Add the release

```js
{
  version: '3.1.0',
  date: '2027-01-20',
  fixes: 37,
  features: [
    {
      id: 'kanban-swimlanes',
      product: 'database',
      title: 'whatsNew.kanbanSwimlanesTitle',
      description: 'whatsNew.kanbanSwimlanesDescription',
      demo: WhatsNewDemoKanbanSwimlanes,
    },
  ],
},
```

Put it first in `WHATS_NEW_RELEASES`. Old releases can be removed after a few
versions. Their seen ids stay stored until newer ones push them out of the
200 the backend keeps, which is harmless.

## 5. Check it

- `just f yarn test:core test/unit/core/composables/useWhatsNew.spec.js`
- Open the page with the dev stack, watch each demo play through, and check
  the All releases tab shows the final frame of each demo without clipping.
- Toggle reduced motion in the browser's rendering settings: nothing moves
  and every demo shows its result.
