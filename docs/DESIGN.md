# Weather design system

Use this guide before changing the forecast, sheets, illustrations or icons. The running app and [the CSS in static/index.html](../static/index.html) are the visual reference. [The desktop forecast](desktop.png) shows the intended hierarchy. Use the [forecast](forecast.png) and [day sheet](day.png) fixture captures for layout comparisons.

## Visual direction

**Design quality applies to every change.** Use the Apple Design Awards as a
benchmark for the care put into typography, spacing and interaction. Review
even small controls in the composition of the whole screen.

**An illustrated forecast with one clear reading order.** The city, temperature and next useful weather event sit in the artwork. A compact row holds wind, humidity and pressure. Sources, hourly changes and daily summaries follow in that order. Keep decoration sparse so the scenery has room.

**Weather supplies the mood.** The same forecast scene works in the light and dark interface. Use soft, layered gouache-like landscapes with real atmospheric cues. The focal point sits near the middle-right or lower half, with a quiet top-left for long city names, temperature and precipitation timing. Keep art static. Use the selected source for the condition and the forecast city's solar light for the time of day. A day sheet uses its own day's summary. Rain, snow and fog stay recognizable during twilight.

**Depth belongs to the main artwork and the sheet header.** Use a 2 px lower edge on the forecast artwork and restrained shadow. Forecast rows, source buttons and the hourly strip use open space and hairlines. Give new content a surface only when it belongs on a separate layer.

## Foundations

| Element | Direction |
| --- | --- |
| Surfaces | Porcelain in light mode and slate in dark mode. Use the existing `--bg`, `--card` and `--line` tokens. |
| Text | System sans-serif. Use `--fg` and `--dim` on interface surfaces. On art, the image determines dark or light ink. The three footer metrics sit on their own dark scrim. |
| Accent | Muted blue for selection and chart structure. Keep amber for sun and genuinely warm details. Precipitation uses the existing rain and snow tokens. |
| Numbers | Tabular figures for weather values and times. Current temperature is the largest item. In a range, the high leads and the low is quieter. |
| Rhythm | Reuse the forecast column, gutters and `--forecast-inset`. Keep text aligned even when the painting extends to the viewport edge. |

## Components

- **Current weather.** On narrow portrait screens, the painting spans the viewport width. In installed mode it reaches behind the status area from the resting position. Keep interactive content inside the safe area, with a short contrast wash over the system indicators. Preserve the height available to the hourly forecast and the rounded lower edge. On wider screens the artwork sits inside the forecast column.
- **Large temperature.** Check `−4°`, `−44°`, `−1°`, `4°`, `0°`, and `—` at 320 and 393 px in both themes. Inspect the rendered gap before the first digit and before the degree sign. Check the unit control and the compact day range separately.
- **Sources.** Give a single connected provider a quiet credit line at the end of its forecast. For places with several providers, show each name and reading together. Use pressed buttons in a labelled group, with an underline and stronger text on the active provider. Leave a disabled choice visible when a connected provider has a temporary failure. The provider list follows the selected city. Close the forecast with an inset divider and a linked source row. Align the name with the weather values and reserve room for its chevron when the name wraps. Put the direct Open-Meteo credit, station, sampling note and day update time in smaller type below the source row. In My cities, caption each attributable saved reading with its provider.
  Link the full provider directory from the main forecast's source credit.
  If the forecast is unavailable, put the link beside that message.
  Keep the directory accessible before a city is selected.
- **Hourly strip.** Show four complete icon, temperature and local time columns. At 700 px and above, place the daily list beside the painting. Show six hours on the main forecast from 950 px. Keep the day sheet in a single reading column. Centre each curve marker under its hour. The plot begins at the leading edge shared with the daily rows. Extend the line to the plot boundaries without adding sample markers. Use one track and a recognizable mark for each continuous rain, snow, mix or hail interval. Give a screen reader the name of the metric beside each visible precipitation value. Preserve the first visible forecast hour on a source switch when the new chart has the same instant. Keep the strip free of a visible scrollbar and preserve page controls for keyboard use.
- **Daily outlook.** Use compact rows with thin dividers. Fit `Tomorrow` beside the weather icon at 320 px. Leave room for the condition to wrap and keep both temperatures visible. Give the main strip and list accessible section titles. Show a visible cadence label in the day sheet when it helps distinguish hourly from three-hourly data.
- **Sheets.** Day detail, city selection and installation share the inset lip and curved header. The lip moves with the sheet and stays out of hit testing. Keep the grabber, close action and heading on the front surface. Maintain the two detents, history-backed dismissal, keyboard access and focus return. The day uses a small horizontal crop of its own artwork.
- **Units.** The `C` or `F` suffix beside the degree sign opens a compact sheet.
  Keep the suffix in the reading’s ink with a 44 px target and no separate surface
  on the illustration. In the sheet, set each group on a single track and make the
  active segment clear. Apply changes to the forecast immediately.
- **City picker.** Open the picker at the large detent on the first visit. At 700 px and above, arrange cities in two columns in reading order. Use one visible heading. When dismissed on the first visit, give the user a compact card with an action to reopen city selection. Use the illustrated Earth header with room for the title on the left. Keep search and the explicit location action on a shared surface below it. Use the forecast’s location arrow for the latter and a narrow separator between the controls. On an empty query, place explicitly saved cities above recent choices and the capital directory. Keep the city button and bookmark separate. Use a filled bookmark for saved cities and the existing checkmark for the open forecast.
  Put saved weather and its temperature unit at the trailing edge of its row, with the actual update
  time beneath the reading. Keep the refresh action on the saved section's
  heading. The region control filters the directory in place. Use single rows for cities, with a country or region below the name. Mark the selected city, give names room to wrap, and keep scrolling and the on-screen keyboard independent of the forecast behind the sheet.
  During a city change, keep one named status in view above the scrolling
  list, with a cancel action beside it. Update the
  status when the server takes longer than usual. A failed change keeps the
  previous forecast and offers a retry beside the status.
- **Footer.** Align its divider and forecast times to the weather rows.
  Leave comparable space between the divider and the text above and below it.
  Put Refresh below the artwork beside the forecast age, with a 44 px tap
  target. Let the weather facts wrap as groups when text grows. After a successful manual
  check, show its time above the data timestamp, even when the response used
  the same forecast. Include the date for times from another day. Show progress and the result in the age cell without moving Refresh or the
  forecast. Restore the current age four seconds after a result. Keep language and the compact build
  control in the secondary row.
  Keep the forecast visible on failure and announce status changes without
  reading out every tick of the elapsed timer.
- **Install offer.** Align the compact row with the plot and daily list. Use the app icon, a clear action and an independent dismissal target. In Safari, keep the guide to three ordered steps with action headings, brief location hints and recognizable Safari symbols. Size the sheet to its content within the available viewport and leave room below the last line for the bottom fade.
- **Icons.** Keep the two-lobed cloud and flat base, warm sun disc, simple moon and short precipitation marks. Use consistent optical weight at hourly and daily sizes. The install icon uses the sun-and-cloud silhouette against a dusk field. Keep it in sync with the manifest, Apple touch icon and install guide.

## Platform notes for the shell

The first background matches the manifest while the main styles load. Safari
samples a solid fixed edge for its status area. In an installed app, keep the
top clear so iOS can draw the clock over the artwork. Use both horizontal
safe areas in landscape. Keep overscroll on the root canvas.

At medium height the sheet fits four parts of the day. At full height a strip
of forecast remains visible. Dragging from medium resizes the sheet and dims
the backdrop continuously. Anchor the fade to the viewport so the last item
can scroll into view even when the sheet extends below the screen. Match the
surface below the bottom edge. Align the title with the forecast column and
keep the three gaps around Close equal.

Use local icons. Keep the illustration decorative and protect text contrast
over bright areas at the top left and across the footer. For an unavailable
day, show a readable message. Announce loading separately from the hidden
skeleton. Label the language switch in the destination language. Place
diagnostics after the forecast and providers.

## Artwork and changes

The source artwork lives in [static/scenes](../static/scenes/). Introduce revisions through new asset URLs. Preserve the square WebP sources and check the narrow crop and day-sheet crop. Add art only when the condition reads at card size. Keep locality, language and time in the live text. Use physical details to make the weather recognizable.

Regional illustrations are selected from the forecast coordinates after the
weather and solar light determine the base scene. The landscape evokes a region.
Keep generic landscapes free of identifiable city landmarks.
Use the base scene when the weather or location has no regional match, and fall
back to it when the regional image is unavailable. Load only the active art and
cache it on demand. Review both sides of the date line for South Pacific scenes.

Keep the wash over the city and reading and give the metrics their own fade at
the foot of the card. The sky and landscape between them should retain their
texture, especially when daytime art is darkened for night. Place the focal
detail within the portrait crop. In the day sheet, let the solid surface carry
wrapped conditions before fading into the artwork.

Review any visible change at 320 and 393 CSS pixels in light and dark mode. Include a bright scene, a night scene, precipitation, a long city name, and a day sheet. Check the minimum range fit, four complete hours, shared graph and list edges, focus and reduced motion. Run `make check`, `make typecheck` when changing JavaScript, and `python -m tools.phone` for the installed layout approximation. Use Chromium and WebKit when changing geometry or navigation. A browser harness can verify safe-area geometry. On-device system compositing requires a device check.

## Shell and diagnostic styles

Keep the diagnostic overlay styles with the versioned script that opens it.
The forecast works offline without that script. A second run reuses the style
element. Check the sticky header, scroll area and comparison controls after
changes to shared rules, since the overlay styles enter the cascade last.

iOS samples the root background during overscroll and behind the status bar.
Leave the standalone top edge open. The sheet controller reads its dimensions
from CSS. Keep taps through the lip available for dismissal and let a drag
follow the finger. Apply hiding only on exit because WebKit can hide entry
too. Lock scrolling without changing the layout (decision 31). Keep essential
controls reachable when the bottom of the sheet extends beyond the viewport.
Start VoiceOver at the title, keep Close last and announce loading separately.
The diagnostic measures the ink bounds and all three gaps.
