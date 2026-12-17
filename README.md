# Satellite Observation Planner

This SI 507 capstone is a local Streamlit app for planning satellite observations. Choose a city, time window, and targets to see when and where to look. If passes overlap, compare a schedule that maximizes total priority with one that fits in the most observations. Explore each pass in 3D and download the selected schedule as a CSV.

## 1. Install and run

Use Python 3.12 on macOS or Linux. Open a terminal in the project root, where `app.py` lives. The repository includes real satellite data and the DE421 ephemeris. Once the dependencies are installed, the tests and the historical replay work offline.

### Set up the environment

Create the virtual environment beside the project folder. If it already exists, skip the first command. In a new terminal, run the `source` command if the environment is inactive.

```bash
python3.12 -m venv ../.satellite_planner_env/venv
source ../.satellite_planner_env/venv/bin/activate
python -m pip install streamlit==1.67.0 skyfield==1.55 sgp4==2.27 numpy==2.5.5 pytest==9.2.0
```

### Run the tests and launch the app

Run the offline test suite first. Then start the local server.

```bash
python -B -m pytest -q -p no:cacheprovider tests
python -B -m streamlit run app.py --server.address 127.0.0.1 --server.headless true --browser.gatherUsageStats false
```

Open <http://127.0.0.1:8501> in a browser. Keep the terminal open while using the app. Press `Ctrl+C` there to stop the server. To try the bundled data immediately, follow [the Ann Arbor example](#2-try-the-ann-arbor-replay).

**VS Code.** Open the project folder and press `F5` to use the Streamlit configuration in [`.vscode/launch.json`](.vscode/launch.json). It uses `../.satellite_planner_env/venv/bin/python` regardless of the active editor tab. For terminal commands, choose the same executable under **Python: Select Interpreter** and open a new terminal. If you see `command not found: python`, run the activation command above.

### Dependencies

| Package | Version | Purpose |
| --- | --- | --- |
| `streamlit` | 1.67.0 | Web interface and interaction tests |
| `skyfield` | 1.55 | Satellite passes and the Sun’s position |
| `sgp4` | 2.27 | Orbit propagation |
| `numpy` | 2.5.5 | Vector calculations and visibility checks |
| `pytest` | 9.2.0 | Automated tests |

## 2. Try the Ann Arbor replay

This example uses the same three passes to show how priorities change a schedule. The app opens in English. Use the language menu in the upper-right corner to switch to Simplified Chinese at any step. The current step, targets, preferences, and generated schedule stay in place. CSV column names stay the same.

1. **Choose observation targets.** Keep **Offline replay** and select only **Bright objects**. Search for each NORAD ID below and click its card. Replace the search text for the next target. Once all three are selected, click **Next**.
2. **Set priorities.** Enter the scores in the table and click **Next**. In other plans you can keep the default of 5 or assign any integer from 1 to 10.
3. **Choose the location and time.** Select **Ann Arbor** on the globe or use **Find a city**. Keep `America/Detroit`, the 20° minimum elevation, and the default window from 19:00 on December 13 to 19:00 on December 14, 2026, local time. Click **Generate schedule**.
4. **Compare schedules.** Open **SPACEMOBILE-004** on the timeline, then switch between **Highest total priority · DP** and **Most observations · Greedy**. Use **Download CSV** to save the active schedule.

| Target | NORAD ID | Priority | Local time on Dec 14 |
| --- | ---: | ---: | --- |
| COSMOS 2278 | 23087 | 2 | 17:48:24–17:54:04 |
| SPACEMOBILE-004 | 61049 | 9 | 17:53:01–17:57:46 |
| SZ-21 MODULE | 66515 | 2 | 17:54:42–17:57:22 |

**Expected result.** Of 11 geometric passes, 3 yield eligible intervals. The planner assumes one observer follows one full interval at a time. SPACEMOBILE-004 overlaps both other intervals, which fit together. Dynamic programming (DP) picks SPACEMOBILE-004 for **9 points in 1 observation**. Earliest-finish greedy picks COSMOS 2278 and SZ-21 MODULE for **4 points in 2 observations**.

## 3. Explore the catalog, globe, and timeline

**Catalog.** Leave the search box empty to browse all targets in the checked groups. Filter by name or NORAD ID, click cards to toggle individual targets, or use **Select all matches**. Changing the search text preserves selections. Unchecking a group removes targets outside the remaining groups. Use **Back** or **Edit targets** to revise a plan, then generate it again in step 3.

**Globe.** The initial view faces Ann Arbor with no city selected. Click a label or dot to center one of 34 preset cities and open its settings. The globe stays in place and keeps its zoom level. The city sets the local time zone, which you can override. Coordinates are read-only, and the planner uses a WGS84 ellipsoidal height of 0 meters.

Use `+` and `−` to zoom, or `◎` to recenter. Zooming and clicking empty space preserve the selection. Closing the panel with `×`, dragging the globe, or using the arrow keys while it has focus clears the selection and keeps the current view.

**Timeline.** Click a date to expand or collapse its observations. Each day shows its scheduled observation count. Teal bars are scheduled observations. Solid orange bars are eligible intervals that conflict with the selected schedule. An interval crossing midnight appears under its local start date with **Next day** on the end time. The CSV contains only scheduled observations, including UTC times, NORAD IDs, and snapshot sources.

**3D trajectory.** Click any satellite name to expand that particular pass. The plot places the observer at the origin. Arrows show motion, and the outer ring represents the maximum straight-line distance to the satellite during the eligible interval, in kilometers. Drag to rotate or use **Top view** for north up. Select **Start**, **Peak**, or **End**, drag the slider, or press **Play** for 30× playback. The marker and readings move together.

In the example above, SPACEMOBILE-004 peaks at **17:55:26**, about **45.9° above the southwestern horizon**. Elevation measures angle above the horizon. Azimuth runs clockwise from north. The peak is the highest sampled elevation. Brightness may peak at a different time.

Under **Satellite details**, open the full list of geometric passes or inspect the original orbital fields and source. A geometric pass can include times when the lighting checks fail. Below the timeline, the observing guide and algorithm comparison explain the viewing conditions, scores, counts, and runtimes.

## 4. Get and update the data

### Offline replay

The web replay draws from four [CelesTrak GP catalog](https://celestrak.org/NORAD/elements/) snapshots from December 14, 2026 and the bundled NASA/JPL DE421 ephemeris. [`data/demo.json`](data/demo.json) fixes the web replay window at 00:00 UTC on December 14 through 00:00 UTC on December 15. The app converts those times to the selected time zone.

| Group | API group | Records | Selected by default |
| --- | --- | ---: | --- |
| Space stations | `stations` | 17 | Yes |
| Bright objects | `visual` | 155 | Yes |
| Weather satellites | `weather` | 75 | No |
| Science satellites | `science` | 44 | No |

Some objects appear in multiple groups. The planner uses the latest orbital epoch for each NORAD ID and retains all matching group labels. With **Select all matches**, an empty search, and Ann Arbor’s default settings, you can reproduce these results.

| Groups | Unique targets | Eligible intervals | Scheduled observations |
| --- | ---: | ---: | ---: |
| Space stations and bright objects | 169 | 108 | 46 |
| All four groups | 286 | 177 | 62 |

For another example, select only **Space stations** and all its targets. With the same Ann Arbor defaults, POISK starts in the west at 06:50:11 on December 14, peaks in the northwest at 65.6° at 06:52:21, and ends in the northeast at 06:54:26 local time.

### Current forecast

For upcoming passes, choose **Current forecast** in step 1, check the groups you want, and click **Refresh selected catalogs**. The sidebar shows UTC retrieval dates, grouped by date. **Download / verify ephemeris** checks the local DE421 file and downloads a replacement if it is missing or corrupt.

To update from the terminal, choose one of the following commands. Both also check the ephemeris after the catalog update.

```bash
# Default groups
python -B data_source.py
```

```bash
# All four groups
python -B data_source.py --groups stations visual weather science
```

Each group reuses its valid snapshot for two hours. Current forecasts load the newest local snapshot per group. A failed download stops the refresh and preserves earlier snapshots. Searching, changing groups, and generating schedules use local files. Refreshing catalogs leaves the historical replay tied to its original snapshots.

## 5. Test, replay, and benchmark

The full test command in section 1 runs 86 offline tests. They cover data validation, domain invariants, daylight saving time, orbital prediction, visibility, scheduling, CSV exports, and Streamlit interactions. `-B` suppresses Python bytecode files and `-p no:cacheprovider` disables the pytest cache.

**Check the scheduling contract.** This single test generates 120 small cases. It compares DP’s total priority and greedy’s observation count against independent exhaustive search. It also checks for overlapping, duplicate, or unexpected intervals.

```bash
python -B -m pytest -p no:cacheprovider -v tests/test_scheduling.py -k seeded_random_inputs
```

**Replay and export both schedules.** The command-line example uses a separate historical snapshot of 18 station records and a window from 00:00 UTC on December 6 to 00:00 UTC on December 8, 2026. Expect 116 geometric passes and 4 eligible intervals. Both methods schedule 4 observations worth 20 points. The output directory receives `observations_dp.csv` and `observations_greedy.csv`.

```bash
python -B prediction.py --output /tmp/satellite-observations
```

**Compare scheduling times.** The benchmark prints results for real candidates and fixed-seed synthetic datasets of 10, 100, 1,000, and 10,000 intervals. After one warm-up, it reports the median of seven runs per algorithm. Timing includes sorting and excludes downloads and prediction. No separate report file is created.

```bash
python -B scheduling.py --benchmark --repeats 7
```

## 6. Observing conditions and limitations

A pass qualifies only while the satellite is sunlit, its elevation meets the selected minimum (20° by default), and the Sun is at least 6° below the observer’s horizon. The planner samples every 5 seconds and checks the clipped endpoint. Valid, consecutive qualifying samples must span at least 30 seconds. Brief changes between samples may go undetected.

The observation window can cross midnight and span up to seven days. Both endpoints must be within seven days of each satellite’s orbital epoch. The planner skips satellites outside that limit. If the app rejects an ambiguous or nonexistent local time during a daylight saving time change, choose a different time or use UTC.

An eligible interval offers a chance to look. Weather, brightness, obstructions, and light pollution can still prevent a sighting. The catalog includes rocket bodies, station modules, and docked objects that may be hard to distinguish individually.
