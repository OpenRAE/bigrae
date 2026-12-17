# BigRAE brand guidelines

Diataxis purpose: reference for designers and contributors.
Issue: [#714](https://github.com/OpenRAE/bigrae/issues/714).
Direction: B, Clarity. The maintainer selected it on 2026-12-17.

This guide defines the BigRAE visual identity.
It contains the mark, wordmark, palette, typography, icons, voice, and asset provenance.
It does not change the product.
Runtime adoption of these values is separate work under UX-001 and UX-002.
The [identity preflight](../ux-002-oss-visual-identity-preflight.md) states the adoption boundaries.

## Name

Write the product name as **BigRAE**.
Do not write it as `Bigrae`, `BIGRAE`, or `Big RAE` in text.
The wordmark artwork is the only permitted visual form of the name.

## Mark and wordmark

The mark is two interlocking brackets.
The brackets frame a selected object and its connections.
The wordmark is "BigRAE" in Source Sans 3 Semibold, converted to outlines.

### Asset files

All assets are SVG files in this directory.
Each file is the single source for its use.
Generate raster sizes, for example PNG favicons and the social-card PNG, from these files at release time.
Do not edit generated rasters as sources.

| File | Use | Background |
| --- | --- | --- |
| [`bigrae-logo.svg`](bigrae-logo.svg) | Primary lockup: mark and wordmark | Light surfaces |
| [`bigrae-logo-on-dark.svg`](bigrae-logo-on-dark.svg) | Primary lockup | Dark surfaces |
| [`bigrae-logo-black.svg`](bigrae-logo-black.svg) | Monochrome lockup | Light surfaces, one-colour print |
| [`bigrae-logo-white.svg`](bigrae-logo-white.svg) | Monochrome lockup | Dark surfaces, the brand field |
| [`bigrae-mark.svg`](bigrae-mark.svg) | Mark alone, 24 px and larger | Light surfaces |
| [`bigrae-mark-black.svg`](bigrae-mark-black.svg) | Monochrome mark | Light surfaces |
| [`bigrae-mark-white.svg`](bigrae-mark-white.svg) | Monochrome mark | Dark surfaces, the brand field |
| [`bigrae-mark-small.svg`](bigrae-mark-small.svg) | Simplified mark, 16 px to 23 px | Light surfaces |
| [`favicon.svg`](favicon.svg) | Browser tab icon on a filled tile | Any |
| [`bigrae-social-card.svg`](bigrae-social-card.svg) | 1200 × 630 px social preview | Self-contained |

### Geometry

| Asset | Grid | Stroke | Notes |
| --- | --- | --- | --- |
| Mark | 22 × 24 units | 6 units | Master geometry. Monochrome and lockup files use the same path. |
| Small mark | 16 × 16 px | 3 px | Integer coordinates. Edges align to the pixel grid at 16 px and 32 px. |
| Favicon | 16 × 16 px | 2 px | White mark on a Primary tile with a 3 px corner radius. |

In the lockup, the mark height is 1.15 × the wordmark cap height.
The mark is centred on the cap height.
The gap between the mark and the wordmark is 0.36 × the mark width.
The wordmark uses a tracking of −10 units per 1000 units of font size.

### Clear space and minimum size

Keep a clear space around the lockup equal to the cap height of the wordmark.
Keep a clear space around the mark equal to half its width.
Put no text, edge, or other graphic in the clear space.

| Asset | Minimum size |
| --- | --- |
| Lockup | 20 px high |
| Mark | 24 px high |
| Small mark | 16 px high |

Each minimum size applies to the file as a whole.
For a mark alone below 24 px, use the small mark, not the mark.

### Incorrect use

Do not stretch, rotate, outline, or add effects to the mark or wordmark.
Do not change the colours of an asset file.
Use another asset file for a different background.
Do not put the lockup on a photograph or a pattern.
Do not set the name in another font to imitate the wordmark.

### Accessibility of the mark

Each asset file has a `<title>` and an `aria-label`.
When adjacent text shows the name, hide the mark from assistive technology.
A linked mark alone needs an accessible name, for example `BigRAE home`.

## Colour palette

### Brand colours

| Name | Value | Role |
| --- | --- | --- |
| Ultramarine | `#304eaf` | Primary colour on light surfaces. Mark, actions, links, focus. |
| Ultramarine Light | `#b0c4ff` | Primary colour on dark surfaces. |
| Ink | `#19263d` | Secondary colour. Wordmark and text on light surfaces. |
| Porcelain | `#f4f6fa` | Neutral canvas on light surfaces. |
| Night | `#171d2c` | Neutral canvas on dark surfaces. |

### Brand field

The brand field is a linear gradient for covers, sign-in artwork, and the social card.

| Stop | Value |
| --- | --- |
| 0% | `#1637a3` |
| 62% | `#315ad6` |
| 100% | `#506dad` |

Put only white (`#ffffff`) text or white asset files on the brand field.
Do not use the brand field behind controls, tables, diagrams, or body text in the product.

### Interface roles

Both themes are supported.
The "Current token" column names the existing token in `shifter/shifter_platform/frontend/src/index.css` that a later adoption will change.
"New role" means that the runtime has no token for the role yet.

| Role | Light | Dark | Current token |
| --- | --- | --- | --- |
| Canvas | `#f4f6fa` | `#171d2c` | `--background` |
| Surface | `#ffffff` | `#1d2537` | `--card`, `--popover` |
| Raised surface | `#eef1f8` | `#283349` | `--muted` |
| Text | `#19263d` | `#edf2f7` | `--foreground` |
| Secondary text | `#56647b` | `#a6b2c1` | `--muted-foreground` |
| Divider | `#ccd4dd` | `#3e4a62` | `--border` |
| Control outline | `#7d8998` | `#7c8aa3` | `--input` |
| Primary | `#304eaf` | `#b0c4ff` | `--primary` |
| Primary hover | `#263f91` | `#c7d5ff` | New role |
| On primary | `#ffffff` | `#182748` | `--primary-foreground` |
| Secondary fill | `#e9eefc` | `#303d60` | `--secondary` |
| On secondary | `#1d347f` | `#dbe4ff` | `--secondary-foreground` |
| Selection | `#e9eefc` | `#303d60` | `--accent` |
| Focus ring | `#304eaf` | `#b0c4ff` | `--ring` |
| Link | `#304eaf` | `#b0c4ff` | New role |
| Destructive fill | `#ab3038` | `#ffaaaa` | `--destructive` |
| On destructive | `#ffffff` | `#3a1218` | `--destructive-foreground` |

Divider is decorative.
Do not use it as the only boundary of a control.
Use Control outline for control boundaries.

### Status colours

Status colours map to the intents in `shifter/shifter_platform/frontend/src/app/state-map.ts`.
Always show a status with a text label or an icon as well as a colour (UX-014).

| Status | Intent | Light text | Light fill | Dark text | Dark fill | Current token |
| --- | --- | --- | --- | --- | --- | --- |
| Success | `success` | `#206843` | `#e7f4ec` | `#8cdbb4` | `#1d3a34` | New role |
| Warning | `warning` | `#825209` | `#fbf1df` | `#f5c477` | `#3d3322` | New role |
| Error | `danger` | `#ab3038` | `#fbeaeb` | `#ffaaaa` | `#432a33` | `--destructive-text` (text) |
| Info | `pending` | `#0b5f80` | `#e3f1f7` | `#8ad3ef` | `#1b3a4a` | New role |
| Neutral | `neutral` | Secondary text | Raised surface | Secondary text | Raised surface | `--muted-foreground` |
| Muted | `muted` | Secondary text | None | Secondary text | None | `--muted-foreground` |

Info is a teal blue.
It is different from Primary, so that a status does not look like an action.

The categorical chart series (`--series-1` to `--series-8`) are not status colours.
This guide does not change them.
Do not use a status colour as a chart series, or a series colour as a status.

## Contrast evidence

The ratios use the WCAG 2.2 relative-luminance formula on the sRGB values in the tables.
Ratios are truncated to two decimal places, not rounded.
The minimum is 4.5:1 for text and 3:1 for control boundaries, focus indicators, and fill boundaries.
The tables list all permitted pairs.
A foreground and background pair that is not in these tables is not permitted.
Run a new check before you use a new pair.

### Light theme

| Use | Foreground | Background | Ratio | Minimum | Result |
| --- | --- | --- | --- | --- | --- |
| Body text | Text `#19263d` | Canvas `#f4f6fa` | 14.00:1 | 4.5:1 | Pass |
| Secondary text | Secondary text `#56647b` | Canvas `#f4f6fa` | 5.53:1 | 4.5:1 | Pass |
| Link | Link `#304eaf` | Canvas `#f4f6fa` | 6.84:1 | 4.5:1 | Pass |
| Success text/icon | Success `#206843` | Canvas `#f4f6fa` | 6.21:1 | 4.5:1 | Pass |
| Warning text/icon | Warning `#825209` | Canvas `#f4f6fa` | 6.14:1 | 4.5:1 | Pass |
| Error text/icon | Error `#ab3038` | Canvas `#f4f6fa` | 6.04:1 | 4.5:1 | Pass |
| Info text/icon | Info `#0b5f80` | Canvas `#f4f6fa` | 6.55:1 | 4.5:1 | Pass |
| Input outline | Control outline `#7d8998` | Canvas `#f4f6fa` | 3.28:1 | 3:1 | Pass |
| Focus ring | Focus ring `#304eaf` | Canvas `#f4f6fa` | 6.84:1 | 3:1 | Pass |
| Primary fill boundary | Primary `#304eaf` | Canvas `#f4f6fa` | 6.84:1 | 3:1 | Pass |
| Body text | Text `#19263d` | Surface `#ffffff` | 15.15:1 | 4.5:1 | Pass |
| Secondary text | Secondary text `#56647b` | Surface `#ffffff` | 5.99:1 | 4.5:1 | Pass |
| Link | Link `#304eaf` | Surface `#ffffff` | 7.40:1 | 4.5:1 | Pass |
| Success text/icon | Success `#206843` | Surface `#ffffff` | 6.72:1 | 4.5:1 | Pass |
| Warning text/icon | Warning `#825209` | Surface `#ffffff` | 6.64:1 | 4.5:1 | Pass |
| Error text/icon | Error `#ab3038` | Surface `#ffffff` | 6.53:1 | 4.5:1 | Pass |
| Info text/icon | Info `#0b5f80` | Surface `#ffffff` | 7.08:1 | 4.5:1 | Pass |
| Input outline | Control outline `#7d8998` | Surface `#ffffff` | 3.55:1 | 3:1 | Pass |
| Focus ring | Focus ring `#304eaf` | Surface `#ffffff` | 7.40:1 | 3:1 | Pass |
| Primary fill boundary | Primary `#304eaf` | Surface `#ffffff` | 7.40:1 | 3:1 | Pass |
| Body text | Text `#19263d` | Raised surface `#eef1f8` | 13.40:1 | 4.5:1 | Pass |
| Secondary text | Secondary text `#56647b` | Raised surface `#eef1f8` | 5.29:1 | 4.5:1 | Pass |
| Link | Link `#304eaf` | Raised surface `#eef1f8` | 6.55:1 | 4.5:1 | Pass |
| Success text/icon | Success `#206843` | Raised surface `#eef1f8` | 5.94:1 | 4.5:1 | Pass |
| Warning text/icon | Warning `#825209` | Raised surface `#eef1f8` | 5.87:1 | 4.5:1 | Pass |
| Error text/icon | Error `#ab3038` | Raised surface `#eef1f8` | 5.78:1 | 4.5:1 | Pass |
| Info text/icon | Info `#0b5f80` | Raised surface `#eef1f8` | 6.26:1 | 4.5:1 | Pass |
| Input outline | Control outline `#7d8998` | Raised surface `#eef1f8` | 3.14:1 | 3:1 | Pass |
| Focus ring | Focus ring `#304eaf` | Raised surface `#eef1f8` | 6.55:1 | 3:1 | Pass |
| Primary fill boundary | Primary `#304eaf` | Raised surface `#eef1f8` | 6.55:1 | 3:1 | Pass |
| Primary action text | On primary `#ffffff` | Primary `#304eaf` | 7.40:1 | 4.5:1 | Pass |
| Primary hover text | On primary `#ffffff` | Primary hover `#263f91` | 9.53:1 | 4.5:1 | Pass |
| Secondary action text | On secondary `#1d347f` | Secondary fill `#e9eefc` | 9.78:1 | 4.5:1 | Pass |
| Destructive action text | On destructive `#ffffff` | Destructive fill `#ab3038` | 6.53:1 | 4.5:1 | Pass |
| Selected row text | Text `#19263d` | Selection `#e9eefc` | 13.05:1 | 4.5:1 | Pass |
| Selected row secondary text | Secondary text `#56647b` | Selection `#e9eefc` | 5.16:1 | 4.5:1 | Pass |
| Focus ring on selection | Focus ring `#304eaf` | Selection `#e9eefc` | 6.38:1 | 3:1 | Pass |
| Success badge text | Success `#206843` | Success fill `#e7f4ec` | 5.94:1 | 4.5:1 | Pass |
| Body text on success badge | Text `#19263d` | Success fill `#e7f4ec` | 13.38:1 | 4.5:1 | Pass |
| Warning badge text | Warning `#825209` | Warning fill `#fbf1df` | 5.93:1 | 4.5:1 | Pass |
| Body text on warning badge | Text `#19263d` | Warning fill `#fbf1df` | 13.52:1 | 4.5:1 | Pass |
| Error badge text | Error `#ab3038` | Error fill `#fbeaeb` | 5.62:1 | 4.5:1 | Pass |
| Body text on error badge | Text `#19263d` | Error fill `#fbeaeb` | 13.03:1 | 4.5:1 | Pass |
| Info badge text | Info `#0b5f80` | Info fill `#e3f1f7` | 6.13:1 | 4.5:1 | Pass |
| Body text on info badge | Text `#19263d` | Info fill `#e3f1f7` | 13.12:1 | 4.5:1 | Pass |

### Dark theme

| Use | Foreground | Background | Ratio | Minimum | Result |
| --- | --- | --- | --- | --- | --- |
| Body text | Text `#edf2f7` | Canvas `#171d2c` | 14.93:1 | 4.5:1 | Pass |
| Secondary text | Secondary text `#a6b2c1` | Canvas `#171d2c` | 7.81:1 | 4.5:1 | Pass |
| Link | Link `#b0c4ff` | Canvas `#171d2c` | 9.76:1 | 4.5:1 | Pass |
| Success text/icon | Success `#8cdbb4` | Canvas `#171d2c` | 10.33:1 | 4.5:1 | Pass |
| Warning text/icon | Warning `#f5c477` | Canvas `#171d2c` | 10.44:1 | 4.5:1 | Pass |
| Error text/icon | Error `#ffaaaa` | Canvas `#171d2c` | 9.27:1 | 4.5:1 | Pass |
| Info text/icon | Info `#8ad3ef` | Canvas `#171d2c` | 10.12:1 | 4.5:1 | Pass |
| Input outline | Control outline `#7c8aa3` | Canvas `#171d2c` | 4.82:1 | 3:1 | Pass |
| Focus ring | Focus ring `#b0c4ff` | Canvas `#171d2c` | 9.76:1 | 3:1 | Pass |
| Primary fill boundary | Primary `#b0c4ff` | Canvas `#171d2c` | 9.76:1 | 3:1 | Pass |
| Body text | Text `#edf2f7` | Surface `#1d2537` | 13.58:1 | 4.5:1 | Pass |
| Secondary text | Secondary text `#a6b2c1` | Surface `#1d2537` | 7.11:1 | 4.5:1 | Pass |
| Link | Link `#b0c4ff` | Surface `#1d2537` | 8.88:1 | 4.5:1 | Pass |
| Success text/icon | Success `#8cdbb4` | Surface `#1d2537` | 9.40:1 | 4.5:1 | Pass |
| Warning text/icon | Warning `#f5c477` | Surface `#1d2537` | 9.50:1 | 4.5:1 | Pass |
| Error text/icon | Error `#ffaaaa` | Surface `#1d2537` | 8.44:1 | 4.5:1 | Pass |
| Info text/icon | Info `#8ad3ef` | Surface `#1d2537` | 9.21:1 | 4.5:1 | Pass |
| Input outline | Control outline `#7c8aa3` | Surface `#1d2537` | 4.38:1 | 3:1 | Pass |
| Focus ring | Focus ring `#b0c4ff` | Surface `#1d2537` | 8.88:1 | 3:1 | Pass |
| Primary fill boundary | Primary `#b0c4ff` | Surface `#1d2537` | 8.88:1 | 3:1 | Pass |
| Body text | Text `#edf2f7` | Raised surface `#283349` | 11.23:1 | 4.5:1 | Pass |
| Secondary text | Secondary text `#a6b2c1` | Raised surface `#283349` | 5.87:1 | 4.5:1 | Pass |
| Link | Link `#b0c4ff` | Raised surface `#283349` | 7.34:1 | 4.5:1 | Pass |
| Success text/icon | Success `#8cdbb4` | Raised surface `#283349` | 7.77:1 | 4.5:1 | Pass |
| Warning text/icon | Warning `#f5c477` | Raised surface `#283349` | 7.85:1 | 4.5:1 | Pass |
| Error text/icon | Error `#ffaaaa` | Raised surface `#283349` | 6.97:1 | 4.5:1 | Pass |
| Info text/icon | Info `#8ad3ef` | Raised surface `#283349` | 7.61:1 | 4.5:1 | Pass |
| Input outline | Control outline `#7c8aa3` | Raised surface `#283349` | 3.62:1 | 3:1 | Pass |
| Focus ring | Focus ring `#b0c4ff` | Raised surface `#283349` | 7.34:1 | 3:1 | Pass |
| Primary fill boundary | Primary `#b0c4ff` | Raised surface `#283349` | 7.34:1 | 3:1 | Pass |
| Primary action text | On primary `#182748` | Primary `#b0c4ff` | 8.56:1 | 4.5:1 | Pass |
| Primary hover text | On primary `#182748` | Primary hover `#c7d5ff` | 10.11:1 | 4.5:1 | Pass |
| Secondary action text | On secondary `#dbe4ff` | Secondary fill `#303d60` | 8.43:1 | 4.5:1 | Pass |
| Destructive action text | On destructive `#3a1218` | Destructive fill `#ffaaaa` | 9.05:1 | 4.5:1 | Pass |
| Selected row text | Text `#edf2f7` | Selection `#303d60` | 9.50:1 | 4.5:1 | Pass |
| Selected row secondary text | Secondary text `#a6b2c1` | Selection `#303d60` | 4.97:1 | 4.5:1 | Pass |
| Focus ring on selection | Focus ring `#b0c4ff` | Selection `#303d60` | 6.21:1 | 3:1 | Pass |
| Success badge text | Success `#8cdbb4` | Success fill `#1d3a34` | 7.56:1 | 4.5:1 | Pass |
| Body text on success badge | Text `#edf2f7` | Success fill `#1d3a34` | 10.92:1 | 4.5:1 | Pass |
| Warning badge text | Warning `#f5c477` | Warning fill `#3d3322` | 7.69:1 | 4.5:1 | Pass |
| Body text on warning badge | Text `#edf2f7` | Warning fill `#3d3322` | 10.99:1 | 4.5:1 | Pass |
| Error badge text | Error `#ffaaaa` | Error fill `#432a33` | 7.15:1 | 4.5:1 | Pass |
| Body text on error badge | Text `#edf2f7` | Error fill `#432a33` | 11.52:1 | 4.5:1 | Pass |
| Info badge text | Info `#8ad3ef` | Info fill `#1b3a4a` | 7.22:1 | 4.5:1 | Pass |
| Body text on info badge | Text `#edf2f7` | Info fill `#1b3a4a` | 10.64:1 | 4.5:1 | Pass |

### Brand field and marks

| Use | Foreground | Background | Ratio | Minimum | Result |
| --- | --- | --- | --- | --- | --- |
| Text on brand field, 0% stop | White `#ffffff` | `#1637a3` | 9.95:1 | 4.5:1 | Pass |
| Text on brand field, 62% stop | White `#ffffff` | `#315ad6` | 5.89:1 | 4.5:1 | Pass |
| Text on brand field, 100% stop | White `#ffffff` | `#506dad` | 5.08:1 | 4.5:1 | Pass |
| Text on brand field, lowest sample | White `#ffffff` | Gradient, 1001 samples | 5.07:1 | 4.5:1 | Pass |
| Mark on light surface | Ultramarine `#304eaf` | Surface `#ffffff` | 7.40:1 | 3:1 | Pass |
| Mark on dark canvas | Ultramarine Light `#b0c4ff` | Night `#171d2c` | 9.76:1 | 3:1 | Pass |
| Wordmark on light canvas | Ink `#19263d` | Porcelain `#f4f6fa` | 14.00:1 | 4.5:1 | Pass |

The gradient samples use interpolation of the gamma-encoded sRGB values, the CSS default for these colours.
WCAG exempts logotypes from the contrast minimum.
The mark rows are shown to support the asset choice, not to claim an exemption for adjacent text or controls.

## Typography

| Role | Family | Weight | Size and line height | Tracking |
| --- | --- | --- | --- | --- |
| Display | Source Sans 3 | 600 | 36 px / 1.15, 48 px / 1.1 | −0.025 em |
| Heading | Source Sans 3 | 600 | 20 px / 1.3, 24 px / 1.25, 30 px / 1.2 | −0.01 em |
| Body | Source Sans 3 | 400; 600 for emphasis | 14 px / 1.5, 16 px / 1.5 | 0 |
| Mono | IBM Plex Mono | 400 | 13 px / 1.5 | 0 |

Use Mono for identifiers, timestamps, IP addresses, commands, and other machine values.
Do not use Mono for headings or for body text.

| Role | Fallback stack |
| --- | --- |
| Display, Heading, Body | `"Source Sans 3 Variable", ui-sans-serif, system-ui, sans-serif` |
| Mono | `"IBM Plex Mono", ui-monospace, "SF Mono", monospace` |

| Family | Package (checked 2026-12-17) | Licence | Subsets | Weights |
| --- | --- | --- | --- | --- |
| Source Sans 3 | `@fontsource-variable/source-sans-3` 5.3.2 | SIL OFL 1.1 | Latin, Latin Extended, Cyrillic, Cyrillic Extended, Greek, Greek Extended, Vietnamese | 200–900, variable; normal and italic |
| IBM Plex Mono | `@fontsource/ibm-plex-mono` 5.3.2 | SIL OFL 1.1 | Latin, Latin Extended, Cyrillic, Cyrillic Extended, Symbols 2, Vietnamese | 100–700, static; normal and italic |

Both packages deliver the fonts as same-origin static files through the existing Vite build.
Do not load fonts from a remote service.
Keep the font licence files with the packages.
Do not modify the fonts.
The Reserved Font Name of Source Sans 3 is `Source`.
A modified version of Source Sans 3 cannot use that name.

The runtime currently uses Geist and Geist Mono.
Changing the runtime fonts is part of later adoption, not this guide.

## Iconography

Use [Lucide](https://lucide.dev/) through `lucide-react`, the icon library that the product already uses.
Do not add a second icon set.
Do not draw custom icons when a Lucide icon has the same meaning.

| Size | Use | Gap to text |
| --- | --- | --- |
| 16 px | Table cells, badges, inline with 13 px to 14 px text | 6 px |
| 20 px | Buttons, navigation, inputs | 8 px |
| 24 px | Empty states, page headings | 8 px |

- Keep the default stroke width of 2.
  Do not mix stroke widths in one view.
- Use the icon in the text colour of its context, or in a status colour.
  Do not fill outline icons.
- Centre an icon on the cap height of the adjacent text, not on the line box.
  Lucide icons are drawn on a 24 px canvas with at least 1 px of padding.
  Do not add more padding around the icon.
- Move an asymmetric icon, for example a play triangle, by up to 1 px to make it look centred.
- Hide a decorative icon from assistive technology when adjacent text gives its meaning.
- Give an icon-only button an accessible name.

Pair each status with one icon, so that colour is not the only signal (UX-014):

| Status | Lucide icon |
| --- | --- |
| Success | `CircleCheck` |
| Warning | `TriangleAlert` |
| Error | `CircleX` |
| Info | `Info` |

## Voice and tone

BigRAE is explanatory and precise.
It shows what is connected and tells the user why it is important.
The voice is the same everywhere.
The tone changes with the situation.

| Quality | Use | Do not use |
| --- | --- | --- |
| Formality | Neutral and professional. Address the user as `you`. | Slang, jokes, exclamation marks. |
| Technical level | Exact technical terms that the user knows: range, scenario, workstation, agent. | Internal field names, backend identifiers, stack traces. |
| Sentences | Short. One fact or one instruction in each sentence. | Marketing words, for example `seamless`, `powerful`, and `simply`. |
| Actions | Verbs that name the result: `Create range`, `Reconnect`. | Generic labels: `OK`, `Submit`, `Click here`. |

### Errors

Tell the user what went wrong, in user terms.
Tell the user what to do next, when an action is possible.
Tell the user if the problem is temporary.
Do not blame the user.
Do not show raw exception text (UX-022).

| Do | Do not |
| --- | --- |
| The connection stopped. The range is still running. Reconnect to continue. | Error: WebSocket closed (1006). |
| The scenario file is not valid. Line 12 has no `name` field. | ValidationError in parser. |

### Empty states

Tell the user why the view is empty.
Tell the user how to add content.

| Do | Do not |
| --- | --- |
| No ranges yet. Create a range from a scenario to start. | `Nothing here!` |

### Confirmations and destructive actions

Name the object and the result.
Say if the user cannot undo the action.

| Do | Do not |
| --- | --- |
| Delete range Team 04? This stops all workstations. You cannot undo this. | `Are you sure?` |

All examples in this guide use synthetic data.

## Asset provenance

| Asset | Source and creator | Licence | Modifications and derivatives |
| --- | --- | --- | --- |
| Mark geometry, all mark and lockup files | Original artwork for #714, from Study B in [`../visual-identity-714/`](../visual-identity-714/README.md). Not traced from another product. | Repository MIT licence. The copyright notice in `LICENSE` is unchanged. | Normalized to a 22 × 24 grid. The monochrome files and lockups reuse the same path. |
| Small mark and favicon geometry | Original artwork for #714, drawn on a 16 px grid | Repository MIT licence | Simplified from the mark with 3 px and 2 px strokes. |
| Wordmark outlines | Source Sans 3 Semibold, font version 3.052, © 2023 Adobe, from the `@fontsource/source-sans-3` 5.3.0 Latin WOFF2 file | Font: SIL OFL 1.1. Artwork: repository MIT licence. | Glyphs converted to outlines with HarfBuzz shaping and kerning, and −10 unit tracking. No font file is embedded. |
| Social-card text outlines | Source Sans 3 Regular, font version 3.052, © 2023 Adobe, from the `@fontsource/source-sans-3` 5.3.0 Latin WOFF2 file | Font: SIL OFL 1.1. Artwork: repository MIT licence. | Converted to outlines. The text is the product description from the repository `README.md`. |
| Brand field gradient | Original | Repository MIT licence | None |
| Icons | Lucide, `lucide-react` 1.61.0 | ISC | Not stored in this directory. Used through the existing package. |

The OFL FAQ permits fonts under the OFL in logos and other artwork (questions 1.1 and 1.1.1).
The resulting artwork is not under the OFL (questions 1.1.1 and 1.13).
Source: [OFL FAQ](https://openfontlicense.org/ofl-faq/), version 1.1-update8.

The asset files contain no script, event handler, `foreignObject`, external reference, embedded font, or metadata from another tool.
They contain no trademark, name, or artwork of another organization.
No trademark clearance search was done for the mark or the name.
