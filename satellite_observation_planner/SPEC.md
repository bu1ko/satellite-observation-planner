# Satellite Observation Planner — SPEC 1.2


## 1. Purpose, inputs, and outputs

The local Streamlit app guides users through four steps. They select satellites, assign priorities, choose a location and time, and inspect the schedule and satellite details. Two scripts in the project root support offline work. `prediction.py` replays a historical observation window, and `scheduling.py` compares scheduling algorithms across input sizes.

**Inputs.** The observer has a WGS84 latitude in [−90°, 90°], a longitude in [−180°, 180°], a finite ellipsoidal height in meters, and an IANA time zone. The user supplies a time window, a set of satellites, an integer priority from 1 to 10 for each satellite, and a minimum elevation from 0° to 90° (default 20°). The end must be strictly later than the start, and the window may span at most seven days. The globe initially faces Ann Arbor. The user chooses the city manually.

**Time handling.** The planner stores timezone-aware UTC timestamps. It converts local times to UTC and back to detect daylight saving time transitions. It rejects local times that do not exist or that correspond to two UTC offsets. Users can enter UTC instead. Windows may cross midnight.

**Outputs.** The planner reports geometric passes within the window, sampled peak elevations and azimuths, eligible observation intervals, and reasons for rejection. It returns both the dynamic programming (DP) and greedy schedules, their total priorities and observation counts, and separate timings for prediction and each scheduler. The selected schedule exports as a UTF-8 CSV with a byte order mark (BOM). If no interval qualifies, the planner explains the empty schedule and exports only the CSV header.

## 2. Data contract

### CelesTrak orbital data

The planner requests the [CelesTrak GP catalog](https://celestrak.org/NORAD/elements/) using `gp.php?GROUP=<group>&FORMAT=csv`. It supports `stations`, `visual`, `weather`, and `science`, with the first two selected by default. It validates the CSV header, the number of columns in each row, and the orbital fields. It also accepts older snapshots stored as JSON arrays. The original decompressed response and its metadata are stored separately.

The planner merges records by NORAD ID across the selected groups. It keeps all matching group labels and uses the orbital elements with the latest epoch. For identical records at the same epoch, the first source takes precedence. Conflicting fields for the same ID and epoch cause the merge to fail. The satellite details and CSV give the source URL and SHA-256 hash of the snapshot actually used for each target.

| Field | Validation and use |
| --- | --- |
| `NORAD_CAT_ID` | A positive integer with 1–9 digits. Boolean values and decimal representations are invalid. |
| `OBJECT_NAME` | Display name. If blank or missing, the planner displays the NORAD ID. |
| `OBJECT_ID` | Optional identifier for the backend. The planner never invents an international designator. |
| `EPOCH` | ISO date and time. A missing offset means UTC for CelesTrak records. Explicit offsets are converted to UTC. |
| `MEAN_MOTION` | Finite and strictly positive, in revolutions per day. |
| `ECCENTRICITY` | Finite and in [0, 1). |
| `INCLINATION` | Finite and in [0°, 180°]. |
| `RA_OF_ASC_NODE`<br>`ARG_OF_PERICENTER`<br>`MEAN_ANOMALY` | Each angle must be finite and in [0°, 360°]. |
| `BSTAR`<br>`MEAN_MOTION_DOT`<br>`MEAN_MOTION_DDOT` | Required finite numbers passed to SGP4. |
| `EPHEMERIS_TYPE`<br>`ELEMENT_SET_NO`<br>`REV_AT_EPOCH` | Required nonnegative integers. |
| `CLASSIFICATION_TYPE` | A required single-character string. |

**Record integrity.** `SatelliteRecord` preserves the original fields in an immutable JSON string. Its `omm` property returns a copy. A missing or invalid required field invalidates the entire response, and the error identifies the record number. The parser removes exact duplicates and records the counts before and after deduplication. It rejects conflicting records for the same ID and epoch even when a newer record exists.

For omitted CelesTrak constants, the planner assumes `EARTH` as the center, `TEME` as the reference frame, `UTC` as the time system, and `SGP4` as the mean element theory. It rejects explicitly conflicting values. Epochs passed to the backend always include microseconds.

**Large NORAD IDs.** The internal Alpha-5 label in `sgp4` 2.27 has an upper limit of 339999. For larger IDs, the planner uses label 0 only when initializing the backend. All physical orbital elements remain intact. The domain model, Skyfield target, interface, and exports retain the full ID. Tests verify that changing this label leaves the propagated position unchanged. This workaround supplies no missing orbital data.

**Downloads and integrity checks.** Each successful download saves the original decompressed bytes, HTTPS source URL, UTC retrieval time, SHA-256 hash, raw and validated record counts, epoch range, and processing notes. Loading a snapshot verifies its hash and counts. The parser can return an empty catalog, but a refresh rejects it. Network, HTTP, CSV, JSON, or validation errors leave existing snapshots intact.

**Refresh policy.** The planner runs offline by default. In line with the [CelesTrak usage policy](https://celestrak.org/usage-policy.php), it reuses valid snapshots less than two hours old for each group independently. An explicit refresh requests only selected groups, accepts gzip, uses a 30-second timeout, and stops at the first non-200 response or data error.

**Current forecast** loads the latest local snapshot for each selected group. The sidebar groups snapshots by their UTC retrieval date. It shows one date when all dates match and labels the groups separately when dates differ. Users can request a new download if a snapshot is corrupt.

### Ephemeris, time scales, and historical replay

NASA/JPL published DE421. The planner downloads it from the [Skyfield repository mirror](https://github.com/skyfielders/python-skyfield/blob/master/ci/de421.bsp) and stores the binary file, download URL, retrieval time, byte count, and hash. Before prediction, it verifies the hash and checks that the SPK file opens. If the file is missing, the app prompts the user to download it explicitly. Time scales use the data bundled with the pinned Skyfield version.

`data/demo.json` defines two fixed replay windows. The web app uses the four CSV snapshots listed under `multi`, filtered by the user’s group selections. Its window runs from 2026-12-14 00:00 to 2026-12-15 00:00 UTC.

The original command-line replay uses 18 real `STATIONS` records retrieved on 2026-12-07 UTC (December 6 in Detroit). It runs from 2026-12-06 00:00 to 2026-12-08 00:00 UTC. The official ISS tutorial sample dated 2024-05-06 serves only as a parsing test fixture and never feeds a current forecast.

## 3. Satellite passes and candidate intervals

A **geometric pass** is a period when a satellite reaches or exceeds the observer’s minimum elevation. `Observer` supplies the WGS84 location, and `SatelliteRecord.to_skyfield()` builds a satellite for SGP4 propagation. Skyfield’s `find_events()` reports rises, culminations, and sets relative to the elevation threshold.

The planner pairs rises and sets by tracking whether the satellite is above the threshold. If a pass begins before the window opens or ends after it closes, the planner clips the pass to the window boundaries. A pass with several local peaks remains a single pass. This handles event sequences of varying lengths.

**Orbital data age.** For each satellite, both endpoints of the requested window must be within seven days of its orbital epoch. Otherwise, the planner skips the satellite and records the reason. This rule also applies to historical replay. It limits data age without guaranteeing positional accuracy.

### Sample eligibility

For each geometric pass, the planner samples every five seconds from the clipped start and includes the exact clipped end. A sample qualifies if and only if all four conditions hold.

1. The satellite’s elevation is at least the user’s threshold.
2. The Sun’s apparent altitude at the observing site is at most −6°.
3. The satellite is in sunlight.
4. SGP4 reports no error. The satellite’s position, elevation, azimuth, and the Sun’s altitude are finite. The slant range is finite and positive.

**Interval boundaries.** The first and last samples in a consecutive run of qualifying samples define a fixed interval `[start, end)`. Both boundary samples must qualify, and their timestamps must be at least 30 seconds apart. The planner discards isolated samples and shorter runs. Brief changes between samples may go undetected.

**Peak and direction.** The peak is the highest sampled elevation and can occur at either endpoint. Azimuth increases clockwise from north (0°) through east (90°), south (180°), and west (270°).

**Diagnostics.** The planner counts low elevation, daylight, Earth’s shadow, and propagation errors independently. A sample can fail several checks. It also records short runs, stale orbital records, satellites with no geometric pass, and calculation failures. Failed propagation or ephemeris calculations cannot produce eligible intervals. Only valid samples contribute to the reported peak of a geometric pass.

## 4. Domain objects and scheduling interfaces

- `SatelliteRecord(elements)` validates orbital data and exposes the satellite ID, name, UTC epoch, and `to_skyfield()`.
- `ObservationInterval` holds a unique nonempty ID, a `SatelliteRecord`, a positive-duration interval with timezone-aware endpoints, a nonnegative integer priority, and direction data. Construction normalizes both endpoints to UTC.
- `ObservationSchedule` stores the algorithm name and a chronologically ordered tuple of distinct, nonoverlapping intervals. It computes total priority and observation count from that tuple.
- `predict_observations(...)` returns candidate intervals, geometric passes, rejection counts, satellite-specific issues, and prediction time. It makes no network requests.
- `create_plan(...)` runs both scheduling algorithms on exactly the same candidate intervals and times each algorithm separately.
- `schedule_rows` and `schedule_csv` generate the export rows and CSV for the selected schedule.

**Scheduling constraints.** The scheduler accepts only `ObservationInterval` objects with unique IDs. It accepts nonnegative integer weights, including zero for general testing. The interface restricts priorities to 1–10. The observer can follow one complete interval at a time. The scheduler can select or skip an interval but cannot move or shorten it. No transition buffer is required, so `end == next.start` is compatible. Different passes of the same satellite may appear in one schedule.

### Algorithm choice and complexity

**Default choice.** The planner uses weighted interval scheduling with dynamic programming (DP) to maximize total priority. It sorts intervals by `(end, start, interval_id)`. For interval `i`, binary search finds `p(i)`, the last earlier interval that ends at or before the start of `i`. If none exists, `p(i) = 0`. With intervals numbered from 1, `OPT(i)` is the best total priority among the first `i` intervals.

`OPT(0) = 0`

`OPT(i) = max(OPT(i − 1), weight(i) + OPT(p(i)))`

Skipping interval `i` preserves the best previous score. Taking it adds its weight to the best score among compatible earlier intervals. These two choices cover every feasible schedule. DP skips the current interval on a tie and backtracks once to reconstruct the schedule. A maximum-score schedule need not have the highest observation count among tied schedules.

**Alternative.** Earliest-finish greedy uses the same ordering and takes each compatible interval as soon as it appears. It maximizes the number of observations, which can yield a lower total priority. For verification, an independent exhaustive solver sorts by start time, enumerates subsets, and checks adjacent intervals for overlap. It accepts at most 18 intervals and can optimize either total priority or count.

**Example.** Consider three synthetic intervals. A spans `[0, 2)` with weight 2, B spans `[2, 4)` with weight 2, and C spans `[0, 4)` with weight 9. Greedy takes A and B for two observations worth 4 points. DP takes C for one observation worth 9 points. Both methods have the same asymptotic time complexity. The decisive advantage of DP for this planner is its guarantee of maximum total priority.

The table uses `n` for the number of candidate intervals.

| Operation | DP | Greedy | Exhaustive search |
| --- | --- | --- | --- |
| Sorting | O(n log n) | O(n log n) | O(n log n) |
| Main computation | O(n log n) predecessor search + O(n) DP | O(n) scan | O(n·2^n) |
| Reconstruction | O(n) | During the scan | Up to O(n) to save the best subset |
| Total time | O(n log n) | O(n log n) | O(n·2^n) |
| Extra space including output | O(n) | O(n) | O(n) with one subset at a time |

**Other operations.** For `r` raw records, catalog parsing and deduplication require an expected O(r) dictionary operations. Retaining snapshots and checking for conflicts use O(r) space. Sorting the `k` unique targets by ID takes O(k log k), and a catalog search takes O(k).

Prediction time depends on Skyfield’s iterative event search and the number of samples per pass. The sampling cost grows approximately linearly with the number of samples per target. The planner processes one pass at a time using vector arrays. The O(n log n) scheduling bound applies only after prediction. Rendering details and exporting CSV scale linearly with the corresponding record counts.

## 5. Interface, exports, and session state

The app opens in English. Users can switch between English and Simplified Chinese in the upper-right corner at any step. The session remembers the language and retains selected targets, priorities, location, times, and any generated schedule. Both languages share the same orbital data, scheduling algorithms, and CSV format.

**Step 1. Choose observation targets.** The sidebar places **Download / verify ephemeris** directly below **Data mode**. Search results update as the user types a name or NORAD ID. An empty query displays all satellites in the selected groups. No targets are selected initially. Users can toggle individual cards, select all matches, or clear the selection. Changing the query only changes what is displayed. Changing the groups removes targets that no longer qualify. At least one target is required to continue.

**Step 2. Set priorities.** Each target receives 5 points by default. Users can keep the defaults and proceed or assign each target an integer priority from 1 to 10.

**Step 3. Choose a location and time.** The globe fills the main content area and initially faces Ann Arbor with no city selected. Choosing a preset city on the globe or in the search list rotates that city to the center. The globe keeps its position, size, and zoom level. A floating panel with settings and the **Generate schedule** button appears to the right of the central marker on wide screens and below it on narrow screens. Closing the panel or rotating the globe manually clears the selection and hides the panel while preserving the current view.

The globe and search list share the `PLACES` presets. The browser submits only the city name. The backend looks up the coordinates and sets the ellipsoidal height to 0 meters. Selecting a city sets its local time zone. Users can adjust the time zone, observation window, and minimum elevation. Prediction starts only when the user clicks **Generate schedule**. Invalid input keeps the user on step 3. A successful calculation opens step 4.

**Step 4. Inspect the schedule.** The local timeline shows all eligible intervals. Teal bars mark scheduled observations. Solid orange bars mark eligible intervals excluded because of conflicts. If no interval qualifies, the app displays a message. Details and exports use the targets, time zone, and snapshot metadata saved when the plan was generated. Users can return to earlier steps, edit inputs, and recalculate.

The timeline groups intervals by their local start date. Each day collapses independently and shows its date and scheduled count once. Gaps longer than 45 minutes split a day into independently scaled sections. UTC time differences determine bar positions and widths. Times after midnight carry a next-day label, and repeated times during daylight saving time transitions include a time zone abbreviation.

Clicking any satellite name, scheduled or unscheduled, expands the interval below its row. Details include duration, priority, maximum elevation, and the local time, compass direction, and azimuth at the start, peak, and end. The NORAD ID links the target to its groups, orbital inclination, geometric passes, and orbital data source. The full pass table and raw fields start collapsed. Below the timeline, two read-only sections explain observing conditions and the chart, then compare algorithms and runtimes.

**3D trajectory.** Each eligible interval retains Skyfield’s UTC time, azimuth, elevation, and slant range for every sample. When a row expands, the browser plots the trajectory in a local east–north–up coordinate system centered on the observer. It multiplies each line-of-sight unit vector by the slant range and applies the same scale to all three axes.

Users can rotate the view, look down from above, reset the camera, jump to the start, peak, or end, and drag the time slider through individual samples. Playback advances at 30× speed using UTC time differences while displaying local times. If the sample sequence is unavailable, the three key moments remain visible as text.

**CSV export.** Each scheduled observation contributes one row with the satellite name and NORAD ID, UTC and local start and end times, IANA time zone, UTC offsets at both endpoints, priority, maximum elevation, peak time in UTC, start/peak/end azimuths, start/end compass directions, algorithm, snapshot hash, and source URL. An empty schedule produces a header-only file.

## 6. Acceptance criteria and evidence

### Falsification line

**DP violates the scheduling contract if, for any valid small input, it schedules overlapping intervals, repeats an interval, adds an interval that was never supplied, or earns fewer priority points than the optimum found by independent exhaustive search.**

The test `test_seeded_random_inputs_against_independent_subset_oracle` in `tests/test_scheduling.py` checks this claim on 120 reproducible cases with 1–10 intervals each (seed 507). It compares DP’s total priority and greedy’s observation count with their respective exhaustive optima. It also checks that both schedules contain only input intervals, use each interval at most once, and have no overlaps.

### Offline test coverage

The 86 pytest tests block network access. They use the root modules and bundled real data without relying on the former package layout or editor settings.

- **Scheduling and prediction.** Tests cover the greedy counterexample, touching endpoints, nested intervals, ties, zero weights, duplicate IDs, and seeded comparisons with exhaustive search. They also check daylight saving time, partial passes, multiple peaks, visibility masks, short runs, stale or failed orbits, real replay, and direct checks of physical conditions.
- **Data and exports.** Tests cover source errors, CSV parsing and export, cross-group deduplication, caching, refresh failures, snapshot date summaries, and ephemeris verification from the sidebar.
- **User interactions.** Tests cover language changes, preservation of inputs and schedules, English error messages, selections across searches, default priorities, and the heading and container changes on the first visit to the location page. They check preset cities, switching or clearing a city, settings panel visibility, reuse of orbital records after code reloads, automatic navigation to results, and returning to edit inputs.
- **Timeline and playback.** Tests check daily summaries, interval order, conflicts, separate details for repeated passes of one satellite, escaping of satellite fields, and individual trajectory samples. They also cover overlapping passes across midnight, repeated times during the autumn clock change, and playback across date and daylight saving time boundaries.

### Replay results and benchmarks

The web replay uses Ann Arbor’s default settings with all matching targets selected. Target counts reflect deduplication across groups.

| Replay selection | Targets | Geometric passes | Eligible intervals | Scheduled observations |
| --- | ---: | ---: | ---: | ---: |
| Space stations and bright objects | 169 | 498 | 108 | 46 |
| All four groups | 286 | 701 | 177 | 62 |

The original command-line replay produced 116 geometric passes and 4 eligible intervals. With equal priorities, both DP and greedy scheduled all 4 observations for 20 points. Prediction on that real dataset took about 180.704 ms.

The following results come from a separate benchmark with 10,000 synthetic intervals. Scheduling time excludes downloads and candidate generation.

| Algorithm | Total priority | Observations | Median scheduling time |
| --- | ---: | ---: | ---: |
| Dynamic programming | 3,207 | 423 | 4.207 ms |
| Earliest-finish greedy | 2,527 | 456 | 2.527 ms |

These measurements predate the project cleanup. The environment was macOS 26.7.1 on arm64, Python 3.12.16, Skyfield 1.55, SGP4 2.27, and NumPy 2.5.5. For input size `n`, the benchmark uses seed `507 + n`. It draws start times uniformly across one day, durations from 30 to 1,799 seconds, and weights from 1 to 10. Each solver runs once to warm up, then seven timed runs provide the median.

Run `python scheduling.py --benchmark --repeats 7` to repeat the comparison. The script prints results without creating a separate report file. Absolute timings vary with hardware and background activity.

### Limitations and browser checks

The planner does not model brightness, weather, obstructions, orbital maneuvers, or light pollution. An eligible interval therefore cannot guarantee naked-eye visibility. The `STATIONS` group includes modules and docked objects that may be indistinguishable to an observer. The project includes no login, automatic location service, or online deployment.

Offline WebKit checks covered wide and narrow schedule layouts. Safari checks covered search, target selection, keeping default priorities, and schedule generation. Chrome checks covered the first visit to the location page after selecting one target or all 169 targets, plus heading updates when navigating back. Automated UI tests cover the main workflow. The page declares the selected language and asks the browser to preserve the original text so automatic translation does not rewrite interactive controls.

## 7. Project layout and setup

The project root contains six Python modules (`app.py`, `models.py`, `data_source.py`, `prediction.py`, `scheduling.py`, and `export.py`) and three Markdown documents (`README.md`, `SPEC.md`, and `AI_LOG.md`). `export.py` contains bilingual interface text and presentation logic.

`static/` holds JavaScript and CSS for the globe and 3D trajectory, the Earth texture, and the background image. `data/` contains orbital snapshots, the ephemeris, replay settings, and source metadata. `tests/` contains the offline tests. `.streamlit/config.toml` sets the theme and local static file serving. `.vscode/launch.json` configures F5 startup on the development machine.

`README.md` lists the pinned versions of all five dependencies, the complete pip installation command, and commands to update data, run tests, and start the app. The development virtual environment lives outside the project directory.
