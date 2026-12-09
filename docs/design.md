# Design language (binding)

The app has one look. This page is the rule book: **read it before any UI change**, and keep the
change inside it. `tests/ui/robot/15_design.robot` checks every screen against these rules in a real
browser; the rules the check uses are in `tests/ui/lib/design_rules.json` (the machine-readable twin
of this page). **Never weaken the check or the rules file to get a merge request green**: change the
UI, or give the new look a place on this page with a reason in the merge request.

Why this exists: the cancel question of #128 got its own button sizes, a rounded frame and a line
below the priority button. The owner had asked for none of it, and it had been fixed before (#53,
#83, #109). A rule that is only written down is forgotten; so it is written here *and* tested (#129).

## The rules in one list

1. **New UI uses existing classes.** Look for the element you need in the tables below. A new
   variant needs a reason in the merge request, an entry here and an entry in
   `design_rules.json`: three places, so it is a decision, not an accident.
2. **No frames.** Areas are separated by a line (`border-top` or `border-bottom` in `var(--line)`),
   never boxed in. No rounded outline around a section, a card, a question or a message.
3. **One line of actions.** The buttons of a download row (queue handle, Prio, Cancel, Dismiss,
   Try again) sit side by side in one `.row-actions` line, on a computer and on a phone. A new
   action goes into that line; it never makes the row taller.
4. **Questions are inline.** A question about an action ("Cancel this download?") appears in the
   row itself as plain text with its buttons: no browser dialog, no frame. A two-step button
   ("Remove" then "Really remove?") changes its own label instead (`ghost small danger`).
5. **Colours only from the variables** in `:root` of `app/ytp/static/app.css` (`--bg`, `--nav-bg`,
   `--ink`, `--muted`, `--line`, `--gold`, `--bad`, `--good`, `--danger-bg` ...). A colour that is not
   there yet is added there first, with a comment.
6. **Sizes come from the class, not from the feature.** No `min-height`, `padding`, `font-size` or
   `border-radius` on a rule that is named after a feature (`button.cancel-yes`). If a button looks
   wrong, it has the wrong class.
7. **Both languages.** Every visible text exists in de-DE and en-GB (`check-messages` enforces it).

## Buttons

A button gets exactly one of these class sets. The guard computes the look of every visible button
(minimum height, padding, font, radius, colours, border) and fails when it is none of these.

| Class set | Use it for | Look (computer / phone) |
|---|---|---|
| `primary` | the one main action of a form ("Download", "Save") | filled light, 14 px bold / 16 px bold, 32 / 44 px high |
| `ghost` | a form's other actions ("Reset", "Cancel" in a window, "Log out") | outlined, 14 px / 16 px, 32 / 44 px high |
| `primary` in a search row | "Download" of a hit | exactly `primary`: 32 / 44 px. No own size. |
| `ghost small` | **every action inside a row or a list**: Cancel, Yes, No, Dismiss, Try again, Check now, Settings, Stop, Mark as read | outlined, 12 px, **32 px high with a mouse, 44 px on a touch screen**, on every page |
| `ghost small danger` | the destructive action in a row (Remove, Delete, "Yes, cancel") | crimson fill, same size as `ghost small` |
| `ghost small queue-handle`, `ghost small priority-toggle`, `ghost small alert-dismiss`, `ghost small modal-close` | the drag handle and the Prio switch of a waiting download, the "x" on an alert chip, the close button of a dialog | exactly `ghost small`; on a touch screen they are also 44 px wide (they are dragged and tapped, #85). With a mouse they are as high as every other small button. |
| `search-thumb-download` | the download icon in the middle of the picture of a search result with a thumbnail (#135, #139) | a round icon on `--scrim`, 48 px on a computer, 54 px on a phone and on touch; only that button |
| `search-group-toggle` | the name of a source in its sticky search header (#139) | plain clickable text with a chevron: no frame, no fill, ink; 32 px high on a computer, 44 px on a phone; only that button |
| `search-channel-link` | the channel name of a YouTube hit in a search row, which opens the channel's popup with all its videos (#150) | plain text in the link colour (gold, like the "Source" link): no frame, no fill, 12 px, as high as its line (its touch reach is a pseudo-element around the text, like the "Source" link's, so the row does not grow); only that button |
| `field-button` | the button **inside** a text field, at its right end, like YouTube's search (#160): the magnifier of the search field (`#search-submit`) and the arrow of the link field (`#submit`) | a bare icon: no fill, no frame, 20 px icon, radius 10, ink; 36 px square on a computer, 44 px on a touch screen; only that button, only inside `.field-box` (see Inputs) |
| `nav-toggle`, `nav-howto`, `nav-menu` | the navigation's own buttons (sub-menu toggle, how-to entry, the phone's menu button) | as in `app.css`; only the navigation uses them |

Rules for buttons:

- Cancel, Yes and No in a question are `ghost small` (Yes: `ghost small danger`), the same as every
  other row action. They have no size of their own.
- A button is never taller or wider than its class says because of a feature rule. Buttons in a line
  are **not stretched** to a taller neighbour (`.row-actions` centres them), so the same class is
  equally high on every page. The 44 px touch size comes only from `@media (pointer: coarse)` in
  `app.css` and applies to **all** `small` buttons at once, never to some rows only (#129).
- A label never wraps inside a button (a taller button than the others): where a phone is too
  narrow, the buttons go one under the other (`.actions`) instead.
- Text on buttons is a verb ("Cancel", "Try again"), short, sentence case.

## Selected: one look ("Auswahl")

Whatever is chosen looks the same everywhere, and it is never yellow (the owner moved the marks from
yellow to light, #129): it is **lighter than its surroundings, with light text, semibold**, exactly
like the active entry of the navigation.

| Where | How |
|---|---|
| active entry of the navigation (`.nav-item`, `.nav-sub-item`, `aria-current`) | `var(--button)` background, `var(--ink)` text, weight 600 |
| the chosen mode of a switch (`.segmented`) | the same |
| a switched-on button (the Prio switch, `aria-pressed="true"`) | `var(--selected)` background and a light border, `var(--ink)` text, weight 600 |
| a ticked box (`.checkbox`, `.settings-source`, the search hits) | `accent-color: var(--ink)`: a light box with a dark tick |

Yellow (`--gold`) stays for links, the badge "High priority" and progress bars; it never marks a
choice. The guard checks every visible ticked box and every chosen mode (`selected`).

## Inputs

Text, password, number and time fields and selects: full width, 44 px minimum height, 16 px text (a
phone does not zoom into 16 px), a 1 px `var(--line)` border, radius 10 px, label above in 13 px
`var(--muted)` (`label.field`). An invalid field gets `aria-invalid="true"` (red border), its message
sits below it in `.error`. Checkboxes use `.checkbox`; a choice of two to four short options uses
`.segmented`.

### A field with its button inside (`.field-box`, #160)

The search field and the link field carry their main action inside, at the right end, as YouTube's
search box does: `<div class="field-box">` holds the `input` and a `button.field-button` (an icon
with an accessible name, "Suchen" / "Search", "Weiter" / "Continue"; `type="submit"`, so Enter in the
field does the same). The frame, the rounding (10 px) and the gold focus ring stay the **input's**
(it is the only framed element; the box itself has no border), the input reserves room on the right
so text never runs under the icon, and the ring also shows when the keyboard focus is on the button,
so it covers field and button together. While a search runs the button is disabled and dimmed. It is
**not** a new framed element: the icon has no fill and no border. The guard knows it as the variant
`field icon (inside the input)` in `design_rules.json`. On a phone the field stays full width and the
button is a 44 px target at its right end.

### Selects and short choices (#160)

**A select is as wide as its chosen text**, not the whole row: `appearance: none`, `width: auto`
(`field-sizing: content`, so it follows the chosen option), `min-width: 5rem`, `max-width: 100%`. The
browser's arrow is gone; our own thin **chevron** (14 px, in the stroke style of the navigation icons:
stroke, no fill, rounded ends) sits at the right end, 12 px from the edge, which is about **14 px after the
text** (`padding-right: 40px`). It is `--muted`, `--gold` on hover and focus, and points up while the list
is open (`select:open`, where the browser knows it). The chevrons are the files `chevron-muted.svg`,
`chevron-gold.svg` and `chevron-gold-up.svg` (a `data:` image is not allowed by the page's CSP). The
frame, the 10 px rounding, the 44 px height, the 16 px text and the gold focus ring are the input's, as
above. There is one theme (dark), so there is no second colour set to keep in step.

**Two to four fixed options are a `.segmented` strip, not a select.** The strip is a radio group
(`<div class="segmented" role="radiogroup" aria-labelledby=… data-choice>` with `input[type=radio]` +
`label` pairs); `segmented.js` gives the group `value` and `disabled` like the select it replaced, and its
`change` event bubbles from the radios. Its labels are short (one word, so the strip fits a 360 px phone
and never wraps); the longer explanation of the chosen option is the `.note` under the strip (the group's
`data-note` names it, each radio carries the text key), which follows the choice and the language. The
arrow keys move the choice (the browser's radio-group behaviour). More than four options, a placeholder
choice ("Choose…"), a list the server fills (resolutions, SponsorBlock modes, notification events,
episodes, the targets of a search hit) and anything with long labels stay selects.

The guard's `select` rule (`selects` in `design_rules.json`, run on every screen) fails a select that
shows the browser's arrow, has no chevron of ours, or has the chevron more than 24 px after the chosen
text.

### The mode switch (`.segmented`)

The switch of the input page (YouTube / Magnet / Podcast) is **exactly as high as a normal button**:
32 px on a computer, 44 px on a phone, frame included (the labels inside are 30 / 42 px). Its chosen
segment is the "Auswahl" look above. The guard counts the switch as a `ghost` button in the
`sameheight` check (`heightLike` in `design_rules.json`).

## Where things sit on every page (#157)

- **No boxes around content.** Rule 2 holds for the search page without exception: no rounded
  border or box around an option, a panel, a hint or a result group. Form controls (buttons, fields)
  keep their look; everything that only opens or closes something is plain text with an arrow.
- **The menu button is at the top left on a phone**, before the logo, as on most websites, and in
  the same place on every page (`.nav-menu`, grid area `menu`). The open panel hangs under it. The
  guard's `corners` rule checks it on every phone screen.
- **The language picker and the VPN dot are in the bottom left corner on every page**, on a computer
  as the foot of the fixed sidebar, on a phone as the last row of the page: the page is at least
  one screen high, so the corner is at the bottom of the screen when the page is short and at the end
  of the content when it is long. It never lies over content or the last row of a list (a fixed
  corner would hide rows while scrolling). The guard checks the position and that it is not over the page.

## Download status under a search hit (#158)

After the download dialog queued a job, the hit shows the job's state in one line under its row
(`.search-hit-progress`); a season group shows a summary line under its header, and each episode its own.

- **Look:** a thin square bar (4 px, `--line` track, `--gold` fill: a line, not a box) and the state's words.
  No frame, no rounded corners, no new button variant. "Done" is the same green "Already downloaded"
  marker words as #138/#150; "failed" is the red `failed: <short reason>` with the existing
  `Try again` (`ghost small`, only for a job that can be retried).
- **States:** queued = the sliding bar and "queued"; running with a percent = a filled bar and
  "downloading · 42 %"; running without one (some torrents, the Mediathek) = the sliding bar and
  "downloading"; filing = a full bar and "being filed"; done = no bar, the marker; failed = no bar, the
  reason. A cancelled or unknown job shows nothing.
- **The one new motion:** while there is no percent, a short segment slides over the track (1.2 s, linear,
  looping). `prefers-reduced-motion: reduce` turns it off: the segment stands still at the left and the
  words carry the state. (The 180 ms disclosure motion of #139 is unchanged.)
- **Data:** the status is read from `GET /api/jobs`, the answer the page already polls every 5 s; the
  poll asks for the 200 newest jobs (instead of 50) only while a hit is queued or running. A job that is
  not in the answer (older than every job in it, or gone) is **unknown**: its line goes away and it is
  not tracked any more; it never stays "queued". Nothing is remembered across a new search or a reload.
- **Screen readers:** the bar is a `role="progressbar"` (with `aria-valuenow` only when a percent is known)
  and the line is not a live region. One hidden live region (`#search-download-live`) says "n downloads
  started" when a batch was queued and "n finished" / "n failed" when the last of them ended.

## Collapsible sections (the search results, #130)

A section that can be closed (the options of the search, every source of the results) has **one
toggle**: a real button with the drawn arrow (`.search-options-arrow`, pointing right when
closed, down when open), `aria-expanded` and `aria-controls`. Every toggle on the search page is the
plain `search-group-toggle` text variant below (#139, #157): the options toggle is only the word
"Sources" (Quellen) with the arrow, no box, no fill, no divider line over the panel, and no count
or hint next to it. The
name of the section is the button's label (in a source it sits inside the heading), so a click on
the name or the arrow toggles. Rules:

- The header of a closed section stays **one line**, also on a phone (the guard checks
  `.search-group-head`): toggle, count, "n selected" (only while closed) and the section's action.
  Where there is no room, the name is cut with an ellipsis first; on a phone the action says "Select
  all" (its accessible name keeps "Select all of this source").
- A source's header **sticks to the top edge** while its section scrolls (#139): `position: sticky;
  top: 0`, an opaque `--bg` background and a `z-index` above the hits. It stays one line, and the
  count and "Select all of this source" stay on it. `html { scroll-padding-top: 64px }` keeps the
  sticky header from covering a row the script or the keyboard focuses.
- A source header's name is **clickable text, not a button-looking control (#139)**: no border and
  no fill, just the chevron and the name. It is still a real `<button>` with `aria-expanded`, the
  normal focus ring and Enter/Space. This is the `search-group-toggle` variant above, only for this
  button. The options toggle ("Sources") uses the same variant (#157). The guard's `plain` rule fails
a disclosure toggle or panel of the search page (`#search [aria-expanded]`, `#search-options`,
`#search-options-panel`) that has a border or a fill.
- **"Select all" of the sources (#159, #160)** sits on the line of the word "Sources", right next to the
  toggle (`.search-options-head`; on a narrow phone the line may wrap), also while the panel is closed:
  the plain `.checkbox` (no new class, no frame, no fill; `accent-color` as every ticked box) with the
  words "Select all". Ticked when every usable source is ticked, **indeterminate** (the browser's dash)
  when only some are, empty when none is; it never counts or touches a source that is switched off. The
  hint "Please choose at least one source." (one `.note` line, `role="status"`) is hidden until the user
  **tries** to search with nothing ticked; then it shows, the sources open and the focus goes to "Select
  all"; it goes as soon as one source is ticked. The search button stays enabled for that attempt (no
  request is sent; the server rejects an empty list with 400 as well).
- The hidden part is `hidden` (and `inert` after the closing animation) and nothing is removed: a
  selection inside stays and counts. A new search opens everything again; the state is not
  remembered.
- No frame and no card: the section is separated by a line above it (`border-top`), as before.

**The episodes of one season (#149)** are grouped inside a source's list with the same pattern, not a
new one: a row with the hit checkbox (the box that selects the season), the section header's text
button (`search-group-toggle`, so the `section header toggle` look of the guard is reused: no new
button variant) with the chevron, and the 180 ms collapse of #139; its rows are the ordinary hit rows,
indented under it, with a small "Complete season" line over the pack hits. Lines, not frames: no
border, no card. The group's text wraps on a phone (the header is a 44 px touch target), the rows
stay inside 360 px, and Tab / Enter / Space work as on any section. The guard screens are
`search-season-group`, `-selected` and `-collapsed`.

**Every disclosure animates the same way (#139).** the search page's "Sources", a source section, the
episodes of a podcast and the navigation's sub-menu all use
one helper (`app/ytp/static/collapse.js`): the panel's height and opacity change over 180 ms
ease-out, and its chevron rotates over the same time. While it runs the panel carries
`data-animating="true"`; a browser test waits for it to go (`Wait For The Collapse`) instead of
sleeping. A single implementation, not one copy per
section. `prefers-reduced-motion: reduce` turns the animation off completely (the CSS transitions
and the helper's timer); the panel then opens and closes at once. After closing it is `hidden` and
`inert`, so a screen reader and the keyboard cannot reach it; focus that was inside goes back to
the toggle. The reason for the short animation is orientation: the eye keeps the panel it just
opened, without the app feeling slow.

## The dialog (#140)

The app has **one dialog style**, used by the download dialog, the subscription Settings window and
the How-to guide (all `dialog.modal`). It is the look of a GitLab modal: a card in the upper middle
of the screen, not a sheet.

```
            (the page behind, dimmed)
        +--------------------------------------+   10 vh from the top, centred, on every screen
        | Download a video                  x  |   header: the title, the close button
        +--------------------------------------+   a thin line
        |  the body scrolls by itself          |   at most 80 vh high in all
        |  ...                                 |
        +--------------------------------------+   a thin line
        |                   [Cancel]  [  Add ] |   footer: the buttons on the right
        +--------------------------------------+
```

- **Position and size:** horizontally centred, 10 vh from the top (a phone too); **no bottom sheet**.
  A computer: 600 px wide (How-to 720, Settings 560). A phone: the screen minus 16 px on each side.
  Corner radius 10 px (the buttons' rounding), a 1 px `--line` border and a quiet shadow, `--panel`
  background; the page behind is dimmed and does not scroll (`body.modal-open`).
- **Header:** the title (`.modal-title`, 17 px) and the **close button** at the right: a real button
  (`ghost small modal-close`, the multiplication sign, `aria-label` "Close"), which does what Esc does.
  On a touch screen it is 44 px wide like the other small icon buttons (the one touch variant of
  `queue-handle`, `priority-toggle` and `alert-dismiss` has one more member).
- **Body:** `.modal-body` scrolls on its own; header and footer stay. Notes `.note`, errors `.error`,
  fields the existing `label.field`, inputs, selects and checkboxes; a question or a count `.job-note`.
  No frame inside the dialog.
- **Footer:** `.modal-foot`, the buttons on the right: `ghost` Cancel (or Close / Not now), then the
  `primary` action (Add / Subscribe / Save / Start). The How-to guide has no footer (nothing to confirm;
  its close button is in the header).
- **Motion:** the dialog rises 8 px and fades in for 120 ms and out the same way (`Modal.close` plays
  the reverse before it really closes); under `prefers-reduced-motion` nothing moves and it opens and
  closes at once. Esc takes the same way out as the buttons (`Modal.attach`).
- **Keyboard and focus:** a native `<dialog>` opened with `showModal()` (`modal.js`): focus stays inside,
  starts at the first field and returns to the button that opened it; the title is `aria-labelledby`,
  every field has a label. Errors stay in the dialog (next to the field, or the line at the top for
  the link itself) and it stays open.
- **The notice line** under the title of the download dialog is reserved for questions about the
  download itself: #138's "Already downloaded. Download again?" is there (see "Download again"). It
  has the existing warning accent (`job-note-warn`, no new variant), so it stands out from the plain
  "Found it. ..." line of the lookup.

### The search in the dialog (#140)

Every download of the search is this dialog (`#dl-search`, built by `search_dialog.js`; 680 px wide
on a computer, the guard allows 560-720):

- **The floating button.** While at least one hit is selected, "Download (n)" (`primary`, the
  ordinary size: 32 px on a computer, 44 px on touch) sits fixed at the bottom right, 16 px from the
  edges; with nothing selected it is gone. The page gets room below its list while it shows
  (`.search.has-selection`), so it never covers the last hit or "Load more". The selection counts
  over every loaded slice; "Select all of this source" takes what is loaded.
- **One hit** (the icon, a plain row's Download button): the hit's title under the header, the target
  list of its kind, the fields of that target filled from the source's suggestion. **An episode** of a
  podcast: its name and show, nothing to fill in.
- **A selection** has a section per kind of download (torrents, files, YouTube videos), each with a
  heading ("2 torrents"), its own target list, and the optional fields **once per section** (empty =
  each hit's own suggestion). A direct series has the numbering (start number, season, "Number them")
  and a list of the numbered episodes to check and change. A hit that cannot go yet is listed with just
  the inputs it misses; sending stops at the first one and names it.
- **Sending** is one request per hit, from the snapshot taken when the dialog opened, with the progress
  ("2 of 5") in the dialog and a result line under every hit's row. All queued: the dialog closes and
  the page's summary line stays. Any failure: the dialog stays open with the summary and the failed
  hits (each with its reason), and its buttons become "Done" and "Close".
- **Subscribe** (a show or a channel) is the same dialog with the input page's podcast or channel
  variant; the row keeps the plain "Subscribed" text.

**The download dialog's content** (the input page, and the search from step B): the input page is only
the link field and a **Continue** button; Continue (or Enter) works out what was pasted (magnet,
YouTube video, YouTube channel, podcast feed; anything else is a message under the field, never an
empty window) and opens the dialog with **only the parts that kind needs**: a magnet first only the
media type and then that type's fields; a video its target, resolution, channel and title (filled in by
the server's lookup, editable) and the optional subscription (with "Load whole channel", #144); a channel the subscribe options and, only
there, "Load whole channel" (#137); a feed its folder, episode, subscription and all-episodes choice.
What shows is one table, `Logic.dialogFields`, applied to the `data-dlg` blocks; what is sent is
`Logic.dialogRequests`, built by the helpers the form always used (no server change).

**Why one style:** the first version of the download dialog was a bottom sheet on a phone and looked
different from the How-to and Settings windows; the owner wanted one dialog style that looks like a
card, so a person learns it once. The guard (`15_design`, rule block `dialogs` in
`design_rules.json`) opens every kind on a computer and on a phone and fails when a dialog is not
centred, not 10 vh from the top, not rounded (8 to 12 px), has the wrong width (560 to 720 px, or the
screen minus 32 px), has no close button with a name in its header, has a footer whose buttons are
not on the right, a body that does not scroll by itself, or reaches the bottom edge of the screen.

## The tile grid (the channel popup, #150)

A **new pattern**, because nothing else in the app lists many things with a picture each in a grid. The
search rows (#135) show one hit per line; the popup that opens from a YouTube hit's channel name shows every
video of the channel, so a grid is what a person expects from a channel page.

- It is a `dialog.modal` (#140): header with the channel's name (its logo when the account follows it)
  and the close button, a body that scrolls, a footer with "Close" and the primary "Download (n)". Width
  as every dialog, but **wider on a computer: up to 1000 px (90 vw on a smaller screen)**, so it shows four or
  more columns like a channel page; the guard allows 560 to 1000 px for `dialog.modal.channel-popup` only (every
  other dialog stays 560 to 720). On a phone it is the screen minus 16 px on each side, like every dialog.
- The grid is `ul.tile-grid`: `repeat(auto-fill, minmax(190px, 1fr))` (four or more in the wide dialog), **two
  columns on a phone (360 px)**. No card and no frame around a tile (lines, not frames); a tile is its
  picture, the title (two lines at most, the whole title is the tooltip), one small line ("3 weeks ago ·
  1.2M views", "Live stream" for a finished stream) and, when it applies, "Already downloaded" (green) or
  "Queued" (warn colour).
- The picture is the search row's `.search-thumb` box (same loading, same missing-picture box, the duration
  badge) and the round `search-thumb-download` icon on it: **no new button variant for it**. The tick box
  sits on the picture's top left corner and is the row checkbox (`.search-select`, ink mark).
- The switch "Videos | Livestreams" is two `ghost small` buttons with `aria-pressed`; the pressed one has
  the existing "switched on" look (the Prio switch's). It shows only when the channel has finished live
  streams.
- More tiles load when the end of the list comes into view (a 24-tile page at a time); the "Load more"
  button is the same thing for the keyboard and for a browser without the observer.
- The channel name that opens the popup is `search-channel-link`: plain text in the link colour, no frame,
  12 px, as high as its line, with a touch reach around the text; only that button (listed in the table above).
- The popup also shows a podcast's episodes (the same grid, no Livestreams switch, the duration badge is the
  episode's). "Subscribe" sits in a toolbar line at the top of the body (a `ghost small` button; "Subscribed" as
  a plain note once the account follows it).
- Guard screens: `search-results-channel-link`, `channel-popup`, `channel-popup-streams`,
  `channel-popup-selected`, on a computer and on a phone.

## The playlist popup (#156)

**No new pattern, no new variant.** A YouTube playlist is shown in the channel popup above (`dialog.modal.channel-popup`,
the tile grid): same header, same body, same footer, same widths (up to 1000 px on a computer, the screen minus 16 px on a
phone), the same pictures, tick boxes and marks. What differs:

- The header is the playlist's title (no logo). There is **no Videos | Livestreams switch**: a playlist has one list, in
  the playlist's order (never sorted by date), and each tile's small line names **its own channel** ("Blender · 1.2K
  views"), because a playlist mixes channels. Shorts are never in the list.
- The toolbar line at the top of the body holds **"Select all"**: a `ghost small` button like "Subscribe" (no new
  variant). It takes **every** video of the playlist, also those not scrolled to yet (it loads the rest first and says so in
  the status line), and turns into **"Clear selection"** while everything is selected: the label says what a click does.
  "Subscribe" joins it in the same line with the subscription part of #156.
- **The footer's "Download (n)"** opens the same download dialog as every selection (one section of YouTube videos, its
  own target list; for music the artist is the channel without " - Topic" and the album starts as "Singles").
- **From 50 videos on** the dialog's Download is not 50 requests but a **paced run**, and it asks first: the dialog's own
  notice line (`.job-note-warn`) says how many videos, how big (an estimate), how slowly they come and what is left out,
  and the primary button reads **Start**, the cancel button **Not now** (the question of "Load whole channel", #137,
  in the same dialog). Nothing is queued before Start. Changing any choice in the dialog withdraws the question. The
  shared "title" field is not offered for a run (every video keeps its own title).
- In the **video link's dialog** a link that carries a loadable `list=` has one more row action, **"Whole playlist"**
  (`ghost small`, under "All videos of the channel"), which closes the dialog and opens the popup. A mix (`list=RD...`)
  or a personal list is no playlist: the video stays a video.
- A link that cannot be loaded is a message under the field, never an empty window: a mix, a personal list (Watch later,
  Liked videos, favourites; they need a login) and an incomplete link have their own texts; a private playlist and
  a bot check are said in the popup.
- Guard screens: `dialog-video-playlist`, `playlist-popup`, `playlist-popup-selected`, `playlist-dialog-selection`,
  `playlist-dialog-run-question`, on a computer and on a phone.

## Subscribing to a playlist (#156)

**No new pattern, no new variant.** It reuses the dialog, the popup and the subscription row.

- **"Subscribe"** in the playlist popup's toolbar line (`ghost small`, where a channel popup has it) opens the one
  download dialog's **playlist variant** (`dl-playlist`): the target (Videos or Music: audio only), the resolution
  where the account may choose (not for music, which is audio only), and the checkbox **"Load whole playlist"** with
  its note, like a channel's "Load whole channel"; `Cancel` and the `primary` **Subscribe** in the footer. The page
  sends only the playlist's id (the server's own answer of the probe) and these choices. When it is done the dialog
  closes and the popup's toolbar says **"Subscribed"** (plain text, as for a channel).
- **The row** on the subscriptions page is a channel's row in its own group "Playlists": the circle with the first
  letter, the title, one small line (Videos by channel or Music (audio only) · last check · resolution for videos ·
  "12 videos known, 2 loaded since subscribing" and, when some left the playlist, ", 3 no longer in the playlist"),
  and the buttons in the one `.row-actions` line: **Check now**, **All videos** (the popup of the subscription, asked by
  its id; it says "Subscribed", has no Subscribe), **Load whole playlist** and **Remove** (two clicks). **There is no
  Settings window** for a playlist: target and resolution are chosen when subscribing; to change them, remove it and
  subscribe again.
- **Load whole playlist** is #137's inline question with the playlist's own words (counting, "40 videos are not
  downloaded yet ...", Start / Not now), then the run line "Whole playlist: 12 / 56 · running" with Pause / Continue
  / Cancel loading (two clicks). No new look.
- Guard screens: `dialog-playlist-subscribe`, `subscriptions-playlist`, `subscriptions-playlist-run-question`,
  `subscriptions-playlist-run`, on a computer and on a phone.

## Download again (#138)

No new look: the question is the dialog's notice line (`#dl-notice`) and the buttons the dialog
already has. After a submit that the server answers "already downloaded" the dialog stays open, the
notice says "Already downloaded. Download again?" (a selection of the search: "3 of them already
downloaded: download again?", **one** question for all), the primary button reads "Download again"
and Cancel reads "No"; Yes sends again, No closes the dialog and changes nothing. On the job list a
finished download's row gets a **Download again** button (`ghost small`, in the row's actions) and
its question is the cancel question's row question (`.job-confirm`: the text, a `ghost small` Yes
and No, no frame, no sizes of their own; "No" has the focus). Neither is red: nothing is lost.
The guard opens both (`dialog-download-again`, `job-download-again`, `job-download-again-question`,
on a computer and on a phone).

## The subscription block of a video (#144)

The download dialog of **one** YouTube video (the input page's video, a hit's Download in the search;
never a selection of several, never a music track) holds one block, built once in `index.html`
(`#yt-subscribe-row`): the checkbox "Subscribe to the channel" and, ticked, its options (resolution,
older videos) and the checkbox "Load whole channel". The search moves this same node into its dialog
and puts it back when the dialog closes, so the two cannot drift. Which part shows is the table
`Logic.dialogFields` (`follow`, `followed`, `run`, `whole`, `subResolution`, `backfill`); the block is
nothing new: checkboxes, notes and the sub-option indent the input page already had.

A channel the account follows already shows "Channel already followed." in the `job-note` (green)
accent instead of the checkbox: with no active run the checkbox "Load whole channel" (the question of
#137 after the download, no second subscription), with a running or paused run the run's own line
("Back catalogue: 120 / 840 · running") and nothing to tick. The guard opens the block ticked, the
followed channel with its run, and the search's video dialog (`dialog-video-subscribe-whole`,
`dialog-video-followed`, `search-video-dialog-subscribe`; computer and phone).

## A result with a thumbnail (the search, #135)

A hit of a source that has pictures (YouTube, Internet Archive, Wikimedia Commons, LibriVox, and
The Pirate Bay when `TMDB_READ_TOKEN` is set) is a taller row (`.search-hit-with-thumb`): the
picture on the left, the text on the right. A source without pictures (MediathekView, and The
Pirate Bay without a token) keeps the compact one-line row and its ordinary `primary` Download
button, unchanged.

- **The picture** (`.search-thumb`) is 16:9, 220 px wide on a computer and 128 px on a phone
  (never more than 140), `border-radius: 8px`, `object-fit: cover`, on `--panel` so a picture that
  is still loading or has failed takes the same box and the row does not jump. It is one of the
  elements that may have rounded corners and a background (`framed` in `design_rules.json`), like
  the subscription logo, not a frame around a section. The image comes only from the app's own
  `/api/search/thumb` (lazy, no text alternative: the title is next to it).
- **The poster variant** (`.search-thumb.search-thumb-poster`, #145) is the one portrait form:
  **2:3**, 140 px wide on a computer (210 px high) and 96 px on a phone (144 px high). It keeps the
  same box, 8 px radius, `--panel`, `object-fit: cover`, fade-in and centred 48/54 px download
  icon. The Pirate Bay sends no duration, so these rows have no duration badge. The source's
  picture is a TMDb poster; no address of TMDb reaches the browser.
- **TMDb attribution** (`.search-attribution`, #145): when a selected source can serve TMDb
  pictures, one quiet `.note` line under the results carries the local TMDb logo (14 px high) and
  the required notice in German and English. The logo is a brand mark, the one exception to
  "colours only from the variables"; it is not a control, has no button size and no focus ring. No
  external image or link is loaded: the logo is a local `/static/tmdb-logo.svg` and the CSP stays
  `img-src 'self'`.
- **The duration** is a small badge in the bottom right corner of the picture
  (`.search-thumb-duration`, 12 px on `--scrim`, square corners); it is not repeated in the meta line.
- **The text column**: the checkbox and the title (at most two lines), the small line (channel or
  creator, size, date, the link to the source), a description of at most two lines in muted 13 px,
  only where the source sent one. The checkbox, the "already queued" result and the errors are as in
  every row; the result sits under the whole row. The target list and the fields are not in the row:
  they are in the download dialog (#140, below).
- **The download icon** replaces the Download button for these hits: a real `<button>`
  (`.search-thumb-download`) **in the middle of the picture**, horizontally and vertically, with the
  arrow drawn in the page, `aria-label` "Download: <title>" (and as a tooltip) and the normal focus
  ring (#139). It opens the download dialog for that hit (`aria-haspopup="dialog"`, #140). On a
  computer it is transparent until the pointer is over the picture or the keyboard focus is on the
  icon (it stays in the tab order, only invisible); on a phone, and wherever there is no hover
  (`pointer: coarse`), it is always visible. The duration badge stays in the bottom right corner,
  away from the centred icon: on a phone it is a little smaller (11 px) so the 54 px circle and the
  badge never touch, and the guard measures it (`thumbs` in `design_rules.json`: the badge is in the
  corner and its nearest point is outside the icon's circle).
  A picture fades in over 180 ms when it has loaded (#142); the box keeps its size, so nothing
  shifts. `prefers-reduced-motion: reduce` turns the fade off (the picture is simply there).
- **A new button variant, with its reason.** The icon is round, sits on a picture and has no text, so
  none of the variants above fits: it is a **48 px** circle on `--scrim` with the ink colour on a
  computer and **54 px** on a phone and on a touch screen (within the owner's 52–56 px), with a
  24/26 px arrow. The guard lists it as its own variant, reserved for
  `button.search-thumb-download`.

## Podcasts in the search (#136)

A podcast hit is a show, so it gets the picture row of #135 **without** a checkbox and without the
download icon: the artwork (the neutral box when it has none), the title, a meta line (author,
number of episodes, last update, the link to the source), a description, and a line of actions:

- **Subscribe** (`ghost small`) opens the download dialog's podcast variant (#140: the folder name and
  "also take older episodes", 0 to 20; the same window as the input page's feed variant). When the
  account already follows the show the button
  is replaced by the plain text "Subscribed" (`.search-subscribed`, a tick and a semibold 12 px text,
  as high as the button it replaces). The result line under the row says what happened, with the
  texts of the subscription pages.
- **Episodes** (the plain `search-group-toggle` text with the arrow, #157) opens the list of the newest 5
  episodes under the show, indented and separated by spacing (no line, #139); **+20 more** (`ghost small`) adds 20 per
  click until the list ends. An episode is a picture row like a hit's: its own picture or the show's,
  the duration badge, the **download icon** (the `search-thumb-download` variant, no new one) and a
  result line; no checkbox. The icon opens the dialog, which names the episode and its show and has
  nothing to fill in; Download queues it, the row says "queued as job #N" or that it is already in the
  system, and an error stays in the dialog.
- A YouTube video hit also gets **Subscribe to channel** (`ghost small`) in its text column; it opens the
  dialog of the input page's channel variant (name, type video or podcast, audio only, resolution when
  the account may choose, older videos, "Load whole channel"), sent to `/api/search/subscribe`.
- A show is not a file: a source of shows has no "Select all", and the bulk selection never holds one.
- A source without its API key stays in the list, greyed out, with "API key missing" in the place of
  "Switched off by an admin" (also in the admin's list); it is a hint, never an error colour.

No new button variant, frame or size: every action is an existing `ghost small` row action and the
episode icon is the #135 variant. The guard checks a show with its actions, the open subscribe
dialog, the open episode list (on a computer also with the pointer on an episode) and the video's
channel dialog, on a computer and on a phone.

## The search page's lines, count and channel (#139)

- **The hit count shares the Search button's line.** "3 hits" sits on the same line, immediately
  left of "Search"; it has no row of its own. On a phone the line may wrap, but nothing runs past
  the screen. The same status element still carries a search error or "Searching …", so its focus
  and `aria-live` behaviour is unchanged (see Focus).
- **A YouTube hit shows its channel** in the small meta line, like the other sources show a
  creator or author. The channel is the `channel` (or `uploader`) field of the flat search entry,
  cleaned on the server and set with `textContent` like every other untrusted field; when the entry
  has none, the line stays as it is.
- **No separator lines between hits.** The hits of a source are separated by spacing (a 6 px grid
  gap), not by a line. Only the source sections are separated, by their `border-top`. The "load
  more" row and the podcast episode list have no line of their own either; the episode list is
  indented under its show. The guard checks that a hit draws no border (`separator`).

## Snappy search (#142)

- **A source's section appears as soon as that source answers.** While it is still being asked,
  its section shows one quiet line, "lädt …" / "loading …", in the text style (`.note`); the
  section order stays the registry order, so nothing jumps. A source that answers with no hits
  and no warning takes its empty section away again.
- **The first answer shows 10 hits per source.** "Weitere Treffer laden" adds 25; the source is
  asked for whole 50-hit pages and the server takes the slices from its cache, so the +25 costs no
  second source request. "Alle laden" and the caps are unchanged. YouTube's first request is the
  small one (`ytsearch10`); after that it asks for 50 and 100, never more often than before.
- **Thumbnails fade in** when they arrive (see the picture row above). The first ten hits of a
  source are warmed in the background, behind the browser's own requests; that is not visible.

## Surfaces (#134)

The page sits on `--bg`, a little darker than before. The navigation — the computer's `.sidebar`
and the phone's menu panel (`.topnav.open`) — has its own surface, `--nav-bg`: lighter and greyer,
so the menu stands apart from the content. Only colours change: no new frame, border or layout.

Contrast on the two surfaces (WCAG): ink 13.7:1 / 11.3:1, muted text 7.0:1 / 5.8:1, links and the
gold focus ring 7.2:1 / 5.9:1, `--line` (control and separator lines) 3.8:1 / 3.2:1. The navigation
highlight keeps its light text and semibold weight on `--button` (10.0:1). The guard checks that a
visible navigation surface is **lighter than the page** (`surface`); the phone's open menu makes the
same check in `14_layout.robot`, which also keeps its picture.

## Loading a channel's whole back catalogue (#137)

A YouTube channel row on the subscriptions page gets one more action in its `.row-actions` line:
**Load whole channel** (`ghost small`). It never makes the row taller:

- The question is inline, as plain text under the row (`.job-note`, 13 px): "Counting the
  channel's videos …", then "840 videos are not downloaded yet, about 310 GB (estimate) ...", the
  one line about waiting new videos and, if something was left out, a line about that. The buttons
  of the question are the row's own `ghost small` ones, **Start** and **Not now**, in the place of
  the other actions. An error is a `.job-error` line with **Close**.
- While a run exists the row has one `.job-meta` line, "Back catalogue: 120 / 840 · running"
  (", 3 failed"; paused with its reason and the time it continues), and the actions
  **Pause / Continue** and **Cancel back catalogue** (`ghost small danger`, two clicks: the label
  changes to "Really cancel?" and a line says what stays). The row's other actions stay.
- A job of a run says "Back catalogue" in the meta line of the job list. No badge, no colour.

No new variant, frame or size: only existing classes. The guard checks the row with the question
open, a running and a paused row, on a computer and on a phone, where the actions may wrap like
those of every subscription row.

## Subscription logos (#133)

A YouTube or podcast subscription is a two-column row: the stored logo sits in its own column on
the left, 112 × 112 px on a computer and 72 × 72 px on a phone, `border-radius: 50%`,
`object-fit: cover`, vertically centred and about the row height minus its padding. The name, the
meta line, "Followed by" and the actions stack in the right column, as before. Without a stored
picture the same circle in the same position shows the first letter of the name on `--button`, so
rows with and without a logo line up. A Mediathek programme row grows tall (the open list of episodes),
so its logo sits at the top of the row (`sub-row-top`) instead of the middle. The logo is no control: no action, no focus ring, no button
size of its own. It is one of the elements that may have rounded corners and a background (see
below), not a frame around a section.

## Lines, not frames

| Element | Separator |
|---|---|
| a section inside a page (`.panel`, `.jobs`) | one line above it, none above the first |
| a row in a list (`.job`) | one line below it, **none under the last row** (#83) |
| a status band (`.dash-status`) | line above and below, nothing doubled right under it |
| a failed row | a 3 px red bar on the left (`.job-failed`), no outline |

These may have a frame or rounded corners, and nothing else: form controls (`button`, `input`,
`select`, `textarea`, `.segmented`), the logo and account chip, the subscription logo
(`.sub-logo`, the picture and its fallback circle), the thumbnail of a search result
(`.search-thumb`, #135) and its poster form (`.search-thumb-poster`, #145), the status dots and
the VPN dot, the
navigation highlight (`.nav-item`, `.nav-sub-item`), the storage bar with its swatches, the priority
badge, windows (`dialog`) and the code chip inside the how-to window. The list is `framed` in
`design_rules.json`; adding to it is a design decision.

## Focus

A real control (button, field, select, link, the mode switch) shows the gold keyboard focus ring.
Text the script focuses so a screen reader reads it (the status line of the search, `tabindex="-1"`)
shows **no ring**: it is no control, and a ring after every search looks like a frame. One rule in
`app.css` covers every such target; do not add a ring per element. The guard fails (`focusring`)
when the focused element of a screen is no control and has an outline or a shadow ring.

## Spacing and type

- Space between buttons of a line: 8 px (`.row-actions`). Between rows: 10 px padding above and
  below. Between form fields: 12 to 14 px.
- Type sizes: page title 34 px, section title 17 px, row name 15 px, text and computer buttons 14 px,
  notes and questions 13 px, meta lines and small buttons 12 px, inputs and phone buttons 16 px.
- Touch (`pointer: coarse`, so a phone or a tablet, not a narrow desktop window): every button is at
  least 44 px high, the small ones too, in rows and outside rows. With a mouse: 32 px for `small`
  and the form buttons, 44 px for inputs.

## What the guard checks (`tests/ui/robot/15_design.robot`)

On a computer (default window) and on a phone (360 px), for every page and tab, the sign-in page,
and the open states (the cancel question, the two-step remove, the subscription Settings window and
the how-to window), and for the search results with pictures (mixed with a source without, the
second one with the pointer on a picture so the icon shows), the 2:3 poster screen (#145), and the
podcast results (#136: a show,
its subscribe dialog, its open episodes and the channel dialog of a video), the download dialog
of every kind and the search's own (a hit, a selection of mixed kinds, a show, a channel; #140, above),
and the question "download again" in the dialog and in the job list (#138):

- **frame**: a visible element that is not on the `framed` list has a border on three or more sides,
  or rounded corners together with a border or a background;
- **variant**: a visible button whose computed look is none of the variants above, or is a
  variant that is reserved (`only`) for other buttons;
- **focusring**: the focused element is no control but shows a focus ring;
- **surface**: a visible navigation surface (`.sidebar`, the phone's open `.topnav`) is not lighter
  than the page's background;
- **plain**: a disclosure toggle or panel of the search page has a border or a fill (#157);
- **corners**: on a phone the menu button is not at the top left, or the language picker and VPN dot
  are not in the bottom left corner or lie over the page (#157);
- **sticky**: a source header (`.search-group-head`) is not `position: sticky` at `top: 0`, or has
  no opaque background of its own (#139);
- **separator**: a hit (`#search-results .search-hit`, `.search-episode`) still draws a border of
  its own (#139);
- **thumb**: a picture's duration badge is not in the bottom right corner of the picture or covers
  its download icon (#140);
- **oneline**: the buttons of a download row (`#dash-active-list`, `#dash-recent-list`) or of the
  header of a search source (`.search-group-head`) are not in one line. (The rows of the subscriptions and the users may wrap on a narrow phone; they have
  four buttons.)
- **sameheight**: the same variant is equally high (drawn, ±1 px) on every screen of the run. The
  first screen that shows a variant sets its height; a later screen that shows another height fails
  with both screens named. This is what catches a button that is stretched in one list and not in
  another, or a label that wraps.

Every screen is saved as a picture, `reports/robot/screenshots/<desktop|phone>-<screen>.png`. The
`test:ui` job keeps them as a CI artifact (`reports/`, two weeks): **look at them** when you change
the UI, the check cannot tell what is ugly, only what is inconsistent.

## Changing the rules

1. Make the UI change inside the existing classes if you can.
2. If a new variant or a new framed element is really needed: add it to the table above, to
   `tests/ui/lib/design_rules.json`, and say why in the merge request (what the existing classes
   could not do).
3. Look at the screenshots of the changed screens in the artifact.
