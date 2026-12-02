# Phase 1 T1.9b: one look across the app, readable dark mode, correct states and clear notices

Branch: `feat/phase-1-t1-9b-ui-polish`. Carryover: the items tagged "→ T1.9b" in `docs/phase-1-carryover.md` that this design names; the rest stay open.

## 1. Why

The user finds the pages inconsistent: buttons, spacing and font sizes differ from page to page, and dark mode must be readable. A few screens also show the wrong state, and some notices are duplicated, vague or misplaced. The styles grew page by page in one 2,936-line `frontend/src/app/globals.css`: 11 font sizes (0.75 to 1.6rem, several 0.05rem apart), about 15 button variants with different heights and padding, a dozen padding combinations, and a few hard-coded colours (`#dc2626` six times, `#b91c1c`, `#d64545`) that do not follow dark mode.

## 2. Goals

1. One set of design rules (type scale, spacing scale, buttons, cards, notices, colours) that every page uses.
2. Every page readable in light and dark mode. Dark mode follows the system; no switch (user, 2026-12-02).
3. A style overview page, available only in development, showing every rule in the current theme.
4. The wrong-state items of section 6.6 fixed.
5. The notice items of section 6.7 fixed.

## 3. Non-goals

- A dark-mode switch or a settings menu; moving the language switch (stays where it is).
- Keyboard and focus work (⋯ menu, dialogs, the grouping drag handle), the inventory add entry, a same-nickname note on the People page: they stay open in the carryover.
- A dedicated phone-width pass. Pages touched here must not break at phone width, but each page's phone layout is not redesigned.
- New packages (no CSS framework).
- Behaviour changes beyond sections 6.6 and 6.7.

## 4. Anti-goals

- A page that looks different from the overview page for the same element.
- Text in dark mode that is hard to read (low contrast, muddy tinted backgrounds).
- A notice that can only be told apart by colour.
- Restyling that changes what a control does.

## 5. Approaches

- **A. Rules first, then page by page (chosen, user 2026-12-02).** Define tokens and shared component classes, add the overview page, split `globals.css` by area, then move each page onto the rules in batches, with a light-and-dark browser check after each batch.
- **B. A CSS framework such as Tailwind.** A new package and rewritten markup everywhere. Rejected.
- **C. Patch the worst pages only.** Fast, but with no shared rules the pages drift again. Rejected.

Notices (user, 2026-12-02): the earlier draft with fully tinted backgrounds was tiring to read in dark mode. Options were a neutral box with a coloured left bar (chosen), no box with only a coloured icon and label, and a very faint tint with a left bar. Icons: drawn inline SVG (chosen) rather than text symbols, which render with different weights and sizes, and sometimes as colour emoji, across systems.

## 6. Design

### 6.1 Tokens

Defined once as CSS custom properties; pages use only these.

- **Type scale (5):** `--fs-xs` 0.75rem (counts, badges); `--fs-sm` 0.875rem (hints, secondary text); `--fs-md` 1rem (body); `--fs-lg` 1.125rem (card titles, group headings); `--fs-xl` 1.5rem (page titles). Each existing size moves to the nearest step.
- **Spacing (5):** `--sp-1` 0.25rem, `--sp-2` 0.5rem, `--sp-3` 0.75rem, `--sp-4` 1rem, `--sp-5` 1.5rem. Padding, gaps and margins use these.
- **Radius:** controls 6px, notices 8px, cards 10px.
- **Colours:** the existing variables (`--background`, `--foreground`, `--card`, `--border`, `--control-border`, `--muted`, `--accent`, `--accent-text`, `--control`), plus notice colours `--info`, `--warning`, `--danger`, `--success`, each with a light and a dark value. Every hard-coded colour in the CSS is replaced by a variable. Starting values (adjust if contrast checks need it): light info `#2563eb`, warning `#b45309`, danger `#b42323`, success `#2f6f4f`; dark info `#7aa7f7`, warning `#f5b547`, danger `#f17b7b`, success `#6cc497`. Text on every background meets WCAG AA contrast (4.5:1 for body text).

### 6.2 Components

- **Buttons (5 kinds, 2 sizes):** primary (accent, solid; at most one per area), secondary (bordered), text (no border, accent text), danger (solid and text forms), and a small size of each. Heights: 2.25rem, small 1.75rem. Disabled: reduced opacity, no pointer. The existing one-off button classes map onto these; a one-off class stays only for layout (position, width), not for look.
- **Inputs and selects:** one height (2.25rem) and padding.
- **Cards:** one border, radius and padding.
- **Notices (4 kinds):** a box with the card background, a 1px border, a 4px left bar in the kind's colour, and a drawn icon in that colour (info: i in a circle; warning: ! in a triangle; error: × in a circle; success: ✓ in a circle). Error and warning notices start with a coloured word ("出错" / "警告", "Error" / "Warning"); info and success show only the icon and the text. A notice inside a card uses the page background so it stands apart from the card. The icons are inline SVG in one shared component, not a package.
- Existing notice classes (`notice`, `notice-warning`, alert boxes, the red conflict edge) move onto these four kinds.
- **Inline lines (builder-check ruling; amended by the user 2026-12-02 at the batch 2 browser check):** a message tied to one field, one person or one list row (a field error, the small warning line under a person, the nickname warning, a conflict line under a search result) uses the same icon and colour as its kind, without the box and without the visible leading word (the word stays for screen readers), at `--fs-sm`. A boxed notice nested inside a panel that already has a frame drops its own frame and keeps only the left bar.
- **Remove buttons (user, 2026-12-02):** a button that removes an item from a list at once (× on a dish, a shopping line, a guest, a rule) is muted (`--muted`) and turns `--danger` on hover and focus; a delete that opens a confirmation keeps the red text (`btn-danger-text`), and the confirmation's final button stays solid red.
- **Sidebar entries (user, 2026-12-02):** "新对话" and "方案和清单" use the normal text colour, like the conversation titles; only the current page or conversation is highlighted. Grey hint lines and loading text are not notices and stay plain secondary text. Status lines that change after an action (for example the nickname warning) carry `role="status"`; errors carry `role="alert"`.

### 6.3 Style overview page

A page at `/{locale}/dev/styles`, rendered only when `NODE_ENV` is not `production` (a 404 otherwise). It shows the type scale, spacing, every button kind and size (normal and disabled), inputs, the four notices (on the page and inside a card), and a sample card, using the app's own CSS. The theme follows the system, so switching the system theme shows the dark version.

### 6.4 Style files

`globals.css` is split by area, for example `tokens.css`, `base.css`, `components.css`, and one file each for the chat page, import and review, the library, inventory, people and the dictionary, imported from the root layout. The split moves rules without changing them; the unification is a separate step.

### 6.5 Batches

Each batch ends with a browser check by the user in light and dark mode, on a separate check database (never the test database: its seed tables must stay empty).

1. Tokens, components, the overview page, the file split, and the shared frame: the root layout, the top navigation (the language switch keeps its place but uses the new tokens) and the home page shell.
2. The chat page: sidebar, messages, plan card, diner card, shopping list, plans-and-lists view.
3. Import and review.
4. The library and the recipe page.
5. Inventory, people, the dictionary.

### 6.6 Wrong states

1. **"已保存的是之前的版本" on a card equal to the saved one** (carryover, plan 3c browser check). A change turn that keeps the plan shows the line and "保存这一版" because the new reply is not the saved reply. The card counts as saved when its content fingerprint (`card_fingerprint`, `agent/saving.py`) equals the saved plan's, not only when its reply id is the saved one. Shape (builder-check ruling): `_saved_replies` (`api/chat.py`) also marks every other reply whose card fingerprint equals a saved plan's current fingerprint, with that plan's id and `current: true`; the response shape of `saved` does not change, and the card reads it as today.
2. **"有未确认的修改" turning into "还没有确认" after a reload** (carryover, plan 3c final review). Store whether a list was ever confirmed: a new column `shopping_lists.ever_confirmed` (boolean, default false; set true on confirm, never reset; migration 0011 backfills it from the existing `confirmed` column), returned in the list view. The status line's wording does not change.
3. **A queued confirm after a `stale_list` refusal confirms another tab's list** (carryover, plan 3c re-review). A refusal as `stale_list` drops every write queued behind it, the confirm included (they were built on the old list and would be refused too); the list is read again, the existing stale notice shows, and the user redoes their change and confirms the refreshed list themselves. This needs two tabs writing at once, so losing a queued edit there is accepted (builder-check ruling).
4. **Clearing a line's amount marks it edited** (carryover, plan 3c Task 6). An emptied amount returns the line to its generated amount and is not an edit.
5. **English units without plurals** (carryover, plan 3c Task 6). English unit names follow the count ("1 piece", "2 pieces"; also stalk and spoon); the abbreviations tbsp, tsp, g and ml stay as they are. Chinese is unchanged.
6. **An older card with `saved.current` false shows the earlier version's text** (carryover, plan 3c Task 6, not yet judged). The plan has a reproduction task early in batch 2 that reports when it happens and which text is right; the controller brings it to the user, and a fix is built only if the user decides one (otherwise the item stays open in the carryover). Item 1 may change when this shows, so it is reproduced after item 1 is built.
7. **Diner card total** (carryover, plan 2b re-review): Confirm's enabled state follows the number being typed, not the last applied one; a typed negative number becomes 0.

### 6.7 Notices

1. **One refusal, one notice.** A stale card's refusal and a save refused as `thread_busy` show once, in the card they belong to, not also at the top of the page.
2. **Network failures.** When a request never reaches the backend, the notice says the connection failed and to try again, not the generic "出错了". "Never reaches" means: `fetch` throws; or the response is the Next.js proxy's own failure, which in Next 16.4.3 is a 500 with the body "Internal Server Error" and no Content-Type (a backend 500 always sends `text/plain`), as with the `ECONNRESET` in the T1.9 browser check; or a 502, 503 or 504 whose body is not an API error. A backend 500 keeps the generic message. The mapping lives in the one shared place errors become text (`useErrorText` and the API helpers in `lib/`), not at each call site (builder-check ruling).
3. **The plans-and-lists view.** A 409 `conversation_exists` on plan delete says the conversation still exists, so the plan cannot be deleted; a 404 reloads the view without a notice.
4. **A diet word refused in the rule editor** shows in the small warning line under the person, with the other rule notices, not in the editor's own box.
5. Every notice in the app uses one of the four kinds of 6.2.

Exact zh and en wording for new notices is listed in the plan for the user to check.

### 6.8 Languages

New strings have zh and en copies; Chinese text uses Chinese quotation marks “”.

## 7. Constraints

- Only `frontend/` changes, except 6.6 items 1 and 2 (backend and one migration).
- Existing tests keep passing; a test that pins a class name or a style may change with it, but no test that pins behaviour changes meaning.
- Frontend tests, lint and build run from PowerShell. `npm run build` may stop once on the known Next.js advisory; a rerun passes, and no step depends on its first run being green. The full backend suite runs on the local test database and once on a fresh empty database before the final review.
- Browser checks use a separate check database, set up and removed by the controller.
- Repository files in English, except Chinese UI copy.

## 8. Left to the builder

- Token names and file names beyond those given; how the shared notice and icon component is built.
- Which existing class maps to which button kind, as long as the look follows 6.2.
- How the overview page is hidden in production.
- Task order within a batch.

## 9. Docs

- Carryover: each item this design names closes with a status line; deferred review findings go into a new section "Deferred from Phase 1 T1.9b (UI polish)" with status tags.
- `docs/design.md`: the T1.9 row notes what T1.9b delivered.
- A doc under `docs/` with a Chinese copy in `docs/private/` changes with its copy.
