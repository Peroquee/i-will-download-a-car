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
5. **Colours only from the variables** in `:root` of `app/ytp/static/app.css` (`--ink`, `--muted`,
   `--line`, `--gold`, `--bad`, `--good`, `--danger-bg` ...). A colour that is not there yet is added
   there first, with a comment.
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
| `ghost small` | **every action inside a row or a list**: Cancel, Yes, No, Dismiss, Try again, Check now, Settings, Stop, Mark as read | outlined, 12 px, 32 px high, on both |
| `ghost small danger` | the destructive action in a row (Remove, Delete, "Yes, cancel") | crimson fill, same size as `ghost small` |
| `ghost small queue-handle`, `ghost small priority-toggle` | the drag handle and the Prio switch of a waiting download | `ghost small`, but 44 x 44 px minimum: they are touched and dragged (#85). Nothing else uses 44 px in a row. |
| `ghost small alert-dismiss` | the "x" on an alert chip | `ghost small`, at least 44 px wide |
| `nav-toggle`, `nav-howto`, `nav-menu` | the navigation's own buttons (sub-menu toggle, how-to entry, the phone's menu button) | as in `app.css`; only the navigation uses them |

Rules for buttons:

- Cancel, Yes and No in a question are `ghost small` (Yes: `ghost small danger`), the same as every
  other row action. They have no size of their own.
- A button is never taller or wider than its class says because of a feature rule. In a line the
  tallest button (the 44 px handle) sets the line's height; the others stretch to it, that is the
  line's height, not a size of theirs.
- Text on buttons is a verb ("Cancel", "Try again"), short, sentence case.

## Inputs

Text, password, number and time fields and selects: full width, 44 px minimum height, 16 px text (a
phone does not zoom into 16 px), a 1 px `var(--line)` border, radius 10 px, label above in 13 px
`var(--muted)` (`label.field`). An invalid field gets `aria-invalid="true"` (red border), its message
sits below it in `.error`. Checkboxes use `.checkbox`; a choice of two to four short options uses
`.segmented`.

## Lines, not frames

| Element | Separator |
|---|---|
| a section inside a page (`.panel`, `.jobs`) | one line above it, none above the first |
| a row in a list (`.job`) | one line below it, **none under the last row** (#83) |
| a status band (`.dash-status`) | line above and below, nothing doubled right under it |
| a failed row | a 3 px red bar on the left (`.job-failed`), no outline |

These may have a frame or rounded corners, and nothing else: form controls (`button`, `input`,
`select`, `textarea`, `.segmented`), the logo and account chip, the status dots and the VPN dot, the
navigation highlight (`.nav-item`, `.nav-sub-item`), the storage bar with its swatches, the priority
badge, windows (`dialog`) and the code chip inside the how-to window. The list is `framed` in
`design_rules.json`; adding to it is a design decision.

## Spacing and type

- Space between buttons of a line: 8 px (`.row-actions`). Between rows: 10 px padding above and
  below. Between form fields: 12 to 14 px.
- Type sizes: page title 34 px, section title 17 px, row name 15 px, text and computer buttons 14 px,
  notes and questions 13 px, meta lines and small buttons 12 px, inputs and phone buttons 16 px.
- Touch: on a phone every control that is not in a row is at least 44 px high. In a row the small
  buttons are 32 px; the handle and Prio stay 44 px.

## What the guard checks (`tests/ui/robot/15_design.robot`)

On a computer (default window) and on a phone (360 px), for every page and tab, the sign-in page,
and the open states (the cancel question, the two-step remove, the subscription Settings window and
the how-to window):

- **frame**: a visible element that is not on the `framed` list has a border on three or more sides,
  or rounded corners together with a border or a background;
- **variant**: a visible button whose computed look is none of the variants above, or is a
  variant that is reserved (`only`) for other buttons;
- **oneline**: the buttons of a download row (`#dash-active-list`, `#dash-recent-list`) are not in
  one line. (The rows of the subscriptions and the users may wrap on a narrow phone; they have
  four buttons.)

Every screen is saved as a picture, `reports/robot/screenshots/<computer|phone>-<screen>.png`. The
`test:ui` job keeps them as a CI artifact (`reports/`, two weeks): **look at them** when you change
the UI, the check cannot tell what is ugly, only what is inconsistent.

## Changing the rules

1. Make the UI change inside the existing classes if you can.
2. If a new variant or a new framed element is really needed: add it to the table above, to
   `tests/ui/lib/design_rules.json`, and say why in the merge request (what the existing classes
   could not do).
3. Look at the screenshots of the changed screens in the artifact.
