# Accessibility

This project has two user interfaces — a terminal dashboard and a local browser
workbench — plus a set of documents. This statement describes what is supported
today, what is limited, and how to report a barrier.

Every claim below was checked against the source before publication. Where a
widely expected feature is **absent**, it is listed as absent rather than
described as future work.

## Supported environments

### Terminal (`studio.py`)

The dashboard writes plain text to standard output. Measured properties:

- **No ANSI escapes at all.** `studio.py` contains zero escape sequences, so it
  is colour-free by construction: there is no styling to disable, and nothing to
  configure for a screen reader or a pipe. (`NO_COLOR` is therefore not a
  supported variable — there is no colour to turn off.)
- **No Unicode box drawing.** Status is conveyed with words, not glyphs, so the
  dashboard renders identically in a terminal with limited character support.
- Layout assumes a terminal of at least 80 columns. Narrower terminals wrap
  rather than truncate.

### Browser workbench (`run_local_studio.sh`)

The workbench at `http://127.0.0.1:8765` is hand-written HTML, CSS, and vanilla
JavaScript. Measured properties of `local_studio/web/`:

| Property | State |
| --- | --- |
| `<html lang="…">` | present |
| Viewport meta | present |
| External assets (CDN, fonts) | **none** — zero external `src`/`href` |
| Live regions (`aria-live`, `role="status"`) | 5 |
| `<label>` elements | 10 |
| `aria-label` / `aria-labelledby` | 6 |
| Text contrast (WCAG 1.4.3) | every text colour is at least 4.5:1 on its surface |
| Focus ring | solid 3 px outline with a white halo on every focusable element |
| `prefers-reduced-motion` | honoured |
| Width breakpoints | 2 |

Keyboard access relies on native elements rather than scripted focus management.
Status messages use live regions, so a result is announced after an action
instead of appearing silently.

Two checks keep these properties true. `tests/test_web_accessibility.py` runs in
the unit suite and reads the markup and the stylesheet. The `Accessibility`
workflow starts the workbench, drives it through a context preview and an
evaluation-gate check, and scans each state with axe-core against WCAG 2.1
Level A and AA; a violation fails the build.

### Windows (WSL 2)

The terminal dashboard runs in the WSL terminal and writes the same plain
text. The browser workbench is opened in the Windows browser through WSL's
localhost forwarding, so the page, its keyboard order and its live regions are
the ones described above. No screen-reader testing on WSL is on record.

## Known limitations

These are gaps, not commitments:

- **No data tables in the workbench.** It renders 0 `<table>` and 0 `<th>`
  elements; results are presented as definition lists and prose. This avoids
  unlabelled tables but means structured comparison relies on reading order.
- **No automatic colour-scheme switching.** `prefers-color-scheme` is not
  implemented (0 matches); the workbench uses one palette. If you force a dark
  mode at the OS level, the page will not follow it.
- **No `<fieldset>`/`<legend>` grouping.** Controls that belong together are
  marked up individually with labels rather than as a named group.
- **The Swagger UI page at `/docs` is not fully accessible.** It is a vendored,
  unmodified `swagger-ui-dist` bundle. Its keyboard navigation is partial and its
  focus order does not always follow the visual order. This is an upstream
  limitation. If you need the API contract without it, read `/openapi.yaml`.
- **The automated checks are not a screen reader.** The unit test checks the
  markup and the stylesheet; the axe-core scan checks the rendered page in four
  states. Neither tests reading order after a dynamic update, whether a status
  message is announced at the right moment, or a keyboard trap that appears
  only in a sequence of actions. Those need the screen-reader testing listed
  next.
- **No screen-reader testing on record.** ARIA usage follows the specification
  but has not been verified with NVDA, JAWS, or VoiceOver. Reports from users of
  those tools are the most useful feedback available.

## Reporting a barrier

Open an accessibility issue and describe:

1. What you were trying to do.
2. What happened instead.
3. The assistive technology involved, if any.
4. Your operating system and browser or terminal.

If you prefer not to open a public issue, use the private channel in
[`SECURITY.md`](SECURITY.md) and say the report concerns accessibility.

A barrier that prevents someone from using the tool is treated as a bug and
prioritised above new capability.

## Standards referenced

- [WCAG 2.1 Level AA](https://www.w3.org/TR/WCAG21/) — the target for the
  browser workbench.
- [WAI-ARIA 1.2](https://www.w3.org/TR/wai-aria-1.2/) — followed for live
  regions.
