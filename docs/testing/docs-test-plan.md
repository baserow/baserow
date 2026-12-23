# Docs Test Plan

Browser coverage for the Docs app lives in `e2e-tests/tests/docs/`. Backend
behaviour such as permissions, the feature flag, import and export, and
notification recipients is covered by the backend tests in
`backend/tests/baserow/contrib/docs/`; this plan only lists what a person sees
and does in the browser.

Test IDs use `bucket.scenario`. `TODO` marks behaviour no e2e test verifies
yet.

| Bucket | Area                          | Spec                        |
| ------ | ----------------------------- | --------------------------- |
| 1      | Docs app and pages            | `docsPages.spec.ts`         |
| 2      | Writing and blocks            | `docsEditor.spec.ts`        |
| 3      | Tables                        | `docsTables.spec.ts`        |
| 4      | Database view block           | `docsDatabaseView.spec.ts`  |
| 5      | Collaboration and mentions    | `docsCollaboration.spec.ts` |
| 6      | Page links, search and export | `docsLinks.spec.ts`         |
| 7      | Comments                      | `docsComments.spec.ts`      |

## 1. Docs app and pages

- 1.1 Creating a Docs app from the sidebar opens its first, untitled page.
- 1.2 "Add page" adds a page to the sidebar, opens it and focuses its title.
- 1.3 Renaming a page in its title updates the sidebar and survives a reload.
- 1.4 Deleting a page from its ⋯ menu removes it from the sidebar and opens
  another page; the toast's undo brings it back with its content.
- 1.5 A deleted page can be restored from the trash modal.
- 1.6 TODO Dragging a page in the sidebar changes the order for everyone.

## 2. Writing and blocks

- 2.1 Text typed in a page is saved: "Saved" shows, and it's still there after
  a reload.
- 2.2 Markdown shortcuts (`# `, `- `, `[] `) turn into a heading, a bullet list
  and a to-do.
- 2.3 The slash menu filters as you type and inserts the chosen block: callout,
  toggle and code block.
- 2.4 The block handle's "Turn into" changes a paragraph into a heading.
- 2.5 TODO Text colour from the formatting menu.
- 2.6 TODO Uploading an image, resizing it and adding a caption.
- 2.7 Clicking away closes the slash menu, and Enter then starts a new line.
- 2.8 Undoing the first line of a new page empties it, keeps the page and its
  name, and leaves it ready to type in.
- 2.9 Typing after pasting an image keeps the image, on a line of its own.

## 3. Tables

- 3.1 `/table` inserts a 3×3 table with a header row.
- 3.2 Tab in the last cell adds a row.
- 3.3 A row's grip menu inserts a row below and deletes a row.
- 3.4 TODO Dragging a column grip reorders the columns.
- 3.5 "Turn into Baserow table" adds the table to a database, with the
  header row as field names, and shows it in a database view block instead.
  Typing then continues after the block.

## 4. Database view block

- 4.1 `/database` lets you pick a table; the block shows its rows.
- 4.2 Switching the view in the block shows that view's rows.
- 4.3 Editing a cell inline changes the row in the table.
- 4.4 A filter added in the block narrows its rows but leaves the view
  unfiltered.

## 5. Collaboration and mentions

- 5.1 Text one member types appears in another member's open page without a
  reload.
- 5.2 The other member's avatar shows at the top of the page while both are on
  it.
- 5.3 Typing `@` and picking a member inserts a mention, and that member gets a
  notification that opens the page.
- 5.4 Two members who delete the last two paragraphs at the same moment can both
  keep typing.

## 6. Page links, search and export

- 6.1 `[[` opens the page picker; the inserted link shows the page title and
  opens that page.
- 6.2 The workspace search finds a page by a word in its text and opens it.
- 6.3 "Export as Markdown" downloads `<title>.md` with the page's content.

## 7. Comments

- 7.1 Selecting text and clicking Comment highlights it and opens the comments
  panel; the posted comment shows the quoted text.
- 7.2 Another member sees the comment live, replies, and the reply shows for
  the first member.
- 7.3 Resolving a thread removes its highlight and moves it to the Resolved
  tab; reopening brings it back.
- 7.4 Mentioning a member in a comment sends them a notification that opens
  the page with the thread shown.
- 7.5 The author can edit and delete their own comment; deleting the last
  comment removes the thread, and restoring it brings the thread back.

## 8. Dashboard block

- 8.1 `/dashboard` lets you pick a dashboard; the block shows its widgets,
  keeps them after a reload and links to the dashboard.
- 8.2 A widget renamed elsewhere changes in the block without a reload.
