# Heating evidence model

`events.analyze(rows, points, marks)` takes the three values returned by
`History.read` for one source. It returns `events`, `incidents`, `candidates`, `mode_reports`, `daily`,
`stats`, `coverage` and `insights`. It never changes raw data. All timestamps
are Unix seconds and all temperatures use °C. Missing statistics are null.

`events.persist(db, src, rows, points, marks)` takes the **entire retained
series for one source** and returns the same result. It atomically rebuilds
that source's event and incident rows in `derived_events`, keyed by source,
start time and kind. Call analyze alone for a partial time range. Start and
end boundaries can change when more readings arrive. The retained polls, reports and markers
remain the source of truth.

## Background materialization

The tracker runs `event_worker.refresh` in a separate thread every five minutes.
It uses a dedicated SQLite connection so the collector can keep polling. It
compares per-source signatures of the append-only poll and marker tables and
the replace-on-write report table. Changed tails replay from the end of a
completed heating period before the first affected ten-minute evidence window when no compressor
run crosses that cut. If no suitable cut exists, or old data expired, that
source is rebuilt. The event rows and checkpoint change in one transaction.
The worker does not need a cloud login. Its summary contains counts only.

For a separate manual pass use `.venv\Scripts\python.exe event_worker.py --once`.
Pass `--watch` instead to refresh every five minutes on an older running build.
Use `--rebuild` after external database edits, imports or migrations outside
the normal History write methods. A full rebuild can take longer and use
more memory on a large archive. Source data is unchanged.

## Timing

- Polls with duplicate or backward offset-aware device times, device times
  more than 105 seconds behind the poll or more than 30 seconds ahead are
  excluded. Polls with unknown device time contribute lower-confidence
  observations. An absent timestamp prevents a freshness guarantee.
- Gaps over 105 seconds split all runs. The latest time-resolved water or
  room report up to 45 seconds before a poll can fill a missing field for
  analysis only. There is no interpolation or future fill.
- Event start and end are the first and last observed matching polls.
  Duration is their difference. An isolated sample therefore spans zero
  seconds. Before and after describe adjacent polls in the same block.
  During includes the mean of each available temperature. During-start and
  during-end fields retain the individual readings. Open means no next poll
  within the block. Left-censored means the start transition is unknown.
- The complete-period statistics use the first subsequent poll as the
  estimated transition point. The daily totals allocate each interval to
  the earlier poll's state and split it at Madrid midnight. Counts belong
  to the start date. A DHW period already active at a range boundary can
  be counted without qualifying for the complete-duration statistics.

## Evidence and limits

A heating interruption starts when space-heating mode gives way to another
mode within an uninterrupted block. Cooling and unknown periods are excluded.
The first resumed heating poll ends the interruption and creates a recovery
marker. Its elapsed time is measured from the first nonheating poll. For a
specific operating mode, recovery time runs from the last poll of that mode
to the next heating poll. Water temperature recovery is unverified.
Availability divides heating seconds by heating plus interruption seconds.
This is a mode proxy that includes idle after heating, even if demand stopped.
It cannot measure room comfort, delivered heat or system uptime.

The Classic client's named defrost mode counts as reported. Confirmed
requires an explicit boolean `defrost_confirmed` from independent evidence.
Neither adapter currently creates this field. Adjacent confirmations and
reports merge into one period. The low-confidence temperature heuristic
requires heating mode throughout, a sequential flow dip with return at least
2 °C above flow, and preceding and subsequent flow readings at least 5 °C
above that minimum. These are engineering assumptions for review. Numeric
DefrostMode values alone never declare defrost. Protection and legionella
periods have their own classifications.

Cold-air markers match only the latest preceding usable poll within 105
seconds. The cause label is a candidate explanation. Confidence in temporal
coincidence is distinct from proof of causation. Settings insights count
observed 30-minute periods, 60-minute gaps and 10 °C start deficits. These
are comparison points only. No setting is inferred or applied.

Compressor starts require a direct boolean or observed frequency crossing
from zero to positive. Contradictions produce unknown status. Starts per
hour require at least one hour with consecutive valid observations. Pearson
correlations compare daily interruption starts per observed hour to daily
mean outdoor temperature or humidity. Each requires five days with at least
one observed hour, nonconstant values and a weather reading. Missing data
or insufficient variation produces null. Correlation is exploratory.

## Incident review

The separate **incidents** list holds local marker presses. The **candidates**
list flags times to review. An automatic candidate never adds a manual mark
or establishes that a fan was running. Candidates always have low confidence.
They may come from:

- A transition away from space-heating mode, even if a normal thermostat
  cycle is plausible. The elapsed time to mode recovery is included when known.
- Two or more consecutive heating polls under 28 °C system flow with no
  intervening gap. This is a provisional review threshold unrelated to any
  verified fan-coil limit. No action follows from it.
- Adjacent named heating and hot-water, idle, freeze or legionella history
  signals within ten minutes when there is no poll within 105 seconds of the
  later signal. The event has a single timestamp and no estimated duration.
  Conflicting reports at one time become Unknown. These sparse signals never
  add poll time, classify controller demand or fill missing operating periods.

Each item has an inclusive ten-minute window on either side of the anchor.
The window is clipped to available data. Actual system flow, return and tank
samples are summarized with minima and maxima, the nearest sample at or
before the anchor, and the next sample. Before and after carry timestamps.
Only preceding flow values within 105 seconds qualify as recent. A later low
reading is context only. A window may contain no measurements. Missing errors
or optional weather data are not interpreted as zero.

Error history includes positive error counts and independently reported
alphanumeric codes, grouped by timestamp. A code is not an occurrence count.
The start of an observed active error flag is also evidence. These records
are temporal context, not a diagnosis. The event timestamp itself is not
backdated from a later error.

Hourly Barcelona model data is included only when timestamped at or before
the anchor and less than one hour old. Temperature and dew point use °C,
relative humidity %, precipitation mm and wind km/h. Daily outdoor and
humidity statistics prefer the device reading at each poll and fall back to
the matching city model when missing. City weather does not measure local
coil conditions. The reported mode markers and both manual and automatic
incident records are materialized separately. No estimates are written to
the underlying poll or report tables.
